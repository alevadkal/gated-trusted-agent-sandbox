#!/bin/bash
# Manual test: gate decisions from the console with the confirmation code (G-15, G-16, G-17, G-19).
# req: G-16 G-17 G-19 M-20
# Description: tests/manual/README.md. Run on the host: tests/manual/gate-console.sh (no arguments)
# Fully automatic, an ordinary test (user 2026-12-06: no model calls, anyone may run it): it reads
# each code with `gate show` and approves only its OWN test requests, identified by a unique marker
# in the reason and the exact command (G-18: requests of agents are never decided here).
set -u
# M-20: a throwaway headless sandbox t<random>g with fresh volumes, removed at the end; no real
# agent ever runs there, so an approval can only reach this test's own requests.
cd "$(dirname "$0")/../.." || exit 1
(( $# == 0 )) || { echo "usage: tests/manual/gate-console.sh (no arguments: it makes its own sandbox, M-20)"; exit 2; }
NAME=t$((RANDOM % 9000 + 1000))g
DEV=agnt-snbx-$NAME-dev
TOP=$(mktemp -d)
SBX=$TOP/$NAME
OUT=$TOP/out; mkdir -p "$OUT"
REG="$HOME/.config/agnt-snbx/sandboxes"
GATE=(./sandbox.sh gate -C "$SBX")
CREATED=
cleanup() {     # removes only what this run created (a leftover of the same name is not ours)
    [[ -n "${MON:-}" ]] && kill "$MON" 2>/dev/null
    echo; echo "=== Cleanup: removing sandbox $NAME"
    [[ -n "$CREATED" ]] && echo yes | ./sandbox.sh rm "$NAME" >/dev/null 2>&1
    rm -rf "$TOP"
}
trap cleanup EXIT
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
# code_of NONCE: the confirmation code printed by `gate show`
# every code seen goes to $OUT/codes: none may be in a notification (G-17)
code_of() { "${GATE[@]}" show "$1" | sed -n 's/^  code to allow *\([a-z]*\).*/\1/p' | tee -a "$OUT/codes"; }

step "0. A fresh throwaway sandbox $NAME (M-20)"
# not install.sh: it stops the gate daemons of ALL sandboxes (working ones too)
diff -rq --exclude=__pycache__ host "$HOME/.agnt-snbx" >/dev/null \
    || { echo "$HOME/.agnt-snbx differs from host/ of this repo: run ./install.sh, then agnt-snbx up in your sandboxes"; exit 1; }
[[ -e "$REG/$NAME" || -L "$REG/$NAME" ]] && { echo "sandbox $NAME is already registered: refusing (not ours)"; exit 1; }
for v in "agnt-snbx-$NAME-work" "agnt-snbx-$NAME-home"; do
    podman volume exists "$v" && { echo "volume $v already exists: refusing (M-20 needs fresh volumes)"; exit 1; }
done
port=$(python3 -I -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
./sandbox.sh new "$SBX" --name "$NAME" >"$OUT/new.log" 2>&1 || { echo "new failed"; cat "$OUT/new.log"; exit 1; }
CREATED=1
sed -i "s/^VNC_WEB_PORT=.*/VNC_WEB_PORT=$port/" "$SBX/agnt-snbx.conf"
./sandbox.sh up headless -C "$SBX" >"$OUT/up.log" 2>&1 || { echo "up failed"; tail -20 "$OUT/up.log"; exit 1; }
podman exec -u dev "$DEV" sh -c 'ls -A ~/.claude ~/.local/share/opencode/auth.json 2>/dev/null' | grep -q . \
    && { echo "agent logins found in $DEV: refusing (M-20)"; exit 1; }
ok "fresh sandbox $NAME: new volumes, no agent logins"
systemctl --user show -p Environment "agnt-snbx-$NAME-sudo-gate.service" | grep -q GATE_UI= \
    && bad "gate daemon runs with GATE_UI (old code with a window)" || ok "gate daemon of the new code (no GATE_UI)"
# G-17: desktop notifications of the daemon, seen on the session bus
MON=
if [[ -n "${DBUS_SESSION_BUS_ADDRESS:-}" ]] && command -v dbus-monitor >/dev/null; then
    dbus-monitor --session "type='method_call',interface='org.freedesktop.Notifications',member='Notify'" \
        >"$OUT/notify" 2>&1 &
    MON=$!
    sleep 0.5
fi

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
    # (G-18: a request of an agent is never answered by the test, not even with a deny: skip D)
    others=$(find "$XDG_RUNTIME_DIR" -maxdepth 3 -path '*/agnt-snbx-*-sudo-gate/pending/*.json' | grep -vc "/$n.json$")
    if [[ "$others" != 0 ]]; then
        bad "other pending requests: $others - step D skipped (it would answer them); our request is denied"
        "${GATE[@]}" deny "$n" --by live-test >/dev/null; finish D
    else
        # "rold" typed in the Cyrillic layout (UTF-8 bytes; the script itself stays ASCII), then the code
        printf '\xd1\x80\xd0\xbe\xd0\xbb\xd0\xb4\n%s\n' "$code" \
            | (cd / && timeout 20 "$OLDPWD/sandbox.sh" gate watch --all) >"$OUT/D.watch" 2>&1
        finish D
        cat "$OUT/D.watch"
        grep -q "^0" "$OUT/D" && ok "container got root after the code in watch --all" || { bad "container output:"; cat "$OUT/D"; }
        grep -q "sandbox $NAME" "$OUT/D.watch" && grep -q "not 4 Latin letters (keyboard layout?)" "$OUT/D.watch" \
            && grep -q "got '$code'" "$OUT/D.watch" && grep -q "allow sent" "$OUT/D.watch" \
            && grep -q "UNVERIFIED.*live test D $MARK" "$OUT/D.watch" \
            && ok "watch --all: sandbox name, unverified reason, layout re-ask, input echoed, allow sent" || bad "watch output differs"
    fi
else
    bad "no own pending request (marker and command) appeared"
fi

step "E. Desktop notifications (G-17: they name the sandbox and the console, carry no code)"
if [[ -n "$MON" ]]; then
    sleep 0.5
    n=$(grep -c "sudo-gate $NAME: request waits" "$OUT/notify")
    [[ $n -eq 4 ]] && ok "a notification per request ($n)" || bad "notifications seen: $n (expected 4)"
    grep -q "sandbox $NAME waits for a decision in the console" "$OUT/notify" \
        && ok "notification names the sandbox and the console" || bad "notification text differs"
    if [[ ! -s "$OUT/codes" ]]; then bad "no codes recorded: the no-code check cannot run"
    elif grep -qwFf "$OUT/codes" "$OUT/notify"; then bad "a confirmation code is in a notification"
    else ok "no code in the notifications ($(wc -l <"$OUT/codes") codes)"; fi
else
    echo "  INFO no session bus or dbus-monitor: notifications not checked"
fi

step "Result: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
