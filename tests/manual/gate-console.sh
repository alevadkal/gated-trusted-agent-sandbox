#!/bin/bash
# Manual test: gate decisions from the console with the confirmation code (G-15, G-16, G-17, G-19).
# req: G-16 G-19
# Description: tests/manual/README.md. Run on the host: tests/manual/gate-console.sh SANDBOX_DIR
# Fully automatic, an ordinary test (user 2026-12-06: no model calls, anyone may run it): it reads
# each code with `gate show` and approves only its OWN test requests, identified by a unique marker
# in the reason and the exact command (G-18: requests of agents are never decided here).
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

MARK="gct-$$-$RANDOM$RANDOM"           # this run's marker in every test reason
# request NAME REASON CMD: sudo CMD in the container in the background, output to $OUT/NAME.
# Different CMDs: a repeat of a denied argv+cwd within 10 s is auto-denied (G-10).
request() {
    podman exec -u dev -w /work "$DEV" bash -c "SUDO_GATE_REASON='$2 $MARK' sudo $3" \
        >"$OUT/$1" 2>&1 </dev/null &
    echo $! >"$OUT/$1.pid"
}
# wait_nonce REASON CMD: nonce of OUR pending request (reason with this run's marker and the
# exact command; up to 20 s). Other requests (agents) are never touched.
wait_nonce() {
    local n j
    for _ in {1..100}; do
        for n in $("${GATE[@]}" list 2>/dev/null | awk '{print $1}'); do
            j=$("${GATE[@]}" show "$n" --json 2>/dev/null) || continue
            grep -qF "\"reason\": \"$1 $MARK\"" <<<"$j" && grep -qF "\"argv\": \"$2\"" <<<"$j" \
                && { echo "$n"; return 0; }
        done
        sleep 0.2
    done
    return 1
}
finish() { wait "$(cat "$OUT/$1.pid")" 2>/dev/null; }

step "0. Install host components and (re)start the sandbox (current profile)"
./install.sh || { echo "install.sh failed"; exit 1; }
./sandbox.sh up -C "$SBX" || { echo "sandbox.sh up failed"; exit 1; }
systemctl --user show -p Environment agnt-snbx-$NAME-sudo-gate.service | grep -q GATE_UI= \
    && bad "gate daemon runs with GATE_UI (old code with a window)" || ok "gate daemon of the new code (no GATE_UI)"

# code_of NONCE: the confirmation code printed by `gate show`
code_of() { "${GATE[@]}" show "$1" | sed -n 's/^  code to allow *\([a-z]*\).*/\1/p'; }

step "A. allow N CODE (the code read from show)"
request A "live test A" "id -u"
if n=$(wait_nonce "live test A" "id -u"); then
    code=$(code_of "$n")
    [[ "$code" =~ ^[a-hj-km-z]{4}$ ]] && ok "show prints a 4-letter code without i/l ($code)" || bad "code '$code'"
    "${GATE[@]}" allow "$n" "${code^^}"
    finish A
    grep -qx 0 "$OUT/A" && ok "allow with the code (upper case): container got root" || { bad "container output:"; cat "$OUT/A"; }
else
    bad "no own pending request (marker and command) appeared"
fi

step "B. A wrong code is a deny"
request B "live test B" "id -un"
if n=$(wait_nonce "live test B" "id -un"); then
    real=$(code_of "$n")
    wrong=abcd; [[ "$real" == abcd ]] && wrong=abce
    r=$("${GATE[@]}" allow "$n" "$wrong" 2>&1) && bad "wrong code accepted: $r" || ok "wrong code refused: $r"
    finish B
    grep -q "declined root" "$OUT/B" && ok "container got the human deny hint" \
        || { bad "container output:"; cat "$OUT/B"; }
else
    bad "no own pending request (marker and command) appeared"
fi

step "C. JSON for programs has no code; decision with --by"
request C "live test C" "id -g"
if n=$(wait_nonce "live test C" "id -g"); then
    "${GATE[@]}" show "${n:0:6}" --json >"$OUT/C.json"
    grep -q '"untrusted": {' "$OUT/C.json" && grep -qF "\"reason\": \"live test C $MARK\"" "$OUT/C.json" \
        && ok "show --json puts the fields under untrusted" || { bad "unexpected JSON"; cat "$OUT/C.json"; }
    real=$(code_of "$n")
    [[ -n "$real" ]] && ! grep -q "$real" "$OUT/C.json" && ok "no code in show --json" || bad "code in --json or no code"
    "${GATE[@]}" deny "${n:0:6}" --by live-test
    finish C
    grep -q "declined root" "$OUT/C" && ok "container got deny" || { bad "container output:"; cat "$OUT/C"; }
    journalctl --user -u agnt-snbx-$NAME-sudo-gate --since "-2min" | grep -q "decided by live-test" \
        && ok "daemon log shows by=live-test" || bad "no 'decided by live-test' in the daemon log"
else
    bad "no own pending request (marker and command) appeared"
fi

step "D. watch --all from / : Cyrillic input asked again, then the code"
request D "live test D" "id -G"
if n=$(wait_nonce "live test D" "id -G"); then
    code=$(code_of "$n")
    # watch --all answers the first request it shows: only ours may be pending in any sandbox
    # (a foreign one shown first would get a wrong code = deny, never allow: codes are per request)
    others=$(find "$XDG_RUNTIME_DIR" -maxdepth 3 -path '*/agnt-snbx-*-sudo-gate/pending/*.json' | grep -vc "/$n.json$")
    [[ "$others" == 0 ]] || bad "other pending requests: $others (step D answers them with a wrong code = deny)"
    # "rold" typed in the Cyrillic layout (UTF-8 bytes; the script itself stays ASCII), then the code
    printf '\xd1\x80\xd0\xbe\xd0\xbb\xd0\xb4\n%s\n' "$code" \
        | (cd / && timeout 20 "$OLDPWD/sandbox.sh" gate watch --all) >"$OUT/D.watch" 2>&1
    finish D
    cat "$OUT/D.watch"
    grep -q "^0" "$OUT/D" && ok "container got root after the code in watch --all" || { bad "container output:"; cat "$OUT/D"; }
    grep -q "sandbox $NAME" "$OUT/D.watch" && grep -q "not 4 Latin letters (keyboard layout?)" "$OUT/D.watch" \
        && grep -q "got '$code'" "$OUT/D.watch" && grep -q "allow sent" "$OUT/D.watch" \
        && ok "watch --all: sandbox name, layout re-ask, input echoed, allow sent" || bad "watch output differs"
else
    bad "no own pending request (marker and command) appeared"
fi

step "Result: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
