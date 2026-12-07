# Network: internet open, host and LAN closed (S-6..S-10)

Part of the environment requirements; general part (goal, threat model, risks) -- [README.md](README.md).

| Status | ID | Requirement |
|--------|----|------------|
| [x] | S-6 | iptables in the `netguard` netns, only the `filter` table (the `nat` table is not touched; under Podman the DNS is aardvark on the network gateway, reachable via the `filter` rules below, there is no `127.0.0.11` DNAT). OUTPUT chain in order: `ACCEPT` for `lo`; `ACCEPT` `ESTABLISHED,RELATED`; `ACCEPT` udp/tcp to `DNS_SERVER:53` (S-9); under Podman also `ACCEPT` udp/tcp to the gateway port 53 if it is the `resolv.conf` nameserver (aardvark, S-9); `DROP` to the container network gateway and `HOST_IPS`; `DROP` to `10/8`, `172.16/12`, `192.168/16`, `169.254/16`, `100.64/10`, `224/4`, `240/4`; the rest `ACCEPT`. Behaviour of the probed ranges verified by the N-8 run; the rest: S-6b, S-6c. |
| [ ] | S-6b | **iptables backend and probes of the remaining ranges**. The iptables backend (nft/legacy) is the same as Podman's (netavark) on the host. **Left:** verify the backend next to netavark; probes of 100.64/10, 169.254/16, 224/4, 240/4. Priority: 2. |
| [ ] | S-6c | **`HOST_IPS` is a snapshot at `up`** (review 2026-12-06, S11, low). **Left:** host addresses added after `up` (VPN, public IPv4) are reachable until the next `up` (`check` would catch it); decide on a measure or defer it as a known issue. |
| [x] | S-7 | IPv6: `enable_ipv6: false` in the network and `net.ipv6.conf.all.disable_ipv6=1` in the netns (`::1` is also disabled -- not needed); additionally `ip6tables`: `ACCEPT -o lo`, OUTPUT policy `DROP`.  |
| [x] | S-8 | `dev` in `network_mode: service:netguard`, without `NET_ADMIN`: root in `dev` does not change the rules. We do not touch the host's firewalld.  |
| [x] | S-9 | DNS: `dns: [${DNS_SERVER}]` on `netguard` (default `192.168.0.1`) -- the only exception to the RFC1918 ban (port 53 only). `dev` inherits `resolv.conf` from the `netguard` netns. Under Podman `resolv.conf` points to aardvark on the network gateway (it forwards to `dns:`), so netguard allows the gateway on port 53 only (verified live in the Podman spike 2026-12-03; to verify with the rebuilt netguard image and `check`). Verified 2026-12-05 by the N-8 live run (`tests/manual/podman-live.sh`, 36 passed, 0 failed). |
| [x] | S-10 | "Host `ip:port`" exceptions -- a list in the netguard config (`ALLOW_HOST`), empty by default. We do not use the host's proxy. Known residual issue, deferred: hairpin NAT to the router's public IP. Live test: S-10b. |
| [ ] | S-10b | **`ALLOW_HOST` live test**. **Left:** one live test: `ALLOW_HOST` opens only the given ip:port. **After:** S-6b. Priority: 2. |
