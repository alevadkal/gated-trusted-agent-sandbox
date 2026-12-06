#!/bin/bash
# netguard rules (docs/requirements/network.md, S-6..S-10).
# Environment:
#   DNS_SERVER   - the only allowed LAN address, port 53 only
#   HOST_IPS     - host IPv4 addresses, space separated (in addition to RFC1918)
#   ALLOW_HOST   - "ip:port" exceptions, space separated (empty by default)
set -euo pipefail

IPT=iptables-legacy
IP6T=ip6tables-legacy

GATEWAY=$(ip -4 route show default | awk '{print $3; exit}')
[[ -n "$GATEWAY" ]] || { echo "netguard: no default route" >&2; exit 1; }

BLOCK_V4=(10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16
          100.64.0.0/10 224.0.0.0/4 240.0.0.0/4
          0.0.0.0/8 192.0.0.0/24 198.18.0.0/15)     # review 2 F10: special-use ranges too

# Only the filter table; nat is left alone (it holds the DNAT for Docker's built-in DNS).
$IPT -F OUTPUT
$IPT -P OUTPUT ACCEPT
$IPT -A OUTPUT -o lo -j ACCEPT
$IPT -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
if [[ -n "${DNS_SERVER:-}" ]]; then
    $IPT -A OUTPUT -d "$DNS_SERVER" -p udp --dport 53 -j ACCEPT
    $IPT -A OUTPUT -d "$DNS_SERVER" -p tcp --dport 53 -j ACCEPT
fi
# Podman: the built-in DNS (aardvark) listens on the network gateway; allow port 53 only.
# Docker's built-in DNS is 127.0.0.11 (already allowed via lo), so this does not apply there.
RESOLVER=$(awk '/^nameserver/ {print $2; exit}' /etc/resolv.conf)
if [[ "$RESOLVER" == "$GATEWAY" ]]; then
    $IPT -A OUTPUT -d "$GATEWAY" -p udp --dport 53 -j ACCEPT
    $IPT -A OUTPUT -d "$GATEWAY" -p tcp --dport 53 -j ACCEPT
fi
for hp in ${ALLOW_HOST:-}; do
    $IPT -A OUTPUT -d "${hp%:*}" -p tcp --dport "${hp##*:}" -j ACCEPT
done
$IPT -A OUTPUT -d "$GATEWAY" -j DROP
for ip in ${HOST_IPS:-}; do
    $IPT -A OUTPUT -d "$ip" -j DROP
done
for net in "${BLOCK_V4[@]}"; do
    $IPT -A OUTPUT -d "$net" -j DROP
done

# IPv6: nothing outbound, loopback only (S-7).
$IP6T -F OUTPUT
$IP6T -A OUTPUT -o lo -j ACCEPT
$IP6T -P OUTPUT DROP

echo "netguard: rules installed (gateway=$GATEWAY dns=${DNS_SERVER:-none})"
$IPT -S OUTPUT
touch /run/netguard.ready

trap 'exit 0' TERM INT
sleep infinity & wait
