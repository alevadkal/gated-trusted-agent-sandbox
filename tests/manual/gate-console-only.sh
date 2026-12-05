#!/bin/bash
# Manual test (no questions, run by the user): console-only gate mode, no window (G-17).
# Description: tests/manual/README.md. Run on the host: tests/manual/gate-console-only.sh
# It approves/denies its own test requests through `gate watch`, so it is run by the user,
# never by an agent (an agent does not decide on gate requests, G-18).
set -u
cd "$(dirname "$0")/../.." || exit 1
DEV=agnt-snbx-dev
UNIT=agnt-snbx-sudo-gate.service
OUT=$(mktemp -d)
pass=0 fail=0
ok()   { echo "  PASS $*"; pass=$((pass + 1)); }
bad()  { echo "  FAIL $*"; fail=$((fail + 1)); }
step() { echo; echo "=== $*"; }
unit_ui() { systemctl --user show -p Environment "$UNIT" | grep -o 'GATE_UI=[a-z]*'; }
SINCE=$(date '+%Y-%m-%d %H:%M:%S')

# Always go back to the mode from .env (default both), even on Ctrl-C.
restore() {
    [[ -n "${MON:-}" ]] && kill "$MON" 2>/dev/null
    step "Restore: ./sandbox.sh up (gate mode from .env)"
    ./sandbox.sh up >/dev/null 2>&1 && echo "  gate daemon: $(unit_ui)" || echo "  ./sandbox.sh up failed: run it by hand"
    rm -rf "$OUT"
}
trap restore EXIT

# case_run NAME ANSWER CMD: `gate watch` gets ANSWER on stdin; the container runs `sudo CMD`;
# while the request waits, no window process may exist; then watch is stopped.
case_run() {
    local name=$1 answer=$2 cmd=$3 i win=0
    printf '%s\n' "$answer" | ./sandbox.sh gate watch >"$OUT/$name.watch" 2>&1 &
    local watch=$!
    sleep 1
    podman exec -u dev -w /work "$DEV" bash -c "SUDO_GATE_REASON='console-only test $name' sudo $cmd" \
        >"$OUT/$name" 2>&1 </dev/null &
    local req=$!
    for i in {1..100}; do                       # while the request is being decided
        pgrep -f "agnt-snbx-sudo-gate dialog" >/dev/null && win=1
        kill -0 "$req" 2>/dev/null || break
        sleep 0.2
    done
    wait "$req"
    kill "$watch" 2>/dev/null
    wait "$watch" 2>/dev/null
    [[ $win -eq 0 ]] && ok "$name: no window process" || bad "$name: a window process was started"
}

step "0. Gate daemon in console mode (GATE_UI=console, .env is not changed)"
GATE_UI=console ./sandbox.sh up >/dev/null || { echo "GATE_UI=console ./sandbox.sh up failed"; exit 1; }
[[ "$(unit_ui)" == GATE_UI=console ]] && ok "daemon runs with GATE_UI=console" || bad "daemon: $(unit_ui)"
dbus-monitor --session "type='method_call',interface='org.freedesktop.Notifications',member='Notify'" \
    >"$OUT/notify" 2>&1 &
MON=$!
sleep 0.5

step "A. gate watch answers y -> allow"
case_run A y "id -u"
grep -qx 0 "$OUT/A" && ok "A: container got root (id -u = 0)" || { bad "A: container output:"; cat "$OUT/A"; }
grep -q "allow sent" "$OUT/A.watch" && ok "A: watch sent allow" || { bad "A: watch output:"; cat "$OUT/A.watch"; }
grep -q "console-only test A" "$OUT/A.watch" && ok "A: watch showed the agent's reason" || bad "A: reason not shown"

step "B. gate watch answers Enter -> deny (default)"
case_run B "" "id -g"
grep -q "declined root" "$OUT/B" && ok "B: container got the human deny hint" || { bad "B: container output:"; cat "$OUT/B"; }
grep -q "deny sent" "$OUT/B.watch" && ok "B: watch sent deny" || { bad "B: watch output:"; cat "$OUT/B.watch"; }

step "Daemon side"
n=$(grep -c "sudo-gate: request waits" "$OUT/notify")
[[ $n -ge 2 ]] && ok "desktop notification sent for each request ($n)" || bad "notifications seen: $n (expected 2)"
n=$(journalctl --user -u "$UNIT" --since "$SINCE" | grep -c "decided by console")
[[ $n -ge 2 ]] && ok "daemon log: decided by console ($n)" || bad "daemon log: 'decided by console' x$n (expected 2)"

step "Result: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
