"""HTTP plumbing: OAuth2 token cache, authenticated GET helpers, error mapper."""

import asyncio
import base64
import errno
import ipaddress
import random
import re
import socket
import ssl
import time
import unicodedata
from collections.abc import Iterable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

import httpcore
import httpx

from srgssr_mcp import __version__
from srgssr_mcp.config import get_settings
from srgssr_mcp.logging_config import get_logger

logger = get_logger("mcp.srgssr.http")

BASE_URL = "https://api.srgssr.ch"
TOKEN_URL = f"{BASE_URL}/oauth/v1/accesstoken"
WEATHER_BASE = f"{BASE_URL}/srf-meteo/v2"
VIDEO_BASE = f"{BASE_URL}/videometadata/v2"
AUDIO_BASE = f"{BASE_URL}/audiometadata/v2"
EPG_BASE = f"{BASE_URL}/epg/v3"
POLIS_BASE = f"{BASE_URL}/polis-api/v2"

TIMEOUT = 30.0
# Derived from the package version, not hand-maintained: this literal read
# "srgssr-mcp/1.0.0" while the package was at 1.0.3.
USER_AGENT = f"srgssr-mcp/{__version__} (github.com/malkreide/srgssr-mcp)"

# --- Retry policy toward the SRG SSR API gateway (ARCH-014) ------------------
# Three questions a retry has to answer: *what* is retried, *how fast*, and
# *how long*. The first is settled in _request_with_retry (4xx except 429 fails
# fast); these constants settle the other two.

RETRY_ATTEMPTS = 4

# Ceiling on the *whole* call — the token refresh, the request it authorises,
# and every wait between them.
#
# An attempt count is not a bound: four attempts at a 30s timeout plus backoff
# run past two minutes, and the number never says so. Worse, the relevant limit
# is not ours. The caller has its own timeout, and past it nobody is listening
# any more — the work continues, the load lands on the gateway, and the result
# goes nowhere.
#
# The anchor is measured, not guessed: the Python MCP SDK ships
# MCP_DEFAULT_TIMEOUT = 30.0 (mcp/shared/_httpx_utils.py). 25s leaves headroom
# for MCP framing and the tool layer above the fetch.
#
# One budget spans the token refresh *and* the request, which is why the
# deadline is threaded through instead of being started twice: giving each its
# own would let a cold cache spend 25s on the token and 25s on the call — 50s
# against a 30s client default, with each half looking innocent on its own.
RETRY_TOTAL_BUDGET = 25.0

# Ceiling for a single wait. Guards two things at once: an exponential ladder
# that would otherwise grow without bound, and a Retry-After the gateway is
# entitled to send but we are not obliged to sit through.
RETRY_MAX_DELAY = 20.0

RETRY_BACKOFF_BASE = 2.0

# Jitter spread. Without it every client that hit the same outage retries in
# lockstep and the load returns as a wave exactly when the gateway recovers —
# the retry storm extends the outage it was meant to bridge. This server does
# not even need several clients to produce that lockstep: the aggregation tools
# fan out via asyncio.gather, so one process manages it alone.
RETRY_JITTER_SPREAD = 0.5  # exponential delays land in [0.5x, 1.5x]

# Applied on top of a Retry-After value, deliberately one-sided: the gateway
# told us when to come back, so later is polite and earlier would be ignoring
# the very header we just read.
RETRY_AFTER_JITTER = 0.25  # lands in [1.0x, 1.25x]

# Statuses that carry a meaningful Retry-After (RFC 9110 §10.2.3). A 429 or 503
# is the gateway answering the exact question the backoff curve is guessing at.
RETRY_AFTER_STATUSES = frozenset({429, 503})

# Backoff sleeps go through this alias so a test can skip them by patching this
# module attribute. Patching ``asyncio.sleep`` itself would reach every module
# in the process: ``test_daily_briefing_runs_upstreams_in_parallel`` uses
# ``asyncio.sleep(0)`` to yield to the event loop, and a no-op'd sleep silently
# serialises the fan-out it is checking for — the test still runs, it just
# stops testing anything.
_sleep = asyncio.sleep

# SSRF defense (SEC-004 + SEC-021): every outbound HTTP request is restricted
# to the SRG SSR API host, must use HTTPS, and the resolved IPs must not fall
# in any private, loopback, link-local, multicast, or otherwise non-routable
# range. The host allowlist is the primary control; the IP blocklist is
# defense-in-depth against DNS rebinding, a compromised resolver, or future
# code that constructs URLs from less-trusted input.
ALLOWED_HOSTS: frozenset[str] = frozenset({"api.srgssr.ch"})

_BLOCKED_IP_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("0.0.0.0/8"),  # "this network"
    ipaddress.ip_network("10.0.0.0/8"),  # RFC1918 private
    ipaddress.ip_network("100.64.0.0/10"),  # CGNAT
    ipaddress.ip_network("127.0.0.0/8"),  # loopback
    ipaddress.ip_network("169.254.0.0/16"),  # link-local (cloud metadata)
    ipaddress.ip_network("172.16.0.0/12"),  # RFC1918 private
    ipaddress.ip_network("192.0.0.0/24"),  # IETF protocol assignments
    ipaddress.ip_network("192.168.0.0/16"),  # RFC1918 private
    ipaddress.ip_network("198.18.0.0/15"),  # benchmarking
    ipaddress.ip_network("224.0.0.0/4"),  # multicast
    ipaddress.ip_network("240.0.0.0/4"),  # reserved (incl. broadcast)
    ipaddress.ip_network("::1/128"),  # IPv6 loopback
    ipaddress.ip_network("::/128"),  # IPv6 unspecified
    ipaddress.ip_network("::ffff:0:0/96"),  # IPv4-mapped IPv6
    ipaddress.ip_network("64:ff9b::/96"),  # IPv4/IPv6 translation
    ipaddress.ip_network("fc00::/7"),  # IPv6 unique-local
    ipaddress.ip_network("fe80::/10"),  # IPv6 link-local
    ipaddress.ip_network("ff00::/8"),  # IPv6 multicast
)

_token_cache: dict = {"access_token": None, "expires_at": 0.0}
_token_lock: asyncio.Lock | None = None

# SDK-001: a single shared httpx.AsyncClient is created on first use and held
# for the process lifetime, then closed by the MCPServer lifespan in _app.py.
# This enables HTTP connection pooling across tool calls (no TCP/TLS handshake
# per request), which matters for the aggregation tool that fans out via
# asyncio.gather and for rapid-fire follow-up calls during interactive use.
_http_client: httpx.AsyncClient | None = None
_http_lock: asyncio.Lock | None = None

# SEC-005: process-wide record of passed IP checks, and the addresses
# connections go to. _validate_url_safe stores every address a host resolved
# to once all of them passed; within the TTL it does not resolve again, and
# _PinnedBackend connects to the stored addresses instead of letting httpx
# resolve the name a second time. What the guard checked is what the
# connection uses (docs/network-egress.md, "DNS Rebinding (SEC-005)";
# tests/test_unit.py holds the table). Until 21.12.2026 nothing connected to
# them: httpx resolved for every new connection, and a rebinding within five
# minutes of a passed check reached the rebound address (measured 20.12.2026).
# A transport for this ("PinnedDNSTransport" in earlier comments) was
# prototyped and never shipped (commit da43df6: incompatible with respx);
# the network backend sits below the layer respx replaces.
DNS_PIN_TTL_SECONDS = 300.0
_dns_pin_cache: dict[str, dict] = {}


def _get_lock(slot: str) -> asyncio.Lock:
    """Lazy per-event-loop lock initialiser.

    Locks must be created inside a running event loop because they bind to
    the loop at construction time. Module-level locks would attach to whichever
    loop happens to be running at import time (usually none) and break under
    pytest-asyncio which creates a fresh loop per test.
    """
    global _token_lock, _http_lock
    if slot == "token":
        if _token_lock is None:
            _token_lock = asyncio.Lock()
        return _token_lock
    if _http_lock is None:
        _http_lock = asyncio.Lock()
    return _http_lock


def _resolve_and_validate_addrinfo(hostname: str) -> tuple[str, ...]:
    """Resolve ``hostname`` once and return its addresses if all pass.

    In the resolver's order, each once; connections try them in that order.

    Synchronous because :func:`socket.getaddrinfo` is synchronous. The guard
    calls it on the event loop, a pinned connection in a worker thread
    (:func:`_checked_addresses`). The blocking time is the OS resolver's:
    0.81 ms median over 600 single lookups on 21.12.2026, but two seconds
    where a throttling resolver times out (docs/network-egress.md).

    Raises :class:`BlockedAddressError` (a :class:`ValueError`) if any
    resolved IP is in the SSRF blocklist; this preserves the defense against
    split-horizon DNS where an attacker might return a mix of public and
    private addresses. The address and the range are logged as
    ``ssrf_blocked_address`` and kept in the exception's text, but not
    passed on to the model.

    Raises :class:`NameResolutionError` if the host does not resolve at all.
    That is no violation of the policy but a network fault; the resolver's
    own text (errno, message) goes to the log as ``dns_resolution_failed``
    and stays out of the exception's message.
    """
    try:
        addr_infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        logger.warning("dns_resolution_failed", host=hostname, errno=e.errno, detail=str(e))
        raise NameResolutionError(hostname) from e
    if not addr_infos:
        # getaddrinfo signals "no addresses" with a gaierror; an empty list is
        # defensive. Either way nothing can be connected to, so it is the same
        # fault — not an SSRF finding.
        logger.warning("dns_resolution_failed", host=hostname, errno=None, detail="no addresses returned")
        raise NameResolutionError(hostname)

    addresses: list[str] = []
    for info in addr_infos:
        ip_str = info[4][0]
        ip = ipaddress.ip_address(ip_str)
        for blocked in _BLOCKED_IP_NETWORKS:
            if ip.version == blocked.version and ip in blocked:
                # Logged here, not left to the tools: the video and audio
                # listings without a letter filter log only the error *type*
                # of their fan-out, so once _handle_error masks the address,
                # this line is the only place it is written down.
                logger.error("ssrf_blocked_address", host=hostname, ip=str(ip), blocked_range=str(blocked))
                raise BlockedAddressError(hostname, ip, blocked)
        if ip_str not in addresses:
            addresses.append(ip_str)
    return tuple(addresses)


async def _checked_addresses(host: str) -> tuple[str, ...]:
    """The addresses a connection to ``host`` may use: checked, and fresh.

    Within :data:`DNS_PIN_TTL_SECONDS`, the ones the last check stored —
    normally :func:`_validate_url_safe`'s, made just before the request.
    Otherwise this resolves and checks itself, in a worker thread rather than
    on the event loop where the guard's lookup runs, and stores the result. A
    blocked address raises :class:`BlockedAddressError`, as in the guard, and
    nothing connects. A name that does not resolve becomes httpcore's
    ConnectError with the gaierror in its chain — what anyio raised when httpx
    resolved the name itself, so message and retry stay as they were (see
    :func:`_request_with_retry`).
    """
    now = time.monotonic()
    cached = _dns_pin_cache.get(host)
    if cached and (now - cached["resolved_at"]) < DNS_PIN_TTL_SECONDS:
        return cached["ips"]
    try:
        ips = await asyncio.to_thread(_resolve_and_validate_addrinfo, host)
    except NameResolutionError as e:
        raise httpcore.ConnectError(str(e.__cause__ or e)) from e
    _dns_pin_cache[host] = {"ips": ips, "resolved_at": now}
    return ips


class _PinnedBackend(httpcore.AsyncNetworkBackend):
    """SEC-005: open TCP connections to checked addresses only.

    httpcore asks its network backend for a stream to the URL's host and
    port; the stock backend resolves the host itself, a second time after the
    SSRF guard. This one takes the addresses from :func:`_checked_addresses`
    and hands them, in order, to the stock backend until one connects, within
    the one connect timeout httpcore gives. Each attempt gets an equal share
    of the time left (since 21.12.2026; before, the first had all of it, and
    one that swallowed packets left none for the rest). anyio, when it
    resolved the name itself, started the next attempt after 250 ms beside
    the first (Happy Eyeballs); that reaches a second address sooner when
    the first is silent, but races attempts that this loop keeps apart.

    TLS is untouched: httpcore verifies the certificate against the URL's
    host, not against the address (``server_hostname``, read in httpcore
    1.0.9).

    Only the shared client's direct connections come here. A proxied request
    connects to the proxy through the proxy transport's own pool, and the
    proxy resolves the name (see :func:`_validate_url_safe`).
    """

    def __init__(self, inner: httpcore.AsyncNetworkBackend) -> None:
        self._inner = inner

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        addresses = await _checked_addresses(host)
        deadline = None if timeout is None else time.monotonic() + timeout
        failures: list[Exception] = []
        for index, address in enumerate(addresses):
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                break
            # An equal share of what is left for each address still to try:
            # one that swallows packets cannot use up the others' time, and
            # what a quick refusal leaves passes on. The last gets the rest.
            share = None if remaining is None else remaining / (len(addresses) - index)
            try:
                return await self._inner.connect_tcp(
                    address, port, timeout=share, local_address=local_address, socket_options=socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as e:
                failures.append(e)
        if not failures:
            raise httpcore.ConnectTimeout("connect timed out before the first checked address")
        if len(failures) == 1:
            raise failures[0]
        # Several addresses, all failed: one group with the socket error of
        # each attempt, hung on as __context__ — httpcore's pool re-raises
        # "from None", which clears __cause__ (see _exception_chain). If none
        # of them answered at all, it stays a timeout, as with one address
        # that had the whole timeout; a refusal among them is an answer.
        silent = all(isinstance(f, httpcore.ConnectTimeout) for f in failures)
        error = httpcore.ConnectTimeout if silent else httpcore.ConnectError
        try:
            raise BaseExceptionGroup("all connection attempts failed", [_exception_chain(f)[-1] for f in failures])
        except BaseExceptionGroup:
            raise error(f"All connection attempts failed ({len(failures)} addresses)") from None

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        return await self._inner.connect_unix_socket(path, timeout=timeout, socket_options=socket_options)

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def _pin_direct_connections(client: httpx.AsyncClient) -> None:
    """Route ``client``'s direct connections through :class:`_PinnedBackend`.

    httpx offers no public way to give its default transport a network
    backend: ``AsyncHTTPTransport`` takes none, and a transport handed to the
    client switches off HTTPS_PROXY and NO_PROXY from the environment
    (``allow_env_proxies = trust_env and transport is None``, httpx 0.29.0).
    So this reaches into the pool httpx built: private API on two levels,
    ``client._transport._pool`` in httpx and ``_network_backend`` in httpcore
    (read 21.12.2026, httpx 0.29.0, httpcore 1.0.9) — like
    :func:`_routes_through_proxy`. The pool hands its backend to each new
    connection, and there are none yet.

    It raises rather than leave the client unpinned: a server that connects
    wherever DNS points, while this module says it does not, is the state
    SEC-005 was about. Should httpx move these internals, every request fails
    with this error, and tests/test_unit.py goes red first.
    """
    pool = getattr(getattr(client, "_transport", None), "_pool", None)
    if type(pool) is not httpcore.AsyncConnectionPool or not hasattr(pool, "_network_backend"):
        raise RuntimeError(
            "SEC-005: cannot pin connections to checked addresses — httpx's default "
            "transport is not built as read for httpx 0.29.0 / httpcore 1.0.9"
        )
    pool._network_backend = _PinnedBackend(pool._network_backend)


async def _get_http_client() -> httpx.AsyncClient:
    """Return the shared httpx.AsyncClient, creating it on first call."""
    global _http_client
    if _http_client is None:
        async with _get_lock("http"):
            if _http_client is None:
                client = httpx.AsyncClient(timeout=TIMEOUT)
                try:
                    _pin_direct_connections(client)
                except RuntimeError:
                    await client.aclose()
                    raise
                _http_client = client
                # Once per client: its routing does not change while it lives.
                # Behind a proxy the SSRF guard checks no address (see
                # _validate_url_safe), and an operator should not have to
                # infer that from missing log lines.
                for host in sorted(ALLOWED_HOSTS):
                    if _routes_through_proxy(f"https://{host}/"):
                        logger.info("ssrf_ip_check_left_to_proxy", host=host)
    return _http_client


async def close_http_client() -> None:
    """Close the shared client. Called from the MCPServer lifespan teardown."""
    global _http_client, _http_lock, _token_lock
    if _http_client is not None:
        await _http_client.aclose()
        _http_client = None
    # Drop locks and DNS cache too — a follow-up event loop will get fresh ones.
    _http_lock = None
    _token_lock = None
    _dns_pin_cache.clear()


def _validate_url_safe(url: str) -> None:
    """Reject ``url`` if it would expose the server to SSRF.

    Three controls are enforced before any outbound request is issued:

    1. **HTTPS-only** — ``http://``, ``file://`` and other schemes are refused.
    2. **Egress allowlist** — the hostname must appear in :data:`ALLOWED_HOSTS`.
    3. **IP blocklist** — every address the hostname resolves to is checked
       against :data:`_BLOCKED_IP_NETWORKS`; resolution to any private,
       loopback, link-local, multicast or reserved range aborts the request.
       Only without a proxy; see below.

    SEC-005: a passed check is remembered in :data:`_dns_pin_cache` for
    :data:`DNS_PIN_TTL_SECONDS`, with every address it passed, and within that
    time this guard does not resolve again. The connection uses those
    addresses (:class:`_PinnedBackend`); httpx does not resolve the name a
    second time. If the entry is stale when the connection opens, the
    connection resolves and checks for itself. So no connection goes to an
    address that was not checked. Until 21.12.2026 httpx resolved for every
    new connection, and the window between check and connect stood open.

    Two outcomes besides success, and they are kept apart on purpose:

    - :class:`ValueError` on a violation of one of the three controls.
      :func:`_handle_error` maps it to "Konfigurationsfehler: …". For the
      scheme and the allowlist it passes the guard's own text through; that
      text holds only the URL's scheme and host and the allowlist, all
      fixed in this module and public in the README. The IP blocklist raises
      :class:`BlockedAddressError`, whose text names the resolved address and
      the range it fell into: the model gets a fixed message instead, and
      both go to the log as ``ssrf_blocked_address``. Until 18.12.2026 they
      reached the model too.
    - :class:`NameResolutionError` when the host does not resolve at all.
      Not a violation and not a configuration fault, but a network one: the
      model gets a fixed message without the resolver's text, which goes to
      the log as ``dns_resolution_failed``. Until 18.12.2026 this was a
      ValueError too, and a DNS outage reached the model as
      "Konfigurationsfehler: SSRF blocked: cannot resolve host
      'api.srgssr.ch' ([Errno -2] Name or service not known)" — the wrong
      cause, in the socket's words. This docstring claimed at the time that
      no network details were leaked.

    Neither is retried; see :func:`_request_with_retry` for why.

    **Behind a proxy, the address is the proxy's.** The client sends the
    request to the proxy, and the proxy resolves the name with its own
    resolver; no lookup on this machine takes part in the connection.
    Measured 20.12.2026 behind a real proxy: with the pin cache warm, a
    request reached SRG SSR without a single local lookup; with it cold and a
    resolver that does not know ``api.srgssr.ch``, this guard stopped the
    request — "Der Server von SRG SSR ist von hier aus nicht erreichbar" —
    before any proxy was asked. So the lookup checked an address no connection
    used, and broke the server in networks that resolve external names only
    through the proxy. Scheme and allowlist still hold;
    the address check is what docs/network-egress.md puts into the proxy
    (Smokescreen). Whether a URL goes through a proxy, the shared client says
    (:func:`_routes_through_proxy`, so NO_PROXY counts); with no client yet,
    the guard resolves, which is why its callers create the client first.
    """
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise ValueError(f"SSRF blocked: only HTTPS is permitted for outbound requests (got scheme '{parsed.scheme}')")
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("SSRF blocked: URL has no hostname")
    if hostname not in ALLOWED_HOSTS:
        raise ValueError(f"SSRF blocked: host '{hostname}' is not in the egress allowlist ({sorted(ALLOWED_HOSTS)})")
    if _routes_through_proxy(url):
        return
    # SEC-005: hit the TTL'd cache first. A cached entry has already passed
    # the IP-allowlist check, and connections go to its addresses
    # (_PinnedBackend), so within the TTL there is nothing new to check. On a
    # miss (or past-TTL) we resolve fresh, validate, and repopulate the cache.
    #
    # No asyncio.Lock here because _validate_url_safe is sync and runs in
    # event-loop coroutines. Concurrent first-time resolutions are benign:
    # each validates what it got against _BLOCKED_IP_NETWORKS, and the last
    # write wins.
    now = time.monotonic()
    cached = _dns_pin_cache.get(hostname)
    if cached and (now - cached["resolved_at"]) < DNS_PIN_TTL_SECONDS:
        return
    ips = _resolve_and_validate_addrinfo(hostname)
    _dns_pin_cache[hostname] = {"ips": ips, "resolved_at": now}


def parse_retry_after(resp: httpx.Response | None) -> float | None:
    """Seconds to wait per the response's ``Retry-After``, or None.

    RFC 9110 §10.2.3 allows two forms: delta-seconds (``120``) and an HTTP-date
    (``Wed, 21 Oct 2026 07:28:00 GMT``). Both appear in the wild, so both are
    read. Anything unparseable yields None and the caller falls back to its own
    curve — a malformed header must not become a crash on the error path.
    """
    if resp is None or resp.status_code not in RETRY_AFTER_STATUSES:
        return None
    raw = (resp.headers.get("Retry-After") or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        return float(raw)
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:  # RFC 9110 dates are GMT; a naive one means UTC
        when = when.replace(tzinfo=UTC)
    # Never negative: a date in the past means "now".
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def retry_delay(attempt: int, last_error: Exception | None) -> float:
    """Seconds to wait before ``attempt`` (ARCH-014).

    The gateway's own answer beats our guess: if it sent ``Retry-After`` on a
    429 or 503, that value wins over the exponential curve. Everything is
    capped and spread — see the constants above for why each matters.
    """
    hinted = parse_retry_after(getattr(last_error, "response", None))
    if hinted is not None:
        jittered = hinted * (1.0 + random.random() * RETRY_AFTER_JITTER)
    else:
        jittered = RETRY_BACKOFF_BASE**attempt * (1.0 - RETRY_JITTER_SPREAD + random.random() * 2 * RETRY_JITTER_SPREAD)
    # Cap *after* jitter. The other order made RETRY_MAX_DELAY not a bound at
    # all: a value capped at 20s was then multiplied by up to 1.5 and landed at
    # 30s. The constant claimed a ceiling it did not hold.
    return min(jittered, RETRY_MAX_DELAY)


async def _request_with_retry(
    method: str,
    url: str,
    *,
    params: dict | None = None,
    headers: dict | None = None,
    deadline: float | None = None,
) -> httpx.Response:
    """Issue a request, retrying what is worth retrying (ARCH-014).

    Retried: network errors, timeouts, 5xx and 429. Not retried: any other 4xx
    — that is a statement about the request, not about the moment — and
    :class:`ValueError` from :func:`_raise_for_redirect`, a configuration
    fault that repeats identically.

    The SSRF guard is not inside this loop at all: :func:`_api_get` and
    :func:`_get_access_token` call :func:`_validate_url_safe` before it. So
    neither its ValueError nor a :class:`NameResolutionError` from its DNS
    lookup is retried. For the DNS failure that is a decision (18.12.2026),
    not an accident of where the call sits:

    - The lookup is a synchronous ``getaddrinfo`` on the event loop. The
      tools fan out, and on a failure every branch resolves for itself: on
      18.12.2026 one ``srgssr_video_get_shows`` without a letter filter made
      27 lookups against a failing resolver stub, one after the other, each
      blocking the loop. A retry ladder would multiply that by
      ``RETRY_ATTEMPTS``.
    - The lookup runs before :func:`_api_get` opens the deadline. Retrying
      it would spend time that no budget accounts for.
    - A temporary failure (``EAI_AGAIN``) arrives after the system resolver
      has already retried on its own terms (glibc: ``options timeout`` and
      ``attempts`` in resolv.conf).

    Retrying would first need the lookup moved off the loop and under the
    budget; that is a change of its own. Until then the message tells the
    caller to try again later.

    A DNS failure *at connect* is a different path: the check has gone
    stale by the time a new connection opens, the connection resolves for
    itself (:func:`_checked_addresses`), and the resolver fails there. httpx
    raises :class:`httpx.ConnectError`, and that is retried like any network
    error. The caller sees the same message either way
    (:func:`_handle_error`); only the retry differs, and on purpose: two of
    the three reasons above do not hold there. That lookup runs in a worker
    thread rather than on the loop, and inside :func:`asyncio.timeout`, so
    inside the budget. Until 21.12.2026 httpx made it, through anyio's
    ``loop.getaddrinfo``, on the same terms.

    A TLS failure is not retried (20.12.2026): a certificate that is not
    accepted, or a peer that speaks no TLS, gives the same answer to every
    attempt. Measured against a local peer that speaks no TLS, with real
    waits, the ladder cost 4 handshakes and 11.7 to 18.8 s per call. The
    loop stops after the first and logs ``http_gave_up`` with
    ``attempts=1``. A handshake the peer broke off (``SSLEOFError``) is no
    TLS verdict and stays retried, like the ``ConnectionResetError`` that the
    same event becomes with RST instead of FIN.

    A proxy that refuses the tunnel with a 4xx other than 429 is not retried
    either (20.12.2026), by the rule that holds for a 4xx from the source.
    Measured with a local proxy answering 407 or 403, the ladder cost 4
    CONNECTs and 10.8 to 19.3 s per call. A 5xx from the proxy says it did
    not get through, and stays retried.

    An answer that is no HTTP h11 can read is not retried (20.12.2026):
    garbage, an HTTP/2 frame from a server that ignores ALPN, a broken
    header. Measured against a local peer with real waits, the ladder cost 4
    connections and 10.2 to 20.2 s per call. Unlike a rejected certificate
    this is likely rather than certain — a pool with one broken backend could
    answer the next connection properly — and the trade is made knowingly. A
    hang-up, a body cut short included, stays retried (:func:`_not_http`).

    ``deadline`` is a :func:`time.monotonic` timestamp shared with the caller,
    so a token refresh and the request it authorises spend one budget between
    them rather than one each.
    """
    if deadline is None:
        deadline = time.monotonic() + RETRY_TOTAL_BUDGET
    client = await _get_http_client()
    last_exc: Exception | None = None
    started = time.monotonic()
    sent = 0

    for attempt in range(RETRY_ATTEMPTS):
        if attempt > 0:
            delay = retry_delay(attempt, last_exc)
            # A wait that outlasts the budget is a wait for nobody: the caller
            # has given up by the time it ends.
            if delay >= deadline - time.monotonic():
                break
            logger.info(
                "http_retry",
                attempt=attempt + 1,
                of=RETRY_ATTEMPTS,
                delay_sec=round(delay, 2),
                exc_type=type(last_exc).__name__,
            )
            await _sleep(delay)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        sent += 1
        try:
            # httpx applies its timeout per operation (connect/read/write/pool)
            # and the read timeout restarts with every chunk — that bounds each
            # step, not the call, so a slowly trickling response could outlast
            # the budget without any single read timing out. asyncio.timeout is
            # the wall-clock deadline the budget actually promises; the httpx
            # timeout stays alongside as the finer per-operation bound.
            async with asyncio.timeout(remaining):
                resp = await client.request(
                    method,
                    url,
                    params=params,
                    headers=headers,
                    timeout=min(TIMEOUT, remaining),
                )
                _raise_for_redirect(resp)
                resp.raise_for_status()
                return resp
        except TimeoutError as e:  # budget gone, not just this attempt
            last_exc = e
            break
        except httpx.HTTPStatusError as e:
            last_exc = e
            if e.response.status_code != 429 and 400 <= e.response.status_code < 500:
                raise
        except httpx.RequestError as e:
            last_exc = e
            # A certificate that is not accepted, or a peer that speaks no
            # TLS, answers every attempt the same way. Until 20.12.2026 this
            # went round the ladder: 4 handshakes and 11.7 to 18.8 s of waits
            # (measured), for an answer that was certain after the first.
            # `_connect_failure` leaves out a handshake the peer broke off —
            # that one may pass, and stays retried.
            if isinstance(e, httpx.ConnectError) and _connect_failure(e)[0] == "tls":
                break
            # A proxy that refuses the tunnel (407: wants credentials, 403:
            # host not allowed) refuses it next time too. Until 20.12.2026: 4
            # CONNECTs and 10.8 to 19.3 s of waits (measured), for an answer
            # certain after the first.
            if isinstance(e, httpx.ProxyError) and _proxy_refuses(_proxy_status(e)):
                break
            # What came back was no HTTP h11 can read, and it will most likely
            # look the same next time. Until 20.12.2026: 4 connections and 10.2
            # to 20.2 s of waits (measured). A body cut short is a hang-up, not
            # this, and stays retried — `_not_http` knows the difference.
            if isinstance(e, httpx.RemoteProtocolError) and _not_http(e):
                break

    # Giving up names the request, how many times it went out and how long it
    # took. From 14.12.2026 on, every video call hung for the whole budget,
    # and the log held the token request and then `tool_failed` with an empty
    # error: httpx records a request only once a response arrives, and
    # str(TimeoutError()) is "". Which URL had hung, and for how long, was in
    # no line at all — the two facts a report to SRG SSR needs first.
    logger.warning(
        "http_gave_up",
        method=method,
        url=url,
        params=params,
        attempts=sent,
        elapsed_sec=round(time.monotonic() - started, 2),
        exc_type=type(last_exc).__name__ if last_exc else None,
    )
    if last_exc is None:  # budget gone before a single request went out
        raise httpx.ConnectTimeout(f"No attempt possible: {RETRY_TOTAL_BUDGET:g}s budget already spent")
    raise last_exc


def _get_credentials() -> tuple[str, str]:
    return get_settings().require_credentials()


async def _get_access_token(deadline: float | None = None) -> str:
    """Returns a valid OAuth2 access token, refreshing if necessary.

    ``deadline`` is passed through to the refresh so the token round-trip and
    the request that needs it share one budget instead of one each.
    """
    now = time.time()
    if _token_cache["access_token"] and _token_cache["expires_at"] > now + 60:
        logger.debug("oauth_token_cache_hit")
        return _token_cache["access_token"]

    # Serialise concurrent first-time refreshes — without this lock, a fan-out
    # via asyncio.gather on a cold cache would hammer the OAuth endpoint
    # with N parallel refresh requests.
    async with _get_lock("token"):
        # Re-check after acquiring the lock; another coroutine may have just
        # populated the cache while we were waiting.
        now = time.time()
        if _token_cache["access_token"] and _token_cache["expires_at"] > now + 60:
            logger.debug("oauth_token_cache_hit")
            return _token_cache["access_token"]

        key, secret = _get_credentials()
        credentials = base64.b64encode(f"{key}:{secret}".encode()).decode()

        await _get_http_client()  # the guard asks it whether a proxy resolves
        _validate_url_safe(TOKEN_URL)
        logger.info("oauth_token_refresh")
        # A token endpoint that is briefly unreachable used to fail every tool
        # call outright, and a 401 from an expired-and-unrefreshable token
        # reads to the user as "wrong credentials" — a diagnosis that sends
        # them to check a key that was never the problem.
        resp = await _request_with_retry(
            "POST",
            TOKEN_URL,
            params={"grant_type": "client_credentials"},
            headers={
                "Authorization": f"Basic {credentials}",
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": USER_AGENT,
            },
            deadline=deadline,
        )
        data = _json_or_raise(resp, TOKEN_URL, log_body=False)

        _token_cache["access_token"] = data["access_token"]
        expires_in = int(data.get("expires_in", 3600))
        _token_cache["expires_at"] = now + expires_in
        logger.info("oauth_token_acquired", expires_in=expires_in)
        return _token_cache["access_token"]


class NonJsonResponseError(Exception):
    """The source answered, but the body is not JSON.

    Deliberately not a :class:`ValueError`. ``json.JSONDecodeError`` is one,
    and so it used to land in the "Konfigurationsfehler" branch of
    :func:`_handle_error`: on 29.11.2026 ``polis-api/v2/cases`` answered
    ``HTTP 200`` with a body that was not JSON, and all three Polis tools told
    the model "Konfigurationsfehler: Expecting value: line 1 column 1 (char 0)"
    — the wrong cause, in the parser's words. The next night was green again.
    """

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(f"HTTP {status_code}: response body is not JSON")


class BlockedAddressError(ValueError):
    """The API host resolved to an address in the SSRF blocklist; no request went out.

    A real SSRF rejection, so deliberately a :class:`ValueError`: it stays a
    "Konfigurationsfehler", and the guard tests that match the address in
    the exception keep holding. What changes is what the model sees. The
    text below names the resolved address and the blocked range, and until
    18.12.2026 :func:`_handle_error` passed it on verbatim — internal
    addressing, from split-horizon DNS for instance, handed to the LLM. The
    text stays as it is for the log; :func:`_handle_error` answers with a
    fixed message before its ValueError branch can.
    """

    def __init__(
        self,
        host: str,
        ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
        blocked: ipaddress.IPv4Network | ipaddress.IPv6Network,
    ) -> None:
        self.host = host
        super().__init__(f"SSRF blocked: host '{host}' resolves to {ip} which is in blocked range {blocked}")


class NameResolutionError(Exception):
    """The API host name could not be resolved; no request went out.

    A network fault, deliberately not a :class:`ValueError`. The SSRF guard
    raised one here until 18.12.2026, and :func:`_handle_error` read it as a
    configuration fault: a DNS outage reached the model as
    "Konfigurationsfehler: SSRF blocked: cannot resolve host 'api.srgssr.ch'
    ([Errno -2] Name or service not known)". Wrong cause, and the socket's
    text — the detail OBS-002 keeps away from the model.

    The message names the host and nothing else. The resolver's errno and
    text are logged as ``dns_resolution_failed`` where the lookup fails, and
    the original :class:`socket.gaierror` stays attached as ``__cause__``.
    """

    def __init__(self, host: str) -> None:
        self.host = host
        super().__init__(f"cannot resolve host '{host}'")


class InputError(Exception):
    """The caller's own values cannot be served, and the caller can change them.

    Not a :class:`ValueError`, which :func:`_handle_error` reads as a
    configuration fault. Raised by the tools: an unknown canton abbreviation,
    coordinates SRF Meteo has no location for. They used to be ValueErrors
    and came back as "Konfigurationsfehler: Kanton 'XX' nicht gefunden …" —
    a typo in a parameter, reported as if the credentials were wrong.
    """


class SourceDataError(Exception):
    """The source answered, but a field in it could not be read.

    Neither the caller's input nor the configuration: Polis cases whose date
    field has an unexpected format. Kept apart from :class:`InputError` for
    the same reason as from ValueError — different values from the caller
    will not change it.
    """


def _json_or_raise(resp: httpx.Response, url: str, *, log_body: bool = True) -> dict:
    """``resp.json()``, with a reply that is not JSON named as such.

    The body excerpt goes to the log, not to the model: it is what tells a
    maintenance page from an empty body, and on 29.11.2026 no line held it.

    ``log_body=False`` for the token endpoint. Its answer is where a working
    bearer token lives, and an answer that fails to parse as JSON may still
    carry one (a form-encoded body, say). The live run's log is public.
    """
    try:
        return resp.json()
    except ValueError as e:  # JSONDecodeError, and UnicodeDecodeError on a binary body
        logger.warning(
            "upstream_non_json",
            url=url,
            status=resp.status_code,
            content_type=resp.headers.get("content-type"),
            body=resp.text[:200] if log_body else "<withheld: token endpoint>",
        )
        raise NonJsonResponseError(resp.status_code) from e


def _raise_for_redirect(resp: httpx.Response) -> None:
    """Turn a gateway redirect into a diagnosis.

    An unregistered basepath is answered with ``302`` to
    ``developer.srgssr.ch`` rather than ``404``. httpx's
    ``raise_for_status()`` does raise on 3xx, so this is not about an
    unhandled response — it is about what the caller was told. That path fell
    through to the generic branch of :func:`_handle_error` and produced
    ``API-Fehler 302:`` followed by the redirect's empty body: a status code
    and nothing else, with no mention of which endpoint or why.

    Four dead basepaths (``/video/v3``, ``/audio/v3``,
    ``/forecasts/v2.0/weather``, ``/polis/v1``) survived a release behind that
    message. Naming the path and the redirect target turns it into something
    actionable. :class:`ValueError` maps to "Konfigurationsfehler", which is
    what a basepath that no longer exists actually is.
    """
    if not 300 <= resp.status_code < 400:
        return
    location = resp.headers.get("location", "(keine Location)")
    path = resp.request.url.path if resp.request else "(unbekannt)"
    logger.error(
        "gateway_redirect",
        status=resp.status_code,
        path=path,
        location=location,
    )
    raise ValueError(
        f"Der Endpunkt '{path}' ist am API-Gateway nicht registriert — er "
        f"antwortet mit HTTP {resp.status_code} auf '{location}' statt mit "
        f"Daten. Vermutlich hat sich der Basispfad der API geändert."
    )


async def _api_get(url: str, params: dict | None = None) -> dict:
    """Authenticated GET helper returning parsed JSON.

    The deadline is opened here and handed to both the token refresh and the
    request, so the whole call — not each half — is what the budget bounds.
    """
    await _get_http_client()  # the guard asks it whether a proxy resolves
    _validate_url_safe(url)
    deadline = time.monotonic() + RETRY_TOTAL_BUDGET
    token = await _get_access_token(deadline=deadline)
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    resp = await _request_with_retry("GET", url, params=params, headers=headers, deadline=deadline)
    return _json_or_raise(resp, url)


async def _safe_api_get(url: str, params: dict | None = None, not_found_hint: str | None = None) -> dict | str:
    """Like :func:`_api_get` but returns a localized error string on failure.

    Used by aggregation tools that fan out via :func:`asyncio.gather` and want
    to render partial results when one upstream endpoint is unavailable.
    """
    try:
        return await _api_get(url, params=params)
    except Exception as e:
        return _handle_error(e, not_found_hint=not_found_hint)


# Gateway statuses that say the service behind it did not deliver: bad answer
# (502), none at all (503), none in time (504). A 500 is left out on purpose —
# that is the service itself answering, and the request may well be its cause.
UPSTREAM_UNAVAILABLE_STATUSES = frozenset({502, 503, 504})


# No request went out, so SRG SSR said nothing about its service — the message
# must not read like the 503 one ("SRG SSR meldet …"). "Von hier aus" is as far
# as the fact goes: the name did not resolve on this machine. One wording for
# both places the lookup can fail: in the SSRF guard, and when a connection
# opens after the check has gone stale (_checked_addresses). Same outage, same
# message.
# scripts/classify_live_run.py reads "(Namensauflösung fehlgeschlagen)".
_DNS_FAILURE_MESSAGE = (
    "Fehler: Der Server von SRG SSR ist von hier aus nicht erreichbar "
    "(Namensauflösung fehlgeschlagen). An der Anfrage liegt es nicht, "
    "andere Parameter ändern daran nichts. Später erneut versuchen."
)

# Through a proxy, this server connects only to the proxy; SRG SSR is the
# proxy's to dial. So when no connection came about, it is the proxy that was
# not reached, and the message must not name the source as the one that
# failed. scripts/classify_live_run.py has no kind for it, as for the proxy's
# own refusals: the live run talks to SRG SSR directly, without a proxy.
_PROXY_UNREACHABLE_MESSAGE = (
    "Fehler: Der Proxy dieses Servers ist von hier aus nicht erreichbar (Proxy "
    "nicht erreichbar); die Anfrage hat SRG SSR nicht erreicht. An der Anfrage "
    "liegt es nicht, andere Parameter ändern daran nichts. Später erneut "
    "versuchen. Details stehen im Server-Log (upstream_connect_failed)."
)

# connect() errors after which no TCP connection exists, each measured
# 20.12.2026 through a proxy with a real chain: ECONNREFUSED (nothing listens
# on the port) and ENETUNREACH (no route; a connect to a multicast address and
# one in a network namespace with lo down). EHOSTUNREACH belongs to the same
# family but could not be produced here — every unroutable address in this
# sandbox answers ECONNREFUSED — so it is not on the list and keeps the
# general message.
_NOT_CONNECTED = frozenset({errno.ECONNREFUSED, errno.ENETUNREACH})


def _exception_chain(e: BaseException) -> list[BaseException]:
    """``e`` and what it was raised from, outermost first.

    Follows ``__cause__`` and, where that is empty, ``__context__``. httpx
    raises its ConnectError *from* httpcore's, but httpcore's connection pool
    re-raises with ``raise exc from None``, which clears ``__cause__``: in all
    four chains measured on 20.12.2026 (DNS, refused, TLS, broken-off
    handshake) the socket or SSL error hangs off httpcore's ConnectError as
    ``__context__`` only. ``__cause__`` alone would never reach it.
    """
    chain: list[BaseException] = []
    seen: set[int] = set()
    link: BaseException | None = e
    while link is not None and id(link) not in seen:
        seen.add(id(link))
        chain.append(link)
        link = link.__cause__ or link.__context__
    return chain


def _connect_failure(e: httpx.ConnectError) -> tuple[str, BaseException]:
    """Why the connection was not established: ``dns``, ``tls`` or ``connect``.

    Returns the cause and the exception that shows it — for ``connect`` the
    innermost one, which names the socket error.

    ``SSLEOFError`` is an ``SSLError`` but no TLS verdict: the peer closed
    mid-handshake. With RST instead of FIN the same event arrives as
    ``ConnectionResetError`` (both measured 20.12.2026), so it is a
    ``connect`` failure — one that may pass.
    """
    chain = _exception_chain(e)
    for link in chain:
        if isinstance(link, socket.gaierror):
            return "dns", link
        if isinstance(link, ssl.SSLError) and not isinstance(link, ssl.SSLEOFError):
            return "tls", link
    return "connect", chain[-1]


def _not_connected(link: BaseException) -> bool:
    """True if ``link`` says that no TCP connection came about.

    For a name with several addresses, anyio raises from an ExceptionGroup of
    the single attempts (measured 20.12.2026); then every attempt must have
    failed that way.
    """
    if isinstance(link, BaseExceptionGroup):
        return all(_not_connected(member) for member in link.exceptions)
    return isinstance(link, OSError) and link.errno in _NOT_CONNECTED


def _routes_through_proxy(url: httpx.URL | str) -> bool:
    """Whether the shared client sends a request to ``url`` through a proxy.

    Asks the client — the same lookup that routes the request — rather than
    reading HTTPS_PROXY and NO_PROXY again: httpx read them once, when the
    client was made, and its NO_PROXY rules are its own. The lookup is private
    httpx API (``_transport_for_url``, read in httpx 0.29.0). Should it go, or
    should there be no client yet, the answer is False: the SSRF guard then
    resolves as before, and the proxy tests in tests/test_unit.py go red.
    """
    client = _http_client
    try:
        return client._transport_for_url(httpx.URL(url)) is not client._transport
    except AttributeError:
        return False


def _via_proxy(e: httpx.RequestError) -> bool:
    """Whether the shared client sent this request through a proxy.

    False for an error that carries no request (httpx attaches one to every
    error it raises; asking an error made elsewhere raises RuntimeError).
    """
    try:
        url = e.request.url
    except RuntimeError:
        return False
    return _routes_through_proxy(url)


def _detail(link: BaseException) -> str:
    """The text of ``link``, for the log; for a group, its members' texts.

    anyio's group says "multiple connection attempts failed (2 sub-exceptions)"
    and names no address — the one thing an operator needs.
    """
    if isinstance(link, BaseExceptionGroup):
        return "; ".join(_detail(member) for member in link.exceptions)
    return str(link)


def _proxy_status(e: httpx.ProxyError) -> int | None:
    """The status a proxy answered the CONNECT with, or None.

    httpx has no field for it. httpcore raises ``ProxyError("%d %s" %
    (status, reason))`` when the proxy does not answer 2xx (httpcore 1.0.9,
    read 20.12.2026), so the status is the leading number of the text.
    """
    match = re.match(r"(\d{3})\b", str(e))
    return int(match.group(1)) if match else None


def _proxy_refuses(status: int | None) -> bool:
    """A 4xx from the proxy is its answer, and the next answer is the same.

    The same rule as for a 4xx from the source: not retried, except 429. A 5xx
    says the proxy did not get through to SRG SSR, and that may pass.
    """
    return status is not None and 400 <= status < 500 and status != 429


# What h11 says when what arrived is no HTTP it can read — as opposed to a
# connection that ended early, which h11 calls "peer closed connection …" and
# httpcore "Server disconnected …". Each text measured 20.12.2026 against
# h11 0.16.0 with a real chain (tests/test_unit.py, _NOT_HTTP_ANSWERS). A
# list of what is known rather than "every h11 text but the hang-ups": a text
# a later h11 adds is not on it and stays a hang-up — retried, as before —
# instead of turning a hang-up into a refusal.
_NOT_HTTP = re.compile(
    r"illegal |malformed |no response line|continuation line|Receive buffer too long"
    r"|bad Content-Length|conflicting Content-Length"
    r"|Only Transfer-Encoding|multiple Transfer-Encoding"
)


def _not_http(e: BaseException) -> bool:
    """True if h11 rejected what arrived as HTTP; False for a hang-up.

    Read off the text of the innermost exception. h11 is no declared
    dependency of this server, so its exception class is not imported.
    """
    return _NOT_HTTP.match(str(_exception_chain(e)[-1])) is not None


def _handle_error(e: Exception, not_found_hint: str | None = None) -> str:
    # The status, never the parser text; the body is in the log under
    # `upstream_non_json`. "HTTP 200" rather than "Fehler 200": a 200 is not
    # an error code, and scripts/classify_live_run.py reads this wording.
    if isinstance(e, NonJsonResponseError):
        return (
            f"Fehler: SRG SSR hat mit HTTP {e.status_code} geantwortet, aber nicht mit "
            "lesbaren Daten (kein JSON). Mit anderen Parametern lässt sich das nicht "
            "beheben. Später erneut versuchen."
        )
    # The resolver's text is in the log under `dns_resolution_failed`.
    if isinstance(e, NameResolutionError):
        return _DNS_FAILURE_MESSAGE
    # Raised by the tools with a message that already says what to do; the
    # prefix only has to name whose side the fault is on.
    if isinstance(e, InputError):
        return f"Eingabefehler: {e}"
    if isinstance(e, SourceDataError):
        return f"Datenfehler: {e}"
    # Must come before the ValueError branch, which would pass the address
    # through. No "später erneut": this is no transient fault to wait out. A
    # split-horizon resolver gives the same answer every time, and a rebinding
    # attacker is not something a retry should probe. The address and the
    # range are in the log under `ssrf_blocked_address`.
    if isinstance(e, BlockedAddressError):
        return (
            f"Konfigurationsfehler: Der SSRF-Schutz hat die Anfrage gestoppt — {e.host} "
            "löst hier auf eine nicht öffentliche Adresse auf. Das liegt an der Netz- "
            "oder DNS-Umgebung dieses Servers, nicht an der Anfrage; andere Parameter "
            "ändern daran nichts. Adresse und gesperrter Bereich stehen im Server-Log "
            "(ssrf_blocked_address)."
        )
    if isinstance(e, ValueError):
        return f"Konfigurationsfehler: {e}"
    if isinstance(e, httpx.HTTPStatusError):
        sc = e.response.status_code
        if sc == 401:
            return "Fehler 401: Ungültige API-Credentials. Bitte SRGSSR_CONSUMER_KEY und SRGSSR_CONSUMER_SECRET prüfen."
        if sc == 403:
            return (
                "Fehler 403: Zugriff verweigert. Möglicherweise fehlt der Zugriff auf diese API im gewählten Produkt."
            )
        if sc == 404:
            base = "Fehler 404: Ressource nicht gefunden. Bitte ID oder Parameter prüfen."
            return f"{base}\n\n**Tipp:** {not_found_hint}" if not_found_hint else base
        if sc == 429:
            return "Fehler 429: Rate-Limit überschritten. Bitte etwas warten und erneut versuchen."
        # The gateway answered, the service behind it did not. Measured from
        # 9.10.2026 on: every Polis call came back 503 with the gateway's own
        # fault body (`messaging.adaptors.http.flow.ServiceUnavailable`), while
        # token, weather, A/V and EPG answered normally with the same key.
        # Passing that body through handed the model a JSON blob and left open
        # whether different parameters would help. They would not — so the
        # message says so, and the body goes to the log, where the errorcode
        # is still needed for a report to SRG SSR.
        if sc in UPSTREAM_UNAVAILABLE_STATUSES:
            logger.warning("upstream_unavailable", status=sc, body=e.response.text[:200])
            return (
                f"Fehler {sc}: SRG SSR meldet den Dienst hinter diesem Werkzeug als nicht erreichbar. "
                "An der Anfrage liegt es nicht, andere Parameter ändern daran nichts. "
                "Später erneut versuchen."
            )
        base = f"API-Fehler {sc}: {e.response.text[:200]}"
        # A bad identifier does not always come back as 404. The EPG rejects an
        # unknown station with 400 (`400.01.004`), so a hint attached to 404
        # only would never reach the caller in the very case it was written
        # for. 400 means "your input was wrong" just as 404 does, and the hint
        # is what makes that recoverable.
        if sc == 400 and not_found_hint:
            return f"{base}\n\n**Tipp:** {not_found_hint}"
        return base
    # ``TimeoutError`` (builtin) comes from the retry loop's total budget,
    # ``httpx.TimeoutException`` from a single operation. To the caller both
    # mean the same thing: it took too long. Without the builtin case an
    # exhausted budget would fall through to "unerwarteter Fehler" — a message
    # that names no cause and suggests nothing.
    if isinstance(e, httpx.TimeoutException | TimeoutError):
        return "Fehler: Anfrage hat das Timeout überschritten. Bitte erneut versuchen."
    # The connection was never established, so no request went out. Until
    # 20.12.2026 this fell through to "Unerwarteter Fehler … (Typ:
    # ConnectError)": a message that names no cause, for a fault whose cause
    # is known. The socket and SSL text stays in the log, as OBS-002 requires.
    # scripts/classify_live_run.py reads the parenthesised cause.
    if isinstance(e, httpx.ConnectError):
        cause, shown = _connect_failure(e)
        via_proxy = _via_proxy(e)
        logger.warning(
            "upstream_connect_failed",
            cause=cause,
            via_proxy=via_proxy,
            root_type=type(shown).__name__,
            detail=_detail(shown),
        )
        # Through a proxy, a name that did not resolve or a connection that
        # never came about is the proxy's: this server resolves and dials
        # nothing else. A TLS failure stays as it is — it may be the proxy's
        # own handshake or the one with SRG SSR through the tunnel — and so
        # does a handshake broken off after the proxy opened the tunnel.
        if via_proxy and (cause == "dns" or (cause == "connect" and _not_connected(shown))):
            return _PROXY_UNREACHABLE_MESSAGE
        if cause == "dns":
            return _DNS_FAILURE_MESSAGE
        # No "später erneut": a certificate that is not accepted, or a peer
        # that speaks no TLS, is still so a moment later. _request_with_retry
        # does not retry it either, for the same reason.
        if cause == "tls":
            return (
                "Fehler: Die Verbindung zu SRG SSR kam nicht zustande (TLS-Aufbau "
                "fehlgeschlagen) — die Gegenstelle hat sich nicht mit einem gültigen "
                "Zertifikat ausgewiesen oder spricht kein TLS. An der Anfrage liegt es "
                "nicht, andere Parameter ändern daran nichts, ein sofortiger neuer "
                "Versuch auch nicht. Details stehen im Server-Log (upstream_connect_failed)."
            )
        return (
            "Fehler: Die Verbindung zu SRG SSR kam nicht zustande (Verbindungsaufbau "
            "fehlgeschlagen). An der Anfrage liegt es nicht, andere Parameter ändern "
            "daran nichts. Später erneut versuchen."
        )
    # A proxy between this server and SRG SSR did not open the tunnel. The
    # client follows HTTPS_PROXY, so in a corporate network this is the
    # corporate proxy. Until 20.12.2026 this fell through to "Unerwarteter
    # Fehler … (Typ: ProxyError)". The model gets the proxy's status, not its
    # reason phrase — that is the proxy's own text, and it goes to the log.
    # Never "Fehler 502": scripts/classify_live_run.py reads "Fehler NNN" as
    # the status of SRG SSR and would blame the source for the proxy's answer.
    if isinstance(e, httpx.ProxyError):
        status = _proxy_status(e)
        logger.warning("upstream_proxy_failed", proxy_status=status, detail=str(e)[:200])
        if status == 407:
            return (
                "Konfigurationsfehler: Der Proxy dieses Servers verlangt eine Anmeldung "
                "(Proxy-Antwort 407); die Anfrage hat SRG SSR nicht erreicht. Das liegt an "
                "der Proxy-Konfiguration dieses Servers, nicht an der Anfrage; andere "
                "Parameter ändern daran nichts, ein sofortiger neuer Versuch auch nicht."
            )
        if _proxy_refuses(status):
            return (
                "Konfigurationsfehler: Der Proxy dieses Servers hat die Verbindung zu SRG SSR "
                f"abgelehnt (Proxy-Antwort {status}); die Anfrage hat SRG SSR nicht erreicht. "
                "Das liegt an der Proxy-Konfiguration dieses Servers, nicht an der Anfrage; "
                "andere Parameter ändern daran nichts, ein sofortiger neuer Versuch auch nicht."
            )
        shown = f" (Proxy-Antwort {status})" if status is not None else ""
        return (
            f"Fehler: Der Proxy dieses Servers hat keine Verbindung zu SRG SSR aufgebaut{shown}; "
            "die Anfrage hat SRG SSR nicht erreicht. An der Anfrage liegt es nicht, andere "
            "Parameter ändern daran nichts. Später erneut versuchen."
        )
    # Something came back, and h11 could not read it as HTTP: garbage, an
    # HTTP/2 frame from a server that ignores ALPN, a broken header. Until
    # 20.12.2026 this was "Antwort unvollständig … Später erneut versuchen"
    # and went round the retry ladder; it will most likely look the same
    # next time, so neither happens now. Who sent it, SRG SSR or something
    # in between, the error does not say. The h11 text goes to the log.
    # scripts/classify_live_run.py reads "(Antwort kein HTTP)".
    if isinstance(e, httpx.RemoteProtocolError) and _not_http(e):
        logger.warning("upstream_response_not_http", detail=str(_exception_chain(e)[-1])[:200])
        return (
            "Fehler: Auf die Anfrage an SRG SSR kam etwas zurück, das sich nicht als HTTP "
            "lesen lässt (Antwort kein HTTP). Wer es geschickt hat, SRG SSR oder ein "
            "Netzelement dazwischen, ist von hier aus nicht zu sehen. Ein sofortiger neuer "
            "Versuch ändert daran voraussichtlich nichts."
        )
    # The connection was up, and then no complete answer came: the peer hung
    # up mid-exchange. Measured 20.12.2026 at
    # the source before the response, mid-body and at a proxy on the CONNECT
    # (the first two over TLS as well): the same hang-up is RemoteProtocolError
    # with FIN and ReadError with RST (ConnectionResetError at the root). Both
    # or neither — one message. A hang-up while the request is still being
    # sent lands here too, as ReadError: httpcore swallows the failed write
    # and reads on (measured). Until then both fell through to "Unerwarteter
    # Fehler". Who hung up, SRG SSR or something in between, the error does
    # not say, so the message does not either. The request may have gone out,
    # so no "keine Anfrage gesendet". scripts/classify_live_run.py reads
    # "(Antwort unvollständig)".
    if isinstance(e, httpx.RemoteProtocolError | httpx.ReadError):
        root = _exception_chain(e)[-1]
        logger.warning(
            "upstream_response_incomplete",
            exc_type=type(e).__name__,
            root_type=type(root).__name__,
            detail=str(root)[:200],
        )
        return (
            "Fehler: Auf die Anfrage an SRG SSR kam keine vollständige Antwort "
            "(Antwort unvollständig) — die Verbindung endete mitten im Austausch. Wer "
            "aufgelegt hat, SRG SSR oder ein Netzelement dazwischen, ist von hier aus nicht "
            "zu sehen. An der Anfrage liegt es nicht, andere Parameter ändern daran nichts. "
            "Später erneut versuchen."
        )
    # Defense-in-Depth (OBS-002): never include str(e) in the user-facing
    # message — internals like resolved hostnames or socket details would
    # otherwise reach the LLM. Full exception incl. stacktrace is logged to
    # stderr via structlog.
    #
    # This branch only guards what reaches it. The SSRF guard's own DNS
    # failure is NameResolutionError, above; until 18.12.2026 it was a
    # ValueError and passed the gaierror text through the
    # "Konfigurationsfehler" branch while this comment named gaierror as
    # masked. A DNS failure at connect time landed here until 20.12.2026, as
    # ConnectError("[Errno -2] Name or service not known"); it now has its
    # own branch above, as do httpx.ProxyError, RemoteProtocolError and
    # ReadError since the same day. What still lands here: the transport
    # errors that are none of these. httpx.WriteError is not among them in
    # practice: httpcore 1.0.9 swallows a failed write over HTTP/1.1 and
    # reads on, so a hang-up while the request is still being sent arrives
    # as ReadError, above (measured 20.12.2026; a test fails if that changes).
    logger.error("unhandled_exception", exc_type=type(e).__name__, exc_info=e)
    return f"Unerwarteter Fehler. Details siehe Server-Log (Typ: {type(e).__name__})."


def _build_error_response(e: Exception, not_found_hint: str | None = None) -> "ToolErrorResponse":  # noqa: F821 — lazy import to keep _models -> _http acyclic
    """Wrap :func:`_handle_error`'s localised message in the typed
    :class:`ToolErrorResponse` model (SDK-002 Option A).

    Imported lazily to avoid a circular import: ``_models`` does not depend
    on ``_http`` and we want to keep it that way.
    """
    from srgssr_mcp._models import ToolErrorResponse

    return ToolErrorResponse(
        error_type=type(e).__name__,
        message=_handle_error(e, not_found_hint=not_found_hint),
    )


def _query_variants(query: str) -> list[str]:
    """Returns deduplicated query variants for fuzzy retry.

    Generates the original query plus normalized forms (ASCII-folded for
    diacritic-insensitive matching, lowercased, title-cased) so that a search
    for "Zurich" still hits "Zürich" upstream and vice versa.
    """
    seen: set[str] = set()
    variants: list[str] = []
    folded = "".join(c for c in unicodedata.normalize("NFKD", query) if not unicodedata.combining(c))
    for v in (query, folded, query.lower(), folded.lower(), query.title(), folded.title()):
        v = v.strip()
        if v and v not in seen:
            seen.add(v)
            variants.append(v)
    return variants
