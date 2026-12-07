#!/bin/bash
# Live test of several sandboxes at once (M-12, M-14, M-19): two throwaway headless sandboxes
# t<random>a/b side by side with ourgame or whatever else is running. Description: tests/manual/README.md.
# Run on the host: tests/manual/multi-sandbox.sh. No questions; it approves no gate request
# (the only sudo calls are the auto-denied ones of `check`), and removes both sandboxes at the end.
set -u
cd "$(dirname "$0")/../.." || exit 1
R=$((RANDOM % 9000 + 1000))
A=t${R}a B=t${R}b
TOP=$(mktemp -d)
LOG=$TOP/logs; mkdir -p "$LOG"
REG="$HOME/.config/agnt-snbx/sandboxes"
pass=0 fail=0
ok()   { echo "  PASS $*"; pass=$((pass + 1)); }
bad()  { echo "  FAIL $*"; fail=$((fail + 1)); }
step() { echo; echo "=== $*"; }
sb()   { local d=$1; shift; ./sandbox.sh "$@" -C "$TOP/$d"; }
check_log() {   # check_log NAME CMD...: PASS/FAIL by exit code and FAIL lines, output kept
    local name=$1; shift
    # strip color escapes: check-sandbox.sh prints \e[31mFAIL\e[0m, ' FAIL' would not match (M-19c)
    "$@" 2>&1 | sed 's/\x1b\[[0-9;]*m//g' >"$LOG/$name.log"; local rc=${PIPESTATUS[0]}
    local nf; nf=$(grep -c ' FAIL' "$LOG/$name.log")
    [[ $rc -eq 0 && $nf -eq 0 ]] && ok "$name: no FAIL" \
        || { bad "$name: rc=$rc, FAIL lines:"; grep ' FAIL' "$LOG/$name.log" | sed 's/^/      /'; tail -3 "$LOG/$name.log" | sed 's/^/      | /'; }
}
CREATED=
cleanup() {
    step "Cleanup"
    for n in "$A" "$B"; do
        # only what this run created (review 2026-12-06: a leftover of the same name is not ours)
        [[ " $CREATED " == *" $n "* && -L "$REG/$n" ]] && echo yes | ./sandbox.sh rm "$n" >/dev/null 2>&1
    done
    rm -rf "$TOP"
}
trap cleanup EXIT

# req: M-4 M-12
step "1. Two sandboxes (M-4 new)"
for n in "$A" "$B"; do
    [[ -e "$REG/$n" || -L "$REG/$n" ]] && { echo "sandbox $n is already registered: refusing (not ours)"; exit 1; }
    if ./sandbox.sh new "$TOP/$n" --name "$n" >/dev/null; then CREATED+=" $n"; else bad "new $n"; fi
done
sed -i "s/^MODE=.*/MODE=strict/" "$TOP/$A/agnt-snbx.conf" "$TOP/$B/agnt-snbx.conf"   # M-13 gate per sandbox: strict mode
for c in "$TOP/$A/agnt-snbx.conf" "$TOP/$B/agnt-snbx.conf"; do   # D-13b: throwaway sandboxes: no shared login store
    sed -i "/^CLAUDE_AUTH=/d" "$c" && echo "CLAUDE_AUTH=none" >> "$c"
done
check_log "up-$A" sb "$A" up
check_log "up-$B" sb "$B" up

# req: M-5 M-13
step "2. Derived names and labels (M-5)"
for n in "$A" "$B"; do
    for c in "agnt-snbx-$n-dev" "agnt-snbx-$n-netguard"; do
        [[ $(podman inspect -f '{{index .Config.Labels "agnt-snbx.sandbox"}}' "$c" 2>/dev/null) == "$n" ]] \
            && ok "$c runs, label $n" || bad "$c missing or wrong label"
    done
    for v in "agnt-snbx-$n-work" "agnt-snbx-$n-home"; do
        [[ $(podman volume inspect -f '{{index .Labels "agnt-snbx.sandbox"}}' "$v" 2>/dev/null) == "$n" ]] \
            && ok "volume $v, label $n" || bad "volume $v missing or wrong label"
    done
    systemctl --user is-active -q "agnt-snbx-$n-sudo-gate.service" && ok "gate daemon of $n runs (M-13)" || bad "no gate daemon for $n"
done

# req: M-14
step "3. check in both: own mounts only, other sandboxes closed (M-14)"
# a real listener in B (an agent dev server on 8000), so A's probe of it is not vacuous (M-14b)
podman exec -d -u dev "agnt-snbx-$B-dev" python3 -m http.server --bind 0.0.0.0 8000 >/dev/null
for _ in 1 2 3 4 5 6 7 8 9 10; do
    podman exec -u dev "agnt-snbx-$B-dev" curl -fsS -o /dev/null --max-time 2 http://127.0.0.1:8000/ 2>/dev/null && break; sleep 0.5
done
podman exec -u dev "agnt-snbx-$B-dev" curl -fsS -o /dev/null --max-time 2 http://127.0.0.1:8000/ \
    && ok "$B serves on 8000 (inside its own sandbox)" || bad "no listener in $B on 8000"
check_log "check-$A" sb "$A" check
check_log "check-$B" sb "$B" check
BIP=$(podman inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "agnt-snbx-$B-netguard" | awk '{print $1}')
grep -q "closed .*$BIP:8000" "$LOG/check-$A.log" && ok "$A finds $B's listener $BIP:8000 closed" || bad "$A did not probe $B's listener ($BIP:8000)"
grep -q "only this sandbox's directories from host tmpfs ($A)" "$LOG/check-$A.log" && ok "$A mount check is per sandbox" || bad "$A mount check line missing"

# req: M-6 M-7
step "4. list and rm (M-6, M-7)"
out=$(./sandbox.sh list)
grep -qE "^$A +running +/" <<<"$out" && grep -qE "^$B +running +/" <<<"$out" && ok "list shows both running" || bad "list: $out"
echo yes | ./sandbox.sh rm "$A" >"$LOG/rm-$A.log" 2>&1
podman container exists "agnt-snbx-$A-dev" || podman container exists "agnt-snbx-$A-netguard" \
    && bad "rm $A left containers" || ok "rm $A removed its containers"
podman volume exists "agnt-snbx-$A-work" || podman volume exists "agnt-snbx-$A-home" \
    && bad "rm $A left volumes" || ok "rm $A removed its volumes"
podman network exists "agnt-snbx-$A" && bad "rm $A left the network" || ok "rm $A removed the network"
systemctl --user is-active -q "agnt-snbx-$A-sudo-gate.service" && bad "rm $A left the gate daemon" || ok "rm $A stopped its gate daemon"
[[ ! -L "$REG/$A" && -f "$TOP/$A/agnt-snbx.conf" ]] && ok "rm $A: registry entry gone, directory kept" || bad "rm $A registry/directory"
[[ $(podman inspect -f '{{.State.Running}}' "agnt-snbx-$B-dev" 2>/dev/null) == true ]] && ok "$B unaffected by rm $A" || bad "$B affected by rm $A"
echo yes | ./sandbox.sh rm "$B" >"$LOG/rm-$B.log" 2>&1
podman container exists "agnt-snbx-$B-dev" && bad "rm $B left dev" || ok "rm $B removed dev"

step "Result: $pass passed, $fail failed (total $SECONDS s)"
[[ $fail -eq 0 ]]
