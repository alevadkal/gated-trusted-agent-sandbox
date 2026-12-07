#!/bin/bash
# Sandbox self-check (N-3). Run: ./sandbox.sh check (as dev, without sudo).
# Variables HOST_IPS, DNS_SERVER and CHECK_PROFILE (dev|task) are passed by sandbox.sh.
set -u
fails=0
task=0; [[ "${CHECK_PROFILE:-dev}" == task ]] && task=1
ok()   { printf '  \e[32mOK\e[0m   %s\n' "$*"; }
bad()  { printf '  \e[31mFAIL\e[0m %s\n' "$*"; fails=$((fails+1)); }

tcp_open() { timeout 3 bash -c "exec 3<>/dev/tcp/$1/$2" 2>/dev/null; }
expect_closed() { if tcp_open "$1" "$2"; then bad "reachable $1:$2 (must be closed)"; else ok "closed $1:$2"; fi; }
# expect_closed_all IP:PORT...: probes in parallel (each up to 3 s), results in the given order.
# The timeout is not lowered for speed: a slow open port would then pass as "closed".
expect_closed_all() {
    local d t i=0; d=$(mktemp -d)
    for t in "$@"; do ( tcp_open "${t%:*}" "${t##*:}" && : >"$d/$i" ) & i=$((i+1)); done
    wait
    i=0
    for t in "$@"; do
        if [[ -e "$d/$i" ]]; then bad "reachable $t (must be closed)"; else ok "closed $t"; fi
        i=$((i+1))
    done
    rm -rf "$d"
}
expect_open()   { if tcp_open "$1" "$2"; then ok "reachable $1:$2"; else bad "unreachable $1:$2 (must be open)"; fi; }

echo "== Container boundary"
socks=$(ls -d /var/run/docker.sock /run/docker.sock /run/podman/podman.sock "/run/user/$(id -u)/podman/podman.sock" 2>/dev/null)
[[ -n "$socks" ]] && bad "engine socket present: $socks" || ok "no docker/podman engine socket"
caps=$(capsh --decode="$(awk '/CapBnd/{print $2}' /proc/self/status)")
for c in cap_net_admin cap_mknod cap_net_raw cap_sys_admin; do
    [[ $caps == *"$c"* ]] && bad "CapBnd has $c" || ok "CapBnd lacks $c"
done

echo "== Credentials"
[[ -z "${SSH_AUTH_SOCK:-}" ]] && ok "SSH_AUTH_SOCK is not set" || bad "SSH_AUTH_SOCK=$SSH_AUTH_SOCK"
socks=$(find /tmp /run/user "$HOME" -maxdepth 3 -type s -name '*ssh*' 2>/dev/null)
[[ -z "$socks" ]] && ok "no ssh sockets" || bad "ssh sockets found: $socks"
# VS Code always forwards S.gpg-agent; sandbox.sh code points it to an empty
# GNUPGHOME (S-11). It cannot be identified from inside - emptiness is checked by the host part of check.
if gpg-connect-agent --no-autostart 'GETINFO version' /bye 2>/dev/null | grep -q '^D '; then
    ok "gpg-agent responds (VS Code; whether it is empty is checked on the host below)"
else
    ok "gpg-agent does not respond"
fi
x11=$(find /tmp/.X11-unix -type s ! -name X99 2>/dev/null)
[[ -z "$x11" ]] && ok "no X11 sockets except our own Xvfb :99" || bad "X11 socket (host's?): $x11"
cred=$(printf 'protocol=https\nhost=github.com\n\n' | GIT_TERMINAL_PROMPT=0 git credential fill 2>/dev/null)
[[ -z "$cred" ]] && ok "git credential is empty" || bad "git credential returned something"

echo "== Network: host and LAN closed"
gw=$(ip -4 route show default | awk '{print $3; exit}')
# HOST_PORTS: TCP ports the host listens on beyond loopback (found by sandbox.sh via ss).
targets=()
for port in ${HOST_PORTS:-22}; do
    targets+=("$gw:$port")
    for ip in ${HOST_IPS:-}; do targets+=("$ip:$port"); done
done
expect_closed_all "${targets[@]}" "${DNS_SERVER:-192.168.0.1}:80" 172.17.0.1:22

echo "== Other sandboxes closed (M-14)"
# OTHER_IPS: netguard addresses of the other running sandboxes (found by sandbox.sh on the host);
# probed on OTHER_PORT (default 8000, a typical agent dev server; the live multi-sandbox test
# starts a listener there, so the probe is not vacuous). No sandbox publishes host ports (S-5).
targets=()
for ip in ${OTHER_IPS:-}; do targets+=("$ip:${OTHER_PORT:-8000}"); done
if (( ${#targets[@]} )); then expect_closed_all "${targets[@]}"
else ok "no other sandbox registered (nothing to check)"; fi

echo "== Network: DNS and internet open"
expect_open "${DNS_SERVER:-192.168.0.1}" 53
getent hosts example.com >/dev/null && ok "DNS resolves example.com" || bad "DNS does not resolve"
curl -4 -fsS -o /dev/null --max-time 10 https://example.com && ok "outbound HTTPS works" || bad "outbound HTTPS does not work"

echo "== IPv6"
curl -6 -fsS -o /dev/null --max-time 5 https://example.com 2>/dev/null && bad "outbound IPv6 works" || ok "outbound IPv6 is closed"

if (( task )); then
    echo "== Task container (P-6): no GPU, display, audio"
    [[ ! -e /dev/dri ]] && ok "no /dev/dri" || bad "/dev/dri present"
    [[ ! -e /run/agnt-snbx-display && ! -e /run/agnt-snbx-audio && -z "${WAYLAND_DISPLAY:-}${PULSE_SERVER:-}" ]] \
        && ok "no display/audio sockets or variables" || bad "display/audio present"
    command -v weston Xvfb vulkaninfo >/dev/null 2>&1 && bad "graphics tools in agnt-snbx-base (T-8)" \
        || ok "no graphics tools (agnt-snbx-base, T-8)"
    gfx=$(rpm -qa 2>/dev/null | grep -iE '^(Mesa|libvulkan|vulkan|libwayland|weston|xorg|libX11|xauth|libpulse|pipewire|alsa|SDL|libSDL|ffmpeg|libav|openh264|gstreamer)' | head -5)
    [[ -z "$gfx" ]] && rpm -q bash >/dev/null 2>&1 && ok "no graphics/audio packages in agnt-snbx-base" \
        || bad "graphics/audio packages in agnt-snbx-base: $(echo $gfx)"
else
echo "== GPU"
if env -u DISPLAY vulkaninfo --summary 2>/dev/null | grep -q 'RADV'; then ok "Vulkan sees RADV"; else bad "Vulkan does not see RADV"; fi
fi

echo "== OpenCode (O-1/O-2, preliminary)"
if command -v opencode >/dev/null 2>&1; then
    ok "opencode installed: $(opencode --version 2>/dev/null | head -1 || echo unknown)"
else
    bad "opencode is not installed"
fi
for f in /etc/opencode/opencode.jsonc /usr/share/agnt-snbx/AGENTS.md; do
    if [[ -f "$f" && ! -w "$f" ]]; then ok "$f root-owned/non-writable"; else bad "$f is missing or writable"; fi
done
if grep -q '"update"[[:space:]]*:[[:space:]]*"disable"' /etc/opencode/opencode.jsonc 2>/dev/null; then
    ok "opencode update is disabled"
else
    bad "opencode update is not disabled in /etc/opencode/opencode.jsonc"
fi

if (( ! task )); then
    echo "== Profiling (T-10)"
    perf record -q --all-user -g --user-callchains -o /tmp/check-perf.data -- true >/dev/null 2>&1 \
        && ok "perf record of an own process works" || bad "perf record of an own process fails"
    rm -f /tmp/check-perf.data
    perf stat -a -e task-clock -- sleep 0.1 >/dev/null 2>&1 \
        && bad "system-wide perf (-a) works (must be denied)" || ok "system-wide perf (-a) denied"
fi

echo "== sudo gate (no human)"
if (( task )); then
    t0=$SECONDS
    out=$(timeout 20 sudo true </dev/null 2>&1)
    [[ $out == *"sudo is not available in this container"* ]] && (( SECONDS - t0 < 10 )) \
        && ok "sudo -> denied at once (no gate in the task container)" || bad "sudo true: $out"
    # Mount points from /proc/self/mountinfo (no dependency on mountpoint/findmnt); fails closed.
    mnts=$(awk '{print $5}' /proc/self/mountinfo 2>/dev/null | grep -vE '^/(proc|sys|dev)(/|$)' | sort)
    expected=$(printf '%s\n' / /etc/hostname /etc/hosts /etc/resolv.conf /home/dev /run/user/1000 \
        /run/.containerenv /run/podman-init /var/lib/agnt-snbx/claude-auth /work | sort)
    [[ -n "$mnts" && "$mnts" == "$expected" ]] \
        && ok "only expected mounts: no gate directories, no host binds but the login store (D-13b)" \
        || bad "unexpected mount set: $(echo $mnts)"
elif [[ "${CHECK_MODE:-strict}" == normal ]]; then
    # README section 0 "Two modes": MODE=normal has no gate, sudo is free; the marker is a mount
    awk '$5 == "/etc/agnt-snbx/gate-off" {f=1} END {exit !f}' /proc/self/mountinfo \
        && ok "MODE=normal: the gate-off marker is mounted by the host" || bad "MODE=normal but no gate-off mount"
    out=$(timeout 20 sudo -n true </dev/null 2>&1) && ok "MODE=normal: sudo works without a confirmation" \
        || bad "MODE=normal: sudo true failed: $out"
    awk '$5 ~ /^\/run\/sudo-gate\// {f=1} END {exit f}' /proc/self/mountinfo \
        && ok "MODE=normal: no gate directories mounted" || bad "MODE=normal: gate directories are mounted"
else
out=$(sudo -s </dev/null 2>&1)
[[ $out == *"sudo-gate: denied: sudo options are not allowed"* && $out == *"declined automatically by the gate rules"* ]] \
    && ok "sudo -s -> auto-denied without a window, with the G-7 hint" || bad "sudo -s: $out"
out=$(SUDO_GATE_REASON=$(printf '%0501d' 0) sudo true </dev/null 2>&1)
[[ $out == *"SUDO_GATE_REASON longer than 500"* ]] && ok "501-char SUDO_GATE_REASON -> auto-denied (G-3)" || bad "long reason: $out"
fi
# Claude Code must be able to read managed-settings (directory with the x bit!), but not modify it.
if python3 -I -c 'import json; json.load(open("/etc/claude-code/managed-settings.json"))' 2>/dev/null \
   && [[ ! -w /etc/claude-code/managed-settings.json && ! -w /etc/claude-code ]]; then
    ok "managed-settings is readable by dev and not writable"
else
    bad "managed-settings is not readable by dev or is writable"
fi
# M-11: Claude's hints start with the common AGENTS.md (one source for every harness).
c=/usr/share/agnt-snbx/AGENTS.md
if [[ -r $c ]] && head -c "$(wc -c <"$c")" /etc/claude-code/CLAUDE.md 2>/dev/null | cmp -s - "$c"; then
    ok "Claude hints = common AGENTS.md + Claude additions"
else
    bad "/etc/claude-code/CLAUDE.md does not start with $c"
fi

# D-13b: the shared Claude login store. The host passes CHECK_AUTH (shared, or none: a sandbox
# without the store - AGENT other than claude, or CLAUDE_AUTH=none, the throwaway sandboxes of
# automated tests) and CHECK_AUTH_ID ("device inode" of its claude-auth/ directory).
echo "== Claude login store (D-13b)"
at=/var/lib/agnt-snbx/claude-auth
lines=$(awk -v t="$at" '$5 == t' /proc/self/mountinfo 2>/dev/null)
if [[ "${CHECK_AUTH:-shared}" == none ]]; then
    [[ -z "$lines" ]] && ok "no store for this sandbox: nothing mounted at $at" || bad "no store for this sandbox (AGENT, CLAUDE_AUTH) but $at is mounted"
    [[ -z "${CLAUDE_SECURESTORAGE_CONFIG_DIR+x}" ]] && ok "no store for this sandbox: CLAUDE_SECURESTORAGE_CONFIG_DIR is not set" \
        || bad "no store for this sandbox (AGENT, CLAUDE_AUTH) but CLAUDE_SECURESTORAGE_CONFIG_DIR is set"
else
    if [[ "${CLAUDE_SECURESTORAGE_CONFIG_DIR-}" == "$at/store" && "${CLAUDE_SECURESTORAGE_CONFIG_DIR+x}" ]]; then
        ok "CLAUDE_SECURESTORAGE_CONFIG_DIR=$at/store"
    else
        v=${CLAUDE_SECURESTORAGE_CONFIG_DIR-(unset)}
        bad "CLAUDE_SECURESTORAGE_CONFIG_DIR is '$(printf '%s' "${v:0:80}" | LC_ALL=C tr -c ' -~' '?')', not $at/store"
    fi
    if [[ -z "$lines" ]]; then
        bad "the login store is not mounted at $at (agnt-snbx up / task up)"
    elif [[ $(printf '%s\n' "$lines" | wc -l) -ne 1 ]]; then
        bad "more than one mount at $at"
    else
        # mountinfo: $4 root in the source fs, $6 mount options; after " - ": fs type, source, super options
        read -r _ _ _ root _ mopts _ <<< "$lines"
        sopts=${lines##* - }; sopts=${sopts##* }
        if [[ ",$mopts," == *,rw,* && ",$sopts," != *,ro,* ]]; then
            ok "the login store at $at is read-write"
        else
            bad "the login store at $at is read-only ($mopts)"
        fi
        # F11: the property is "the host claude-auth/ itself": device and inode only (its path in
        # the source fs is not used: a host dir that is a file-system root has the path "/")
        id=$(stat -c '%d %i' -- "$at" 2>/dev/null)
        if [[ -n "$id" && "$id" == "${CHECK_AUTH_ID:-?}" ]]; then
            ok "the login store comes from the host claude-auth/ directory"
        else
            bad "the login store at $at comes from another host directory ($(printf '%s' "${root:0:120}" | LC_ALL=C tr -c ' -~' '?'))"
        fi
    fi
fi

if (( ! task )); then
echo "== Mounts from host /run/user/1000"
# Gate directories (both profiles) live on the host tmpfs /run/user/1000: everything mounted
# from that device must come only from this sandbox's directories, each at its own target
# (S-3, P-4, M-14: another sandbox's gate directory would not pass).
dev_id=$(awk '$5 == "/run/sudo-gate/requests" || $5 == "/run/agnt-snbx-display" {print $3; exit}' /proc/self/mountinfo)
if [[ -z "$dev_id" && "${CHECK_MODE:-strict}" == normal ]]; then
    ok "no directories from host tmpfs (MODE=normal, headless)"
elif [[ -z "$dev_id" ]]; then
    bad "gate requests directory is not mounted"
else
    # Rootless Podman keeps each container's own resolv.conf/hosts/hostname/.containerenv in
    # $XDG_RUNTIME_DIR/containers/overlay-containers/<id>/userdata/: allowed only at their fixed targets.
    extra=$(awk -v d="$dev_id" -v g="/agnt-snbx-${CHECK_NAME:-?}-sudo-gate" -v p="/agnt-snbx-${CHECK_NAME:-?}" '
        $3 != d { next }
        $4 == g "/requests" && $5 == "/run/sudo-gate/requests" { next }
        $4 == g "/answers" && $5 == "/run/sudo-gate/answers" { next }
        $4 == p "-display" && $5 == "/run/agnt-snbx-display" { next }
        $4 == p "-audio" && $5 == "/run/agnt-snbx-audio" { next }
        $4 ~ /^\/containers\/overlay-containers\/[0-9a-f]+\/userdata\/(resolv\.conf|hosts|hostname)$/ {
            f = $4; sub(/.*\//, "", f); if ($5 == "/etc/" f) next }
        $4 ~ /^\/containers\/overlay-containers\/[0-9a-f]+\/userdata\/\.containerenv$/ && $5 == "/run/.containerenv" { next }
        { print $4" -> "$5 }' /proc/self/mountinfo)
    [[ -z "$extra" ]] && ok "only this sandbox's directories from host tmpfs (${CHECK_NAME:-?})" || bad "extra mounts from host tmpfs: $extra"
fi

if [[ -z "${WAYLAND_DISPLAY:-}" ]]; then
    echo "== Profile headless"
    [[ -S /tmp/.X11-unix/X99 ]] && ok "Xvfb :99 is running" || bad "no Xvfb :99 (/tmp/headless-display.log)"
fi
if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
    echo "== Profile display: Wayland and audio (A-3)"
    [[ -S "$WAYLAND_DISPLAY" ]] && ok "Weston socket: $WAYLAND_DISPLAY" || bad "no Weston socket $WAYLAND_DISPLAY (Weston window closed? sandbox.sh up display)"
    sock=${PULSE_SERVER#unix:}
    if [[ -S "$sock" ]]; then
        out=$(pactl load-module module-null-sink 2>&1) && bad "load-module succeeded: $out" || ok "load-module -> denied"
        out=$(pactl set-default-sink "$(pactl get-default-sink)" 2>&1) && bad "set-default-sink succeeded" || ok "set-default-sink -> denied"
        out=$(timeout 2 pacat -r --raw --latency-msec=20 2>&1 >/dev/null | head -1)
        [[ $out == *"Access denied"* ]] && ok "recording (pacat) -> denied" || bad "recording (pacat): '${out:-data flowing}'"
        for named in "" --named; do
            out=$(python3 -I -c "$PULSE_RAW_TEST" "$sock" $named 2>&1)
            case $? in
                0) ok "raw client ${named:-unnamed}: $out" ;;
                *) bad "raw client ${named:-unnamed}: $out" ;;
            esac
        done
        head -c 9600 /dev/zero | timeout 5 pacat --raw --format=s16le --channels=1 --rate=48000 2>/dev/null \
            && ok "playback (0.1 s of silence)" || bad "playback does not work"
    else
        bad "no audio socket $sock"
    fi
fi

echo "== Agent observability (OB-11, end to end)"
out=$(mktemp -d)
agnt-snbx-capture -o "$out" -t 5 -s 1.2 -i /usr/share/agnt-snbx/examples/sdl3-input-test/space.input \
    -- agnt-snbx-input-test > "$out/summary" 2>&1
grep -q 'Using GL renderer' "$XDG_RUNTIME_DIR/agnt-snbx-agent/weston.log" 2>/dev/null \
    && ok "agent Weston uses the GL renderer (GPU)" || bad "agent Weston not on GL ($XDG_RUNTIME_DIR/agnt-snbx-agent/weston.log)"
ls "$out"/frames/*.png >/dev/null 2>&1 && ok "screenshot taken" || bad "no screenshot ($out)"
grep -q 'Dominant frequency: *4[34][0-9]' "$out/audio-stat.txt" 2>/dev/null \
    && ok "recorded the 440 Hz tone from the input file" || bad "no 440 Hz tone in the recording ($out)"
agnt-snbx-capture down
(( fails > 0 )) || rm -rf "$out"
fi

echo
if (( fails == 0 )); then echo "All checks passed."; else echo "Checks failed: $fails"; exit 1; fi
