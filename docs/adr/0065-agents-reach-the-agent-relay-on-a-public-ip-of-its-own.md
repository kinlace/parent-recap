---
status: accepted
---

# Agents reach the Agent Relay on a public IP of its own

Agents' TLS connections for `*.relay.parentrecap.com` must reach the Agent Relay on port 443 undecrypted (ADR 0062), and on the gateway Caddy holds port 443 on every address. The plan was to split them by server name in front of Caddy, with a Caddy built with the layer4 plugin (#1276). Instead the relay gets its own reserved public IP, on a secondary private IP of the VM. A nat rule sends what arrives on port 443 of that address to the relay, and Caddy keeps everything else. The rules belong to the `agent-relay` unit, which adds them when it starts and removes them when it stops. Decided by Xi on 2026-12-22.

What decided it is switching back. `admin rollback`, and the automatic deploy with nobody watching, run an older release's `gateway-setup.sh`, which installs that release's Caddyfile. With anything else on port 443, that Caddy couldn't start and the whole gateway would be down. With an address of its own, Caddy's setup never changes and any release can come back.

## Considered Options

- **Caddy built with caddy-l4.** Rejected: it needs a newer Caddy than Ubuntu's, as our own build, so every Caddy security fix would be ours to build and ship, and the plugin's README says to expect breaking changes.
- **HAProxy on 443, passing relay names to the relay and the rest to Caddy.** Rejected for the rollback above, and because Caddy would need the PROXY protocol, so a newer Caddy from another package source, for the limits that count callers by address. It is the fallback if a second public IP is ever not to be had.
- **The relay listening on 443 of its address itself.** Not possible: Caddy already listens on 443 of every address.

## Consequences

- The gateway's traffic doesn't pass through anything new, and a relay that is down or set up wrong doesn't touch it.
- The relay takes connections straight from the internet, not only those that named a relay hostname, so connections per source address are limited and the unit may have more files open.
- A VM made again needs the secondary private IP again, and the reserved public IP moved to it; the DNS record stays.
