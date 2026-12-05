#!/bin/bash
# Manual test: gate decisions from the console and the window (G-15..G-17).
# Description: tests/manual/README.md. Run by the user on the host: tests/manual/gate-console.sh SANDBOX_DIR
set -u
SBX=$(cd "${1:?usage: gate-console.sh SANDBOX_DIR}" && pwd -P) || exit 1
cd "$(dirname "$0")/../.." || exit 1
NAME=$(sed -n 's/^NAME=//p' "$SBX/agnt-snbx.conf" 2>/dev/null | tail -1)   # sandbox name (M-5)
[[ -n "$NAME" ]] || { echo "NAME is not set in $SBX/agnt-snbx.conf"; exit 1; }
DEV=agnt-snbx-$NAME-dev
GATE=(./sandbox.sh gate -C "$SBX")
OUT=$(mktemp -d)
trap 'rm -rf "$OUT"' EXIT
pass=0 fail=0
ok()   { echo "  PASS $*"; pass=$((pass + 1)); }
bad()  { echo "  FAIL $*"; fail=$((fail + 1)); }
step() { echo; echo "=== $*"; }
ask_yes() { local a; read -r -p "  $1 [y/N] " a; [[ "$a" == y || "$a" == Y ]]; }

# request NAME REASON CMD: sudo CMD in the container in the background, output to $OUT/NAME.
# Different CMDs: a repeat of a denied argv+cwd within 10 s is auto-denied (G-10).
request() {
    podman exec -u dev -w /work "$DEV" bash -c "SUDO_GATE_REASON='$2' sudo $3" \
        >"$OUT/$1" 2>&1 </dev/null &
    echo $! >"$OUT/$1.pid"
}
# wait_nonce: nonce of the request being asked (up to 20 s)
wait_nonce() {
    local n
    for _ in {1..100}; do
        n=$("${GATE[@]}" list 2>/dev/null | awk 'NR==1 {print $1}')
        [[ -n "$n" ]] && { echo "$n"; return 0; }
        sleep 0.2
    done
    return 1
}
finish() { wait "$(cat "$OUT/$1.pid")" 2>/dev/null; }

step "0. Install host components and (re)start the sandbox (current profile)"
./install.sh || { echo "install.sh failed"; exit 1; }
./sandbox.sh up -C "$SBX" || { echo "sandbox.sh up failed"; exit 1; }
systemctl --user show -p Environment agnt-snbx-$NAME-sudo-gate.service | grep -q GATE_UI= \
    && ok "gate daemon runs with GATE_UI" || bad "gate daemon has no GATE_UI (old daemon?)"

step "A. Decision from the console (allow)"
echo "  A window will appear too. Do NOT click it; answer here."
request A "live test A" "id -u"
if n=$(wait_nonce); then
    "${GATE[@]}" show "$n"
    if ask_yes "Allow this request from the console?"; then "${GATE[@]}" allow "$n"
    else "${GATE[@]}" deny "$n"; fi
    finish A
    grep -qx 0 "$OUT/A" && ok "container got root (id -u = 0)" || { bad "container output:"; cat "$OUT/A"; }
    ask_yes "Did the window close by itself?" && ok "window closed after the console decision" \
        || bad "window stayed open"
else
    bad "no pending request appeared"
fi

step "B. Decision from the window (deny), the console comes second"
echo "  Click DENY in the window that appears now."
request B "live test B" "id -un"
if n=$(wait_nonce); then
    finish B
    grep -q "declined root" "$OUT/B" && ok "container got the human deny hint" \
        || { bad "container output:"; cat "$OUT/B"; }
    r=$("${GATE[@]}" allow "$n" 2>&1) && bad "late console allow was accepted: $r" \
        || ok "late console decision refused: $r"
else
    bad "no pending request appeared"
fi

step "C. JSON for programs; decision with --by"
echo "  Do NOT click the window; the script answers deny itself."
request C "live test C" "id -g"
if n=$(wait_nonce); then
    "${GATE[@]}" show "${n:0:6}" --json >"$OUT/C.json"
    cat "$OUT/C.json"
    grep -q '"untrusted": {' "$OUT/C.json" && grep -q '"reason": "live test C"' "$OUT/C.json" \
        && ok "show --json puts the fields under untrusted" || bad "unexpected JSON"
    "${GATE[@]}" deny "${n:0:6}" --by live-test
    finish C
    grep -q "declined root" "$OUT/C" && ok "container got deny" || { bad "container output:"; cat "$OUT/C"; }
    journalctl --user -u agnt-snbx-$NAME-sudo-gate --since "-2min" | grep -q "decided by live-test" \
        && ok "daemon log shows by=live-test" || bad "no 'decided by live-test' in the daemon log"
else
    bad "no pending request appeared"
fi

step "Result: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
