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
free_port() { python3 -I -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'; }
check_log() {   # check_log NAME CMD...: PASS/FAIL by exit code and FAIL lines, output kept
    local name=$1; shift
    "$@" >"$LOG/$name.log" 2>&1; local rc=$?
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
step "1. Two sandboxes with their own noVNC ports (M-4 new, M-12 VNC port per sandbox)"
PA=$(free_port) PB=$(free_port)
for n in "$A" "$B"; do
    [[ -e "$REG/$n" || -L "$REG/$n" ]] && { echo "sandbox $n is already registered: refusing (not ours)"; exit 1; }
    if ./sandbox.sh new "$TOP/$n" --name "$n" >/dev/null; then CREATED+=" $n"; else bad "new $n"; fi
done
sed -i "s/^VNC_WEB_PORT=.*/VNC_WEB_PORT=$PA/" "$TOP/$A/agnt-snbx.conf"
sed -i "s/^VNC_WEB_PORT=.*/VNC_WEB_PORT=$PB/" "$TOP/$B/agnt-snbx.conf"
sed -i "s/^MODE=.*/MODE=strict/" "$TOP/$A/agnt-snbx.conf" "$TOP/$B/agnt-snbx.conf"   # M-13 gate per sandbox: strict mode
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
step "3. check in both: own mounts only, other sandboxes closed (M-14), noVNC on own port (S-5)"
check_log "check-$A" sb "$A" check
check_log "check-$B" sb "$B" check
grep -q "closed .*:$PB" "$LOG/check-$A.log" && ok "$A checked $B's port $PB closed" || bad "$A did not check $B's port"
grep -q "only this sandbox's directories from host tmpfs ($A)" "$LOG/check-$A.log" && ok "$A mount check is per sandbox" || bad "$A mount check line missing"

# req: M-12
step "4. Port taken by another sandbox: up refuses and says what to do (M-12)"
sed -i "s/^VNC_WEB_PORT=.*/VNC_WEB_PORT=$PA/" "$TOP/$B/agnt-snbx.conf"
out=$(sb "$B" up 2>&1); rc=$?
[[ $rc -ne 0 && "$out" == *"port $PA is taken"* && "$out" == *VNC_WEB_PORT* ]] && ok "up with a taken port refused with a hint" || bad "taken port: rc=$rc: $(tail -2 <<<"$out")"
sed -i "s/^VNC_WEB_PORT=.*/VNC_WEB_PORT=$PB/" "$TOP/$B/agnt-snbx.conf"
[[ $(podman inspect -f '{{.State.Running}}' "agnt-snbx-$B-dev" 2>/dev/null) == true ]] && ok "$B still running after the refusal" || bad "$B stopped by the refused up"

# req: M-6 M-7
step "5. list and rm (M-6, M-7)"
out=$(./sandbox.sh list)
grep -qE "^$A +running +$PA " <<<"$out" && grep -qE "^$B +running +$PB " <<<"$out" && ok "list shows both running with their ports" || bad "list: $out"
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
