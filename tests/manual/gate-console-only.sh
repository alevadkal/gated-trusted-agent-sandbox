#!/bin/bash
# Manual test: console-only gate mode, no window (G-17).
# Description: tests/manual/README.md. Run by the user on the host: tests/manual/gate-console-only.sh
set -u
cd "$(dirname "$0")/../.." || exit 1
DEV=agnt-snbx-dev
UNIT=agnt-snbx-sudo-gate.service
GATE=(./sandbox.sh gate)
OUT=$(mktemp -d)
pass=0 fail=0
ok()   { echo "  PASS $*"; pass=$((pass + 1)); }
bad()  { echo "  FAIL $*"; fail=$((fail + 1)); }
step() { echo; echo "=== $*"; }
ask_yes() { local a; read -r -p "  $1 [y/N] " a; [[ "$a" == y || "$a" == Y ]]; }
unit_ui() { systemctl --user show -p Environment "$UNIT" | grep -o 'GATE_UI=[a-z]*'; }

# Always go back to the mode from .env (default both), even on Ctrl-C.
restore() {
    step "Restore: ./sandbox.sh up (gate mode from .env)"
    ./sandbox.sh up >/dev/null 2>&1 && echo "  gate daemon: $(unit_ui)" || echo "  ./sandbox.sh up failed: run it by hand"
    rm -rf "$OUT"
}
trap restore EXIT

request() {   # NAME REASON CMD
    podman exec -u dev -w /work "$DEV" bash -c "SUDO_GATE_REASON='$2' sudo $3" \
        >"$OUT/$1" 2>&1 </dev/null &
    echo $! >"$OUT/$1.pid"
}
wait_nonce() {
    local i n
    for i in {1..100}; do
        n=$("${GATE[@]}" list 2>/dev/null | awk 'NR==1 {print $1}')
        [[ -n "$n" ]] && { echo "$n"; return 0; }
        sleep 0.2
    done
    return 1
}
wait_gone() {  # NONCE: until it is no longer pending (up to 120 s)
    local i
    for i in {1..600}; do
        "${GATE[@]}" list 2>/dev/null | grep -q "^$1" || return 0
        sleep 0.2
    done
    return 1
}
finish() { wait "$(cat "$OUT/$1.pid")" 2>/dev/null; }

step "0. Gate daemon in console mode (GATE_UI=console, .env is not changed)"
GATE_UI=console ./sandbox.sh up >/dev/null || { echo "GATE_UI=console ./sandbox.sh up failed"; exit 1; }
[[ "$(unit_ui)" == GATE_UI=console ]] && ok "daemon runs with GATE_UI=console" || bad "daemon: $(unit_ui)"

step "A. Answer in 'gate watch' in another terminal (the way you will use it)"
echo "  Open a second terminal and run:"
echo "      cd $PWD && ./sandbox.sh gate watch"
read -r -p "  Press Enter when 'gate: waiting for requests' is shown there... " _
request A "console-only test A" "id -u"
if n=$(wait_nonce); then
    echo "  Request ${n:0:8}... is waiting. In the second terminal answer: y"
    wait_gone "$n" || bad "no decision within 120 s"
    finish A
    grep -qx 0 "$OUT/A" && ok "container got root (id -u = 0)" || { bad "container output:"; cat "$OUT/A"; }
    ask_yes "Was there NO approval window this time?" && ok "no window in console mode" || bad "a window appeared"
    ask_yes "Did a desktop notification 'sudo-gate: request waits' appear?" \
        && ok "notification shown" || bad "no notification"
else
    bad "no pending request appeared"
fi

step "B. Deny from the console (watch: answer Enter = default no)"
request B "console-only test B" "id -g"
if n=$(wait_nonce); then
    echo "  Request ${n:0:8}... is waiting. In the second terminal just press Enter (default: deny)."
    wait_gone "$n" || bad "no decision within 120 s"
    finish B
    grep -q "declined root" "$OUT/B" && ok "container got the human deny hint" \
        || { bad "container output:"; cat "$OUT/B"; }
else
    bad "no pending request appeared"
fi
echo "  You can stop 'gate watch' in the second terminal now (Ctrl-C)."

step "Result: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
