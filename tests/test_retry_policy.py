"""Retry policy toward the SRG SSR API gateway (ARCH-014).

Four questions this file answers: what is retried, how fast, how long, and
whether the ceilings the constants claim are ceilings the code holds.
"""

import asyncio
import socket
import struct
import time

import httpx
import pytest
import respx

from srgssr_mcp import _http as h
from srgssr_mcp._http import (
    RETRY_ATTEMPTS,
    RETRY_MAX_DELAY,
    RETRY_TOTAL_BUDGET,
    TOKEN_URL,
    WEATHER_BASE,
)

URL = f"{WEATHER_BASE}/geolocations"

# Wall-clock numbers for the deadline test below, spread far enough apart that
# scheduler jitter cannot move the outcome. The budget is ~1000x the measured
# steady-state overhead of a warmed-up call; the assertion tolerates 5x the
# budget in jitter; the response is another ~3x beyond that, so a deadline
# that fails to cut misses by seconds rather than by milliseconds.
_BUDGET = 0.5
_CUT_BY = 2.5
_SLOW_RESPONSE = 8.0


def _resp(status: int, retry_after: str | None = None) -> httpx.Response:
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    return httpx.Response(status, headers=headers)


def _status_error(status: int, retry_after: str | None = None) -> httpx.HTTPStatusError:
    return httpx.HTTPStatusError("boom", request=None, response=_resp(status, retry_after))


# --- What is retried --------------------------------------------------------


@respx.mock
async def test_retries_a_503_then_succeeds():
    route = respx.get(URL).mock(side_effect=[httpx.Response(503), httpx.Response(200, json={})])
    await h._api_get(URL)
    assert route.call_count == 2


@respx.mock
async def test_retries_a_connect_error():
    route = respx.get(URL).mock(side_effect=[httpx.ConnectError(""), httpx.Response(200, json={})])
    await h._api_get(URL)
    assert route.call_count == 2


@respx.mock
async def test_a_404_fails_fast_without_retry():
    """A 4xx is a statement about the request, not about the moment."""
    route = respx.get(URL).mock(return_value=httpx.Response(404))
    with pytest.raises(httpx.HTTPStatusError):
        await h._api_get(URL)
    assert route.call_count == 1


@respx.mock
async def test_a_429_is_retried_although_it_is_a_4xx():
    route = respx.get(URL).mock(side_effect=[httpx.Response(429), httpx.Response(200, json={})])
    await h._api_get(URL)
    assert route.call_count == 2


@respx.mock
async def test_attempts_are_bounded():
    route = respx.get(URL).mock(return_value=httpx.Response(503))
    with pytest.raises(httpx.HTTPStatusError):
        await h._api_get(URL)
    assert route.call_count == RETRY_ATTEMPTS


@respx.mock
async def test_a_gateway_redirect_is_not_retried():
    """An unregistered basepath answers 302 forever — repeating it changes nothing.

    ``_raise_for_redirect`` turns it into a ``ValueError`` ("Konfigurationsfehler"),
    which the loop must let through rather than treat as a transient fault.
    """
    route = respx.get(URL).mock(return_value=httpx.Response(302, headers={"location": "https://developer.srgssr.ch"}))
    with pytest.raises(ValueError, match="nicht registriert"):
        await h._api_get(URL)
    assert route.call_count == 1


async def test_a_dns_failure_is_not_retried(monkeypatch):
    """Decided 18.12.2026; the reasons are in ``_request_with_retry``'s docstring.

    The temporary kind (``EAI_AGAIN``) on purpose: it is the one a retry looks
    right for. The lookup is synchronous and the tools fan out, so a ladder
    here would block the event loop once per attempt per branch, outside the
    budget. A change to this is a change to that decision, not a fix.
    """
    lookups = []

    def _temporarily_failing(*_a, **_kw):
        lookups.append(1)
        raise socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")

    monkeypatch.setattr(h.socket, "getaddrinfo", _temporarily_failing)
    with pytest.raises(h.NameResolutionError):
        await h._api_get(URL)
    assert len(lookups) == 1


# A TLS failure gives the same answer to every attempt. Measured 20.12.2026
# against a local peer that speaks no TLS, with real waits: 4 connections and
# 11.7 to 18.8 s per call (three runs) — up to three quarters of the budget,
# for an answer that was certain after the first handshake. Real peers here,
# not a mocked ConnectError: whether a failure is TLS is read from the chain
# httpx builds, and only httpx can build it.


class _Peer:
    """A local TCP peer that counts the connections it is offered."""

    def __init__(self, reply: bytes | None):
        self.reply = reply  # None: hang up after the ClientHello
        self.connections = 0

    async def __call__(self, reader, writer):
        self.connections += 1
        await reader.read(1)
        if self.reply is not None:
            writer.write(self.reply)
            await writer.drain()
            await reader.read()  # stay open until the client gives up
        writer.close()

    async def url_of(self, server) -> str:
        return f"https://127.0.0.1:{server.sockets[0].getsockname()[1]}/"


async def _connections_for(reply: bytes | None) -> tuple[int, str]:
    peer = _Peer(reply)
    server = await asyncio.start_server(peer, "127.0.0.1", 0)
    url = await peer.url_of(server)
    h._http_client = httpx.AsyncClient(trust_env=False)  # conftest closes it
    try:
        with pytest.raises(httpx.ConnectError):
            await h._request_with_retry("GET", url)
    finally:
        server.close()
    return peer.connections, url


async def test_a_tls_failure_is_not_retried():
    """A peer that answers the ClientHello in plain HTTP: `ssl.SSLError`, every time."""
    connections, _ = await _connections_for(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
    assert connections == 1


async def test_a_handshake_broken_off_is_still_retried():
    """`SSLEOFError` is an `SSLError`, but the peer only hung up — that may pass.

    With RST instead of FIN the same event is a `ConnectionResetError`, which
    nobody would think of not retrying.
    """
    connections, _ = await _connections_for(None)
    assert connections == RETRY_ATTEMPTS


async def test_a_tls_failure_says_where_it_stopped(caplog):
    """No response came, so it is a give-up — after one attempt, not four."""
    _, url = await _connections_for(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
    [event] = _gave_up(caplog)
    assert event["url"] == url
    assert event["attempts"] == 1
    assert event["exc_type"] == "ConnectError"


# A proxy that refuses the tunnel. Measured 20.12.2026 with a local proxy and
# real waits: 407 and 403 each cost 4 CONNECTs and 10.8 to 19.3 s per call
# (three runs) — the same ladder as TLS, for the same certain answer. A 4xx
# from the proxy is handled like a 4xx from the source: not retried, except
# 429. A 5xx says the proxy did not get through, and that may pass.


async def _connects_for(status_line: bytes) -> int:
    connects = []

    async def proxy(reader, writer):
        connects.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(b"HTTP/1.1 " + status_line + b"\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(proxy, "127.0.0.1", 0)
    h._http_client = httpx.AsyncClient(  # conftest closes it
        proxy=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", trust_env=False
    )
    try:
        with pytest.raises(httpx.ProxyError):
            await h._request_with_retry("GET", URL)
    finally:
        server.close()
    assert all(c.startswith(b"CONNECT ") for c in connects), "the proxy was not asked for a tunnel"
    return len(connects)


@pytest.mark.parametrize(
    "status_line, expected",
    [
        (b"407 Proxy Authentication Required", 1),
        (b"403 Forbidden", 1),
        (b"429 Too Many Requests", RETRY_ATTEMPTS),
        (b"502 Bad Gateway", RETRY_ATTEMPTS),
    ],
    ids=["407", "403", "429", "502"],
)
async def test_a_proxy_refusal_is_not_retried_a_proxy_failure_is(status_line, expected):
    assert await _connects_for(status_line) == expected


async def test_a_proxy_refusal_says_where_it_stopped(caplog):
    await _connects_for(b"407 Proxy Authentication Required")
    [event] = _gave_up(caplog)
    assert event["url"] == URL
    assert event["attempts"] == 1
    assert event["exc_type"] == "ProxyError"


# A hang-up mid-exchange stays retried (20.12.2026). Its type does not say
# whether it lasts — a peer that dropped one connection may well answer the
# next — and nothing in it argues for an exception to the rule for transport
# errors. Unlike the two exits above, this is the default, pinned down so a
# future exit list does not take it along. FIN and RST: the same event comes
# as RemoteProtocolError and as ReadError (measured). A body cut short is the
# case the exit below must not take along: its root comes from h11 too
# ("peer closed connection …"), like the texts of an answer that is no HTTP.


@pytest.mark.parametrize(
    "send, rst",
    [(b"", False), (b"", True), (b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\n{}", False)],
    ids=["fin", "rst", "mid-body-fin"],
)
async def test_a_hang_up_is_retried(send, rst):
    connections = []

    async def peer(reader, writer):
        connections.append(1)
        await reader.readuntil(b"\r\n\r\n")
        if len(connections) == 1:
            if send:
                writer.write(send)
                await writer.drain()
                await asyncio.sleep(0.05)
            if rst:  # linger on, timeout 0: close sends RST instead of FIN
                writer.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            writer.close()
            return
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(peer, "127.0.0.1", 0)
    h._http_client = httpx.AsyncClient(trust_env=False)  # conftest closes it
    try:
        resp = await h._request_with_retry("GET", f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/")
    finally:
        server.close()
    assert resp.status_code == 200
    assert len(connections) == 2


# An answer that is no HTTP h11 can read is not retried (20.12.2026): it will
# most likely look the same next time. Measured with real waits against a
# local peer, the ladder cost 4 connections and 10.2 to 20.2 s per call. Not
# a certainty like a rejected certificate — a pool with one broken backend
# could answer the next connection properly — and that is the trade made
# here. The same three texts as the hang-up test's neighbours in test_unit.


@pytest.mark.parametrize(
    "reply",
    [b"GARBAGE\r\n\r\n", b"\x00\x00\x00\x04\x00\x00\x00\x00\x00", b"HTTP/1.1 200 OK\r\nkein doppelpunkt\r\n\r\n"],
    ids=["status-line", "http2-frame", "header-line"],
)
async def test_an_answer_that_is_no_http_is_not_retried(reply, caplog):
    connections = []

    async def peer(reader, writer):
        connections.append(1)
        await reader.readuntil(b"\r\n\r\n")
        writer.write(reply)
        await writer.drain()
        await asyncio.sleep(0.05)
        writer.close()

    server = await asyncio.start_server(peer, "127.0.0.1", 0)
    h._http_client = httpx.AsyncClient(trust_env=False)  # conftest closes it
    try:
        with pytest.raises(httpx.RemoteProtocolError):
            await h._request_with_retry("GET", f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/")
    finally:
        server.close()
    assert len(connections) == 1
    [event] = _gave_up(caplog)
    assert event["attempts"] == 1
    assert event["exc_type"] == "RemoteProtocolError"


# --- How fast ---------------------------------------------------------------


class TestRetryDelay:
    def test_retry_after_seconds_beats_the_curve(self):
        """The header sits outside anything the curve can reach at this attempt."""
        exc = _status_error(503, "13")
        for _ in range(20):
            assert h.retry_delay(1, exc) >= 13.0

    def test_retry_after_http_date_is_read(self):
        """RFC 9110 allows both forms; a date is not an exception to handle later."""
        from datetime import UTC, datetime, timedelta
        from email.utils import format_datetime

        when = datetime.now(UTC) + timedelta(seconds=12)
        exc = _status_error(503, format_datetime(when, usegmt=True))
        assert 9.0 <= h.retry_delay(1, exc) <= 16.0

    @pytest.mark.parametrize("bad", ["tomorrow", "", "-5", "12.5"])
    def test_an_unparseable_retry_after_falls_back_to_the_curve(self, bad):
        """A malformed header must not become a crash on the error path."""
        exc = _status_error(503, bad)
        assert h.retry_delay(1, exc) <= 3.0

    def test_retry_after_on_a_404_is_ignored(self):
        """Only 429 and 503 carry a meaningful Retry-After per RFC 9110."""
        assert h.retry_delay(1, _status_error(404, "600")) <= 3.0

    def test_the_delay_is_spread(self):
        draws = {h.retry_delay(1, None) for _ in range(30)}
        assert len(draws) > 1, "delay is deterministic — jitter is missing"
        assert all(1.0 <= d <= 3.0 for d in draws)

    def test_retry_after_jitter_never_goes_below_the_hinted_value(self):
        """Coming back early would ignore the very header we just read."""
        exc = _status_error(429, "5")
        for _ in range(30):
            assert h.retry_delay(1, exc) >= 5.0

    def test_the_cap_is_a_real_bound_not_a_midpoint(self):
        """RETRY_MAX_DELAY must hold even when jitter swings up.

        Capping before jitter let a 20s ceiling grow to 30s on the exponential
        path and 25s on the Retry-After path. Found by a Codex review on
        parlament-mcp#35, on this same pattern.
        """
        exc = _status_error(429, "86400")
        for attempt in range(8):
            for _ in range(20):
                assert h.retry_delay(attempt, None) <= RETRY_MAX_DELAY
                assert h.retry_delay(attempt, exc) <= RETRY_MAX_DELAY

    def test_an_absurd_retry_after_lands_exactly_on_the_cap(self):
        assert h.retry_delay(0, _status_error(503, "86400")) == RETRY_MAX_DELAY


# --- How long ---------------------------------------------------------------


def test_the_budget_stays_under_the_mcp_client_default():
    """The anchor is measured, not guessed."""
    from mcp.shared._httpx_utils import MCP_DEFAULT_TIMEOUT

    assert RETRY_TOTAL_BUDGET < MCP_DEFAULT_TIMEOUT


@respx.mock
async def test_a_wait_that_outlasts_the_budget_is_not_taken(monkeypatch):
    """A wait the caller will not be around for is a wait for nobody."""
    monkeypatch.setattr(h, "RETRY_MAX_DELAY", 3600.0)  # rule out the cap as the reason
    route = respx.get(URL).mock(return_value=_resp(503, "3600"))
    with pytest.raises(httpx.HTTPStatusError):
        await h._api_get(URL)
    assert route.call_count == 1, "no time left after the first 503"


@respx.mock
async def test_a_slow_response_is_cut_by_the_wall_clock_deadline(monkeypatch, real_sleep):
    """The budget must bind even when the httpx timeout never fires.

    httpx applies its timeout per operation and the read timeout restarts with
    every chunk, so a slowly trickling answer can outlast the budget without
    any single read timing out.

    Deliberately using the *real* sleep: a clock that only advances when
    something sleeps cannot refute a guarantee about real time — that blind
    spot is exactly what let this defect through in the sibling servers.

    The budget used to be 0.05s, which was smaller than the one-off cost of
    the first call through the client. Measured over 20 calls: 0.4ms typical,
    but up to 99.5ms on the first. When that spike landed, the budget was gone
    before any request went out, the loop took its "no attempt possible"
    branch and raised ``httpx.ConnectTimeout`` instead of the builtin
    ``TimeoutError`` — a failure that says nothing about the deadline. The
    warm-up call pays that cost outside the measured window, so the budget
    only has to cover steady-state overhead, and the margins below are wide
    rather than tight.
    """
    # Warm-up, still on the full default budget: builds the client and pays
    # whatever else the first call through it costs.
    route = respx.get(URL).mock(return_value=httpx.Response(200, json={}))
    await h._api_get(URL)

    monkeypatch.setattr(h, "RETRY_TOTAL_BUDGET", _BUDGET)

    async def _slow(request):
        await real_sleep(_SLOW_RESPONSE)
        return httpx.Response(200, json={})

    route.mock(side_effect=_slow)
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        await h._api_get(URL)
    elapsed = time.monotonic() - started

    # Two-sided on purpose. The upper bound is the guarantee: a response that
    # would have taken _SLOW_RESPONSE was cut. The lower bound says the cut
    # came from the budget rather than from something failing straight away —
    # a deadline computed wrong sails through an upper bound alone.
    assert elapsed >= _BUDGET / 2, f"cut too early to be the budget: {elapsed:.3f}s"
    assert elapsed < _CUT_BY, f"deadline did not cut: {elapsed:.2f}s"


def test_an_exhausted_budget_reads_as_a_timeout_not_an_unexpected_error():
    """The budget raises the builtin TimeoutError, not an httpx one.

    Without the builtin case in _handle_error an exhausted budget fell into
    "Unerwarteter Fehler" — a message that names no cause and suggests nothing.
    """
    assert "Timeout" in h._handle_error(TimeoutError())


# --- One budget for the token refresh and the request it authorises ---------


@respx.mock
async def test_the_token_refresh_and_the_request_share_one_budget(monkeypatch, real_sleep):
    """A cold cache must not buy a second full budget.

    Two independent budgets would let the token spend 25s and the call another
    25s — 50s against a 30s client default, with each half looking innocent on
    its own. The deadline is therefore opened in ``_api_get`` and handed down.

    The token here *succeeds* but eats most of the budget. What is left is too
    little for the request, so the request must be cut short.

    A failing token would not discriminate: it aborts the call under either
    design. Only a slow-but-successful one separates them — with two budgets
    the request gets a fresh full one and simply succeeds.
    """
    h._token_cache["access_token"] = None
    h._token_cache["expires_at"] = 0.0
    monkeypatch.setattr(h, "RETRY_TOTAL_BUDGET", 1.0)
    monkeypatch.setattr(h, "_get_credentials", lambda: ("key", "secret"))

    async def _slow_token(request):
        await real_sleep(0.7)
        return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})

    async def _slow_api(request):
        await real_sleep(0.6)
        return httpx.Response(200, json={"ok": True})

    respx.post(TOKEN_URL).mock(side_effect=_slow_token)
    respx.get(URL).mock(side_effect=_slow_api)

    # 0.7s spent on the token leaves 0.3s — less than the 0.6s the request
    # needs. Shared: cut. Separate: the request would get a fresh 1.0s and win.
    with pytest.raises(TimeoutError):
        await h._api_get(URL)


@respx.mock
async def test_the_token_endpoint_is_retried(monkeypatch):
    """A briefly unreachable token endpoint used to fail every tool call outright."""
    h._token_cache["access_token"] = None
    h._token_cache["expires_at"] = 0.0
    monkeypatch.setattr(h, "_get_credentials", lambda: ("key", "secret"))

    token_route = respx.post(TOKEN_URL).mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(200, json={"access_token": "t", "expires_in": 3600}),
        ]
    )
    respx.get(URL).mock(return_value=httpx.Response(200, json={"ok": True}))

    assert await h._api_get(URL) == {"ok": True}
    assert token_route.call_count == 2


@respx.mock
async def test_bad_credentials_still_fail_fast(monkeypatch):
    """A 401 from the token endpoint is not transient — retrying it just waits."""
    h._token_cache["access_token"] = None
    h._token_cache["expires_at"] = 0.0
    monkeypatch.setattr(h, "_get_credentials", lambda: ("key", "secret"))
    token_route = respx.post(TOKEN_URL).mock(return_value=httpx.Response(401))

    with pytest.raises(httpx.HTTPStatusError):
        await h._api_get(URL)
    assert token_route.call_count == 1


# --- Giving up leaves a trace -----------------------------------------------
#
# From 14.12.2026 on, every video call hung for the whole budget. The log held
# the token request and then `tool_failed` with an empty error: httpx records a
# request only once a response arrives, and str(TimeoutError()) is "". Which
# URL had hung, and for how long, stood in no line at all.


def _gave_up(caplog) -> list[dict]:
    return [r.msg for r in caplog.records if isinstance(r.msg, dict) and r.msg.get("event") == "http_gave_up"]


@respx.mock
async def test_a_request_cut_by_the_budget_says_where_and_how_long(monkeypatch, real_sleep, caplog):
    """The incident's shape: one request, no answer, the budget runs out."""
    respx.get(URL).mock(return_value=httpx.Response(200, json={}))
    await h._api_get(URL)  # warm-up outside the budget, as in the deadline test

    monkeypatch.setattr(h, "RETRY_TOTAL_BUDGET", _BUDGET)

    async def _hang(request):
        await real_sleep(_SLOW_RESPONSE)
        return httpx.Response(200, json={})

    respx.get(URL).mock(side_effect=_hang)
    with pytest.raises(TimeoutError):
        await h._api_get(URL, params={"bu": "srf"})

    [event] = _gave_up(caplog)
    assert event["url"] == URL
    assert event["params"] == {"bu": "srf"}
    assert event["attempts"] == 1
    assert event["exc_type"] == "TimeoutError"
    # The duration is the point of the line, so it has to be the real one.
    assert _BUDGET / 2 <= event["elapsed_sec"] < _CUT_BY


@respx.mock
async def test_exhausted_retries_say_how_many_went_out(caplog):
    respx.get(URL).mock(return_value=httpx.Response(503))
    with pytest.raises(httpx.HTTPStatusError):
        await h._api_get(URL)
    [event] = _gave_up(caplog)
    assert event["attempts"] == RETRY_ATTEMPTS
    assert event["exc_type"] == "HTTPStatusError"


@respx.mock
async def test_a_4xx_is_an_answer_not_a_give_up(caplog):
    """A 404 came back on the first try; there is nothing to give up on."""
    respx.get(URL).mock(return_value=httpx.Response(404))
    with pytest.raises(httpx.HTTPStatusError):
        await h._api_get(URL)
    assert _gave_up(caplog) == []


@respx.mock
async def test_a_success_after_a_retry_leaves_no_give_up(caplog):
    respx.get(URL).mock(side_effect=[httpx.Response(503), httpx.Response(200, json={})])
    await h._api_get(URL)
    assert _gave_up(caplog) == []
