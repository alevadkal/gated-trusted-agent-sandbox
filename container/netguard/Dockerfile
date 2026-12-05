# netguard: owns the network namespace that agnt-snbx-dev joins
# (network_mode: service:netguard). Installs the filtering rules (S-6..S-10).
# Same base image as dev; iptables in legacy mode - like Docker on the host.
FROM docker.io/opensuse/tumbleweed@sha256:e2e21eb6f551a3e5682538530facc198aa9fa753dc84a4f9845b3134777afd8d
RUN zypper --non-interactive ref \
 && zypper --non-interactive install -y --no-recommends iptables iproute2 gawk \
 && zypper clean --all
COPY rules.sh /usr/local/sbin/netguard-rules
RUN chmod 755 /usr/local/sbin/netguard-rules
ENTRYPOINT ["/usr/local/sbin/netguard-rules"]
