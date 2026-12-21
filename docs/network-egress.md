# Network-Layer Egress Control (SEC-021)

This document describes the **network-layer** egress control plan for `srgssr-mcp` deployments that use the `sse` or `streamable-http` transport (as opposed to the default `stdio` transport, where the process runs in the MCP client's user context and a network-layer firewall does not apply).

The **code-layer** allowlist (`ALLOWED_HOSTS = {"api.srgssr.ch"}` in `src/srgssr_mcp/_http.py`) is the primary control and is always active. One host covers everything: the OAuth2 token endpoint and every data endpoint. This document covers the second defense-in-depth layer for production deployments.

## Goal

Restrict the server pod / container / VM to outbound TCP 443 traffic to `api.srgssr.ch` only. Block:

- Cloud metadata services (`169.254.169.254`, `fd00:ec2::254`, …) — already enforced at code layer, but defense-in-depth at network layer is recommended.
- Internal services (private RFC1918 ranges, `127.0.0.0/8`).
- Arbitrary public internet endpoints.
- Outbound DNS to non-trusted resolvers.

## Kubernetes NetworkPolicy

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: srgssr-mcp-egress
  namespace: srgssr-mcp
spec:
  podSelector:
    matchLabels:
      app: srgssr-mcp
  policyTypes:
    - Egress
  egress:
    # Allow DNS to cluster DNS only
    - to:
        - namespaceSelector:
            matchLabels:
              kubernetes.io/metadata.name: kube-system
          podSelector:
            matchLabels:
              k8s-app: kube-dns
      ports:
        - protocol: UDP
          port: 53
        - protocol: TCP
          port: 53
    # Allow HTTPS to api.srgssr.ch (resolved IP range — refresh periodically
    # or use an egress gateway / service-mesh that supports DNS-based rules)
    - to:
        - ipBlock:
            cidr: 0.0.0.0/0
            except:
              - 10.0.0.0/8
              - 172.16.0.0/12
              - 192.168.0.0/16
              - 169.254.0.0/16
              - 127.0.0.0/8
      ports:
        - protocol: TCP
          port: 443
```

For DNS-name-based egress (recommended), pair this with an egress gateway like **Istio**, **Cilium**, or **Calico** that resolves `api.srgssr.ch` and dynamically programs the firewall:

```yaml
# Cilium CiliumNetworkPolicy with FQDN matching
apiVersion: cilium.io/v2
kind: CiliumNetworkPolicy
metadata:
  name: srgssr-mcp-egress-fqdn
spec:
  endpointSelector:
    matchLabels:
      app: srgssr-mcp
  egress:
    - toFQDNs:
        - matchName: api.srgssr.ch
      toPorts:
        - ports:
            - port: "443"
              protocol: TCP
    - toEndpoints:
        - matchLabels:
            k8s:io.kubernetes.pod.namespace: kube-system
            k8s:k8s-app: kube-dns
      toPorts:
        - ports:
            - port: "53"
              protocol: UDP
          rules:
            dns:
              - matchPattern: "*"
```

## AWS Security Group

For ECS / EC2 deployments, attach a security group with restrictive egress rules:

```hcl
resource "aws_security_group" "srgssr_mcp" {
  name        = "srgssr-mcp"
  description = "srgssr-mcp egress: HTTPS to SRG SSR API only"
  vpc_id      = var.vpc_id

  # Egress: HTTPS only, to public CIDR ranges (refine via prefix list if
  # SRG SSR publishes one, or use VPC endpoints + AWS PrivateLink if available)
  egress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
    description = "HTTPS to api.srgssr.ch (refine to specific CIDR if known)"
  }

  # Egress: DNS to VPC resolver only
  egress {
    from_port   = 53
    to_port     = 53
    protocol    = "udp"
    cidr_blocks = [var.vpc_cidr]
    description = "DNS to VPC resolver"
  }
}
```

## Cloudflare WARP / Zero Trust

For deployments behind Cloudflare WARP, configure a Zero Trust policy:

```
Action: Allow
Selector: Domain
Value:   api.srgssr.ch

Action: Block
Selector: All
```

## Verification After Deployment

```bash
# From inside the pod / container / VM:
$ curl -v https://api.srgssr.ch/oauth/v1/accesstoken
# Expected: TCP connect succeeds, TLS handshake succeeds.

$ curl -v https://example.com
# Expected: TCP connect blocked / times out — egress policy denies.

$ curl -v http://169.254.169.254/latest/meta-data/
# Expected: blocked — cloud metadata IP in blocklist (also enforced at code layer).
```

## DNS Rebinding (SEC-005)

`_validate_url_safe` resolves the URL hostname and rejects any IP that
falls in `_BLOCKED_IP_NETWORKS`. A passed check is remembered for **5
minutes** (`DNS_PIN_TTL_SECONDS`); within that time the guard does not
resolve again.

**No connection uses the checked address.** httpx resolves the name
itself, once per new connection, every retry included. A transport that
would connect to the checked address (`PinnedDNSTransport` in earlier
code comments) was prototyped for SEC-005 but never shipped: commit
`da43df6` records that it was incompatible with respx. Until 20.12.2026
this page, `SECURITY.md` and the code comments said the window was
closed. It is not.

Measured 20.12.2026 without a proxy, through `_api_get`, with a
resolver that answers first with a public address and then with
`127.0.0.1`, where a listener counts connections:

| Sequence | Guard resolves | httpx resolves | Connections to `127.0.0.1` | Model sees |
|---|---|---|---|---|
| guard checks (public), then rebinding; cache as shipped (300 s) | 0× | 4× → `127.0.0.1`, one per attempt | 4, each opening with a TLS ClientHello | «… (Verbindungsaufbau fehlgeschlagen) …» |
| same sequence, cache off (`DNS_PIN_TTL_SECONDS = 0`) | 1× → `127.0.0.1`, blocked | — | 0 | «Konfigurationsfehler: Der SSRF-Schutz hat die Anfrage gestoppt …» |
| the guard's lookup gets the public address, every later one `127.0.0.1`; cache on or off | 1× | 4× → `127.0.0.1` | 4 | «… (Verbindungsaufbau fehlgeschlagen) …» |

So the cache widens the window: one public answer buys five minutes in
which every new connection goes wherever DNS points. Without the cache,
the guard catches a rebinding that is already in effect when it looks,
but not a resolver that answers the guard and the connection
differently. `test_the_address_check_and_the_connection_resolve_separately`
in `tests/test_unit.py` holds the three rows; if it goes red, change
this table with it.

### Why the check cache stays

Removing the cache was prepared on 21.12.2026 and dropped after measuring
what it costs. It would have bought little. Whoever controls the answers
for `api.srgssr.ch` answers the check with a public address and the
connection with a private one — the third row above, which the cache does
not touch. Classic DNS rebinding needs control of the domain, and that lies
with SRG SSR. What removal would catch is an address that is private when
the guard looks and was public on a check less than five minutes earlier.
Even then the request reaches that host only if it presents a valid
certificate for `api.srgssr.ch`; otherwise it gets a handshake attempt and
no HTTP byte (measured for the proxy case below).

The cost, measured 21.12.2026 in a cloud container whose resolver
(`options timeout:2 attempts:3`, no local cache) throttles lookups that come
in quick succession: back to back, roughly every 51st lookup timed out and
was answered on the retry two seconds later; 50 ms apart, none of 540. A
listing without a letter filter makes 27 requests, and httpx resolves once
for each new connection:

| `srgssr_video_get_shows` without a letter filter, 10 calls 1 s apart | Lookups (guard + httpx) | Time per call | Calls with a 2 s timeout |
|---|---|---|---|
| with the cache | 1 + 27 | 41–75 ms | 0 of 10 |
| without | 27 + 27 | 2044–2145 ms | 10 of 10 |

Each call ran on a fresh client, so httpx opened 27 connections, each to a
local listener that closed it, one attempt per request. Back to back, the
cache does not prevent the timeout either: five of ten calls with it ran
into one, all ten without. The guard resolves on the event loop, so a
timeout there holds every other tool call too — two of the ten without the
cache, one with. Not measured: a warm connection pool, where httpx resolves
less while the guard without the cache still resolves 27 times; and hosts
with a caching stub resolver (macOS, Windows, systemd-resolved), where the
burst likely costs nothing.

`test_a_listing_without_a_letter_filter_checks_the_address_once` holds the
one check; if it goes red because the cache went, weigh this again.

What would close the window instead of moving it: connecting to the
checked address. httpx 0.29.0 takes no network backend on its transport,
so that means httpcore internals; it would also spare the lookups httpx
makes. Until then the window is an accepted risk, recorded in
[SECURITY.md](../SECURITY.md#sec-005--dns-rebinding-window-between-check-and-connect).

What narrows the window, short of a proxy:

- **HTTP keepalive on the shared httpx client** (`SDK-001`) — a pooled
  connection is not resolved again.
- **TLS** — the client verifies the certificate for `api.srgssr.ch`. An
  internal host reached this way gets a handshake; the request itself
  reaches only a host that presents a certificate for `api.srgssr.ch`
  from a CA the client trusts (measured for the proxy case below).
- **An OS-level DNS cache**, where one runs (nscd, systemd-resolved), can
  make both lookups see the same answer, but only for the record's TTL,
  and whoever controls the answer also sets the TTL. glibc alone caches
  nothing. Not measured here.

For deployments where this is not enough — multi-tenant clouds,
less-trusted DNS resolvers, or scopes beyond a single SRG-controlled
host — close the gap with a **network-layer egress proxy** that performs
DNS resolution and pinning itself:

```
+--------------+    HTTPS_PROXY=http://smokescreen:4750
| srgssr-mcp   | ----------------------------------------+
+--------------+                                         |
                                              +--------------------+
                                              | Stripe Smokescreen |
                                              |  - allowlist       |
                                              |  - DNS pinning     |
                                              |  - block private   |
                                              +--------------------+
                                                         |
                                              api.srgssr.ch:443 only
```

The application sets `HTTPS_PROXY` and stays unaware of the pinning;
Smokescreen does the single resolution + IP-block enforcement at the
proxy level.

**Behind a proxy, the in-process IP check is skipped.** The proxy
resolves the name with its own resolver; no lookup on the server's
machine takes part in the connection, so a local check would examine an
address nothing uses. Measured 20.12.2026 behind a real proxy: with the
pin cache warm, a request reached SRG SSR without a single local lookup;
with it cold and a local resolver that does not know `api.srgssr.ch` —
common where only the proxy resolves external names — the guard stopped
every request before the proxy was asked. `_validate_url_safe` therefore
asks the server's HTTP client whether it routes the URL through a proxy
(`HTTPS_PROXY`, minus `NO_PROXY`) and, if so, checks scheme and allowlist
only. The log records this once per client:

```json
{"host": "api.srgssr.ch", "event": "ssrf_ip_check_left_to_proxy", "level": "info", "logger": "mcp.srgssr.http", "timestamp": "2026-12-20T15:38:25.626992Z"}
```

What follows for operators:

- **With Smokescreen** (or any proxy that enforces an IP blocklist),
  nothing is lost: the check sits where the connection is made.
- **With a generic forward proxy** that does not block private ranges,
  no component blocks them any more. The in-process check never bound
  such a proxy's own resolution, but where both resolvers share an
  upstream it was at least an indication. What still stands between a
  wrong address and the request is TLS: the client verifies the
  certificate for `api.srgssr.ch` inside the tunnel. Measured 20.12.2026
  with a proxy that tunnels `CONNECT api.srgssr.ch:443` to a local TLS
  host: with a self-signed certificate, and with one from a trusted CA
  for another name, that host saw one handshake attempt and no HTTP byte;
  the model got «(TLS-Aufbau fehlgeschlagen)», and nothing was retried.
  The control run, with a certificate for `api.srgssr.ch` from a CA the
  client trusts, delivered the whole request to that host, bearer token
  included. So the line holds exactly as far as the trust store: a host
  that can present a valid certificate for `api.srgssr.ch` gets
  everything. If that is not enough for your threat model, use a proxy
  that enforces the blocklist.
- **`NO_PROXY` exempting `api.srgssr.ch`** sends the request direct, and
  the in-process check applies as without a proxy.

## Maintenance

- **DNS-name-based egress** is preferred over CIDR allowlists; SRG SSR's IP ranges may change without notice.
- **Keep the network layer in sync with `ALLOWED_HOSTS`.** The code-layer allowlist is the source of truth; a host added there without the matching firewall rule fails at connect time instead of being cleanly rejected.
- Re-run verification after **any** infrastructure change (Terraform apply, Helm upgrade, security-group edit).
- Audit logs from the egress firewall should be ingested into the same SIEM as the application logs (`structlog` JSON on stderr — see [README → Logging](../README.md#logging)).

## References

- Code-layer allowlist: [`src/srgssr_mcp/_http.py`](../src/srgssr_mcp/_http.py) (`ALLOWED_HOSTS`, `_validate_url_safe`, `DNS_PIN_TTL_SECONDS`)
- Findings: [`audits/2026-04-30-srgssr-mcp/findings/SEC-004-ssrf-prevention.md`](../audits/2026-04-30-srgssr-mcp/findings/SEC-004-ssrf-prevention.md), [`audits/2026-04-30-srgssr-mcp/findings/SEC-021-egress-allowlist.md`](../audits/2026-04-30-srgssr-mcp/findings/SEC-021-egress-allowlist.md)
- SEC-005 audit finding: [`audits/2026-05-05T041445-Z-srgssr-mcp/findings/SEC-005-dns-rebinding-toctou.md`](../audits/2026-05-05T041445-Z-srgssr-mcp/findings/SEC-005-dns-rebinding-toctou.md)
- [Stripe Smokescreen](https://github.com/stripe/smokescreen) — egress proxy with built-in DNS pinning
