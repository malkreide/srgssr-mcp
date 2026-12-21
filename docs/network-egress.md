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
minutes** (`DNS_PIN_TTL_SECONDS`), with every address it passed; within
that time the guard does not resolve again.

**Connections go to the checked addresses** (since 21.12.2026). The shared
client's direct connections open through `_PinnedBackend`, which takes the
addresses from that record and tries them in the resolver's order; httpx
does not resolve the name a second time. If the record is stale when a
connection opens, the connection resolves and checks for itself, in a
worker thread, and stores what it checked. So no direct connection goes to
an address that was not checked, whether or not the guard ran before it.
TLS is unchanged: the certificate is verified against `api.srgssr.ch`, not
against the address.

Until 21.12.2026 httpx resolved the name itself, once per new connection,
and the window between check and connect stood open: until 20.12.2026
while this page, `SECURITY.md` and the code comments called it closed, then
as an accepted risk. A transport that would have connected to the checked
address (`PinnedDNSTransport` in earlier code comments) was prototyped and
never shipped; commit `da43df6` records that it was incompatible with
respx. The pin sits one layer lower, in httpcore's network backend, below
the transport respx replaces.

Measured 21.12.2026 without a proxy, through `_api_get`, one attempt per
request, with the same probe against the code before and after the pin: a
resolver that answers with the public address of `api.srgssr.ch`
(`18.184.194.200`) and then with `127.0.0.1`, where a listener counts
connections:

| Sequence | Before the pin | With the pin | Model sees, with the pin |
|---|---|---|---|
| guard checks (public), then rebinding; cache as shipped (300 s) | guard 1×, httpx 1× → `127.0.0.1`; 1 connection there, opening with a TLS ClientHello | guard 1×; the connection goes to `18.184.194.200`; 0 to `127.0.0.1` | the API's answer (here 401, dummy credentials) |
| the guard's lookup gets the public address, the next one `127.0.0.1` (TTL 0) | as above | guard 1×, connection 1× → `127.0.0.1`, blocked; 0 connections | «Konfigurationsfehler: Der SSRF-Schutz hat die Anfrage gestoppt …» |
| rebinding already in effect when the guard looks | guard 1× → blocked | the same | the same |

The pinned connection to `18.184.194.200` passed TLS with
`server_hostname` `api.srgssr.ch`. The measuring container sits behind a
sandbox that re-issues TLS certificates, so the chain was the sandbox's,
not SRG SSR's; what the measurement shows is the name the certificate was
checked against.
`test_the_connection_uses_the_address_the_check_passed` in
`tests/test_unit.py` holds the three rows, on loopback; if it goes red,
change this table with it.

### The check cache is the pin

On 21.12.2026, before the pin, removing the cache was prepared and dropped
after measuring what it cost; that weighing is in the changelog. With the
pin, the cache is what connections use, and the question is a different
one: how long a checked address is used. Within five minutes, a rebinding
does not move the connection; after that, the next connection checks
again. The price is the other direction: if `api.srgssr.ch` moves, the
server follows up to five minutes late.

The pin also spares the lookups httpx made. Measured 21.12.2026 in a cloud
container whose resolver (`options timeout:2 attempts:3`, no local cache)
throttles lookups that come in quick succession — back to back, roughly
every 51st lookup timed out and was answered on the retry two seconds
later; 50 ms apart, none of 540. A listing without a letter filter makes
27 requests, each on a new connection here (fresh client per call, all
addresses on a local listener, the blocklist empty in the probe so that
nothing left the machine):

| `srgssr_video_get_shows` without a letter filter, 10 calls | Lookups (guard + later) | Time per call | Calls with a 2 s timeout |
|---|---|---|---|
| before the pin, 1 s apart | 1 + 27 (httpx) | 44–102 ms | 0 of 10 |
| with the pin, 1 s apart | 1 + 0 | 36–50 ms | 0 of 10 |
| before the pin, back to back | 1 + 27 (httpx) | 43–2047 ms | 5 of 10 |
| with the pin, back to back | 1 + 0 | 33–47 ms | 0 of 10 |

`test_a_listing_without_a_letter_filter_checks_the_address_once` holds the
one check.

What remains:

- **Behind a proxy, nothing is pinned.** The proxy resolves; see below.
  Measured 21.12.2026 with the agent proxy of this environment: no local
  lookup of `api.srgssr.ch`, `_PinnedBackend` never asked, the request
  answered through the proxy — the same as before the pin.
- **The pin rests on httpx internals.** httpx 0.29.0 takes no network
  backend on its transport, and handing the client a transport of its own
  would switch off `HTTPS_PROXY` and `NO_PROXY` from the environment. So
  `_pin_direct_connections` replaces the backend of the pool httpx built
  (`client._transport._pool._network_backend`, read for httpx 0.29.0 and
  httpcore 1.0.9). If a release moves it, the server does not fall back to
  unpinned connections: creating the client raises, and every request
  fails with «SEC-005: cannot pin connections to checked addresses …».
  `test_pinning_refuses_a_client_it_cannot_pin` and the table test go red
  first. `httpcore` is declared directly, from 1.0.9 and below 2. An older
  httpcore does not trip this check: measured 21.12.2026, 1.0.0 and 1.0.5
  took the pin and then named and retried connection errors differently
  (`test_the_httpcore_floor_is_one_the_suite_passed_on` holds the floor).
  The suite also passed on httpx 0.27.0 and 0.28.1, not only on 0.29.0.
- **One address at a time.** Several checked addresses are tried in the
  resolver's order, each with an equal share of the time left; what a
  quick refusal leaves passes on, and the last gets the rest. A first
  address that swallows packets costs its share, no more. Measured
  21.12.2026 with a local listener whose queue was full (Linux then drops
  every further connection attempt silently) and the server's own values
  (a 25 s connect timeout on the first attempt, the budget): the second
  address was reached after 12.54 s. Before the split the whole budget ran
  out (25.03 s) and the second address was never tried. anyio, when it
  resolved the name itself, started the next attempt 250 ms after the
  first, beside it (Happy Eyeballs), and got there in 0.27 s (measured
  with a 4 s timeout; the 250 ms do not depend on it); racing attempts
  that way is not done here. If every address is silent, it stays a
  timeout; a refusal among them makes it a failed connection (a silent
  first and a refusing second address: 2.02 s at a 4 s timeout, where it
  used to be a timeout after 4.02 s). Today `api.srgssr.ch` resolves to
  one IPv4 address (21.12.2026), so none of this costs anything yet.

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
  the in-process check and the pin apply as without a proxy.

## Maintenance

- **DNS-name-based egress** is preferred over CIDR allowlists; SRG SSR's IP ranges may change without notice.
- **Keep the network layer in sync with `ALLOWED_HOSTS`.** The code-layer allowlist is the source of truth; a host added there without the matching firewall rule fails at connect time instead of being cleanly rejected.
- Re-run verification after **any** infrastructure change (Terraform apply, Helm upgrade, security-group edit).
- Audit logs from the egress firewall should be ingested into the same SIEM as the application logs (`structlog` JSON on stderr — see [README → Logging](../README.md#logging)).

## References

- Code-layer allowlist: [`src/srgssr_mcp/_http.py`](../src/srgssr_mcp/_http.py) (`ALLOWED_HOSTS`, `_validate_url_safe`, `DNS_PIN_TTL_SECONDS`, `_PinnedBackend`)
- Findings: [`audits/2026-04-30-srgssr-mcp/findings/SEC-004-ssrf-prevention.md`](../audits/2026-04-30-srgssr-mcp/findings/SEC-004-ssrf-prevention.md), [`audits/2026-04-30-srgssr-mcp/findings/SEC-021-egress-allowlist.md`](../audits/2026-04-30-srgssr-mcp/findings/SEC-021-egress-allowlist.md)
- SEC-005 audit finding: [`audits/2026-05-05T041445-Z-srgssr-mcp/findings/SEC-005-dns-rebinding-toctou.md`](../audits/2026-05-05T041445-Z-srgssr-mcp/findings/SEC-005-dns-rebinding-toctou.md)
- [Stripe Smokescreen](https://github.com/stripe/smokescreen) — egress proxy with built-in DNS pinning
