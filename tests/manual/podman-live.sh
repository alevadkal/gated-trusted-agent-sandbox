#!/bin/bash
# Live test (no questions, an ordinary test: anyone may run it, an agent too, N-6): live
# verification pass after the Podman switch (N-8).
# Description: tests/manual/README.md. Run on the host: tests/manual/podman-live.sh [--display]
# It makes its own throwaway headless sandbox t<random>n (fresh volumes, removed at the end, M-20)
# and touches no working sandbox: no install.sh, no stop-host (both stop the host units of all
# sandboxes). There is no root command (G-0d): `root` and `task root` must be refused.
set -u
case "${1:-}" in ""|--display) ;; *) echo "usage: tests/manual/podman-live.sh [--display]"; exit 2 ;; esac
cd "$(dirname "$0")/../.." || exit 1
NAME=t$((RANDOM % 9000 + 1000))n
DEV=agnt-snbx-$NAME-dev
WESTON=agnt-snbx-$NAME-weston.service             # own Weston (M-12, per sandbox)
TOP=$(mktemp -d)
SBX=$TOP/$NAME
CONF=$SBX/agnt-snbx.conf
SRC=$TOP/src
REG="$HOME/.config/agnt-snbx/sandboxes"
TAG=n8$$
LOG=${TMPDIR:-/tmp}/agnt-snbx-n8-$(date +%Y%m%d-%H%M%S)
mkdir -p "$LOG" "$SRC"
exec > >(tee "$LOG/run.log") 2>&1          # the whole run is kept with the logs
sb() { ./sandbox.sh "$@" -C "$SBX"; }      # the sandbox under test (M-7)
sbroot() { ./sandbox.sh -C "$SBX" root -- "$@"; }   # G-0d: must be refused (no root command)
pass=0 fail=0
ok()   { echo "  PASS $*"; pass=$((pass + 1)); }
bad()  { echo "  FAIL $*"; fail=$((fail + 1)); }
STEP_T=
step() {        # prints how long the previous step took, then the new header
    [[ -n "$STEP_T" ]] && echo "  (step: $((SECONDS - STEP_T)) s)"
    STEP_T=$SECONDS; echo; echo "=== $*"
}
cx()   { podman exec -u dev "$DEV" bash -c "$1"; }          # command in dev as dev
check_log() {   # check_log NAME CMD...: run, keep the output, PASS/FAIL by exit code + FAIL lines
    local name=$1; shift
    local t0=$SECONDS
    "$@" 2>&1 | sed 's/\x1b\[[0-9;]*m//g' >"$LOG/$name.log"; local rc=${PIPESTATUS[0]}
    local nf; nf=$(grep -c ' FAIL' "$LOG/$name.log")
    [[ $rc -eq 0 && $nf -eq 0 ]] && ok "$name: no FAIL ($(grep -c '^ *\(OK\|PASS\)' "$LOG/$name.log") OK, $((SECONDS - t0)) s)" \
        || { bad "$name: rc=$rc, FAIL lines:"; grep ' FAIL' "$LOG/$name.log" | sed 's/^/      /'; }
}
CREATED='' TASK_STARTED=''
# Removes only what this run created (review 2026-12-06: a leftover sandbox of the same name
# is not ours). No output first: after Ctrl-C tee is gone and an echo would kill the shell.
cleanup() {
    trap '' PIPE
    [[ -n "$CREATED" ]] && echo yes | ./sandbox.sh rm "$NAME" >/dev/null 2>&1
    [[ -n "$TASK_STARTED" ]] && ./sandbox.sh task down >/dev/null 2>&1
    rm -rf "$TOP"
    step "Cleanup: sandbox $NAME removed${TASK_STARTED:+, task container stopped}"
    echo "  logs kept in $LOG/"
}
trap cleanup EXIT

step "0. A fresh throwaway sandbox $NAME (M-20: no working sandbox is touched)"
# not install.sh (it stops the host units of ALL sandboxes): ./sandbox.sh of this repo runs
# the repo's engine, so the test sandbox gets the code under test (M-2)
[[ -e "$REG/$NAME" || -L "$REG/$NAME" ]] && { echo "sandbox $NAME is already registered: refusing (not ours)"; exit 1; }
for v in "agnt-snbx-$NAME-work" "agnt-snbx-$NAME-home"; do
    podman volume exists "$v" && { echo "volume $v already exists: refusing (M-20 needs fresh volumes)"; exit 1; }
done
./sandbox.sh new "$SBX" --name "$NAME" >"$LOG/new.log" 2>&1 || { echo "new failed"; cat "$LOG/new.log"; exit 1; }
CREATED=1
sed -i "/^CLAUDE_AUTH=/d" "$CONF" && echo "CLAUDE_AUTH=none" >> "$CONF"   # D-13b: a throwaway sandbox: no shared login store
OTHERS0=$(systemctl --user list-units --state=active --plain --no-legend 'agnt-snbx-*-weston.service' | awk '{print $1}')

step "1. Build and start (N-4 rebuilt reference, T-8 two images, L-5 lifecycle)"
check_log up sb up        # its time = T-9 cached rebuild time
cx 'ls -A ~/.claude ~/.local/share/opencode/auth.json 2>/dev/null' | grep -q . \
    && { echo "agent logins found in $DEV: refusing (M-20)"; exit 1; }

step "2. sandbox.sh check (N-3 checks inside dev, S-2 caps/no engine socket, S-6/S-9 netguard and DNS, N-4 root reference)"
check_log check sb check

step "3. Task container (P-6 separate task container, T-8 base image without graphics)"
# The task container is engine-wide and used by the host agent (M-15): a running one is only
# checked (task up could recreate it under the agent's work); a stopped one is started and stopped.
if [[ $(podman inspect -f '{{.State.Running}}' agnt-snbx-task 2>/dev/null) == true ]]; then
    echo "  INFO the task container runs (in use?): only task check, no task up"
    check_log task-check sb task check
else
    TASK_STARTED=1
    check_log task-up sb task up
    check_log task-check sb task check
    check_log task-down sb task down && TASK_STARTED=
fi

step "4. Limits in dev, no gate mounts (S-4 pids/oom, G-0b)"
want=$(sed -n 's/^PIDS_LIMIT=//p' "$CONF" 2>/dev/null); want=${want:-8192}
got=$(cx 'cat /sys/fs/cgroup/pids.max 2>/dev/null')
[[ "$got" == "$want" ]] && ok "S-4 pids.max = $got" || bad "S-4 pids.max = '$got', expected $want"
got=$(cx 'cat /proc/self/oom_score_adj')
[[ "$got" == 200 ]] && ok "S-4 oom_score_adj = 200" || bad "S-4 oom_score_adj = '$got'"
mi=$(cx 'grep -E " /run/sudo-gate| /etc/agnt-snbx/gate-off" /proc/self/mountinfo')
echo "$mi" >"$LOG/gate-mounts.txt"
[[ -z "$mi" ]] && ok "G-0b no gate dir or gate-off mount in dev" || bad "G-0b gate mounts in dev: $mi"

step "5. Agent identity and tools (D-6 commit author = host user, O-1 OpenCode pin, L-4 /work layout)"
host_id="$(git config user.name) <$(git config user.email)>"
keys=$(cx 'git config --global -l' | cut -d= -f1 | sort | tr '\n' ' ')
[[ "$keys" == "user.email user.name " ]] && ok "D-6 container git config has only user.name/email" || bad "D-6 git config keys: $keys"
cid="$(cx 'git config user.name') <$(cx 'git config user.email')>"
[[ "$cid" == "$host_id" ]] && ok "D-6 container identity = host identity" || bad "D-6 container '$cid' vs host '$host_id'"
pin=$(sed -n 's/^ARG OPENCODE_VERSION=//p' container/Dockerfile.base)
ver=$(cx 'opencode --version 2>/dev/null' | tr -d '\r' | tail -1)
[[ -n "$pin" && "$ver" == *"$pin"* ]] && ok "O-1 opencode $ver = pin $pin" || bad "O-1 opencode '$ver', pin '$pin'"

step "6. Exchange round trip via a temporary project repo (X-2 git transport, X-9 init/push/fetch, D-6 author)"
git init -q "$SRC/repo" && git -C "$SRC/repo" commit -q --allow-empty -m 'n8 base'
br=$(git -C "$SRC/repo" symbolic-ref --short HEAD)
export REPO=$SRC/repo                  # REPO from the environment overrides agnt-snbx.conf (tests)
check_log init sb init
cx "cd /work/main && git switch -q -c $TAG host/$br && git commit -q --allow-empty -m 'n8 round trip' && git rev-parse HEAD" >"$LOG/commit.txt" 2>&1
check_log fetch sb fetch
want=$(tail -1 "$LOG/commit.txt")
got=$(git -C "$REPO" rev-parse -q --verify "refs/remotes/sandbox-$NAME/$TAG" 2>/dev/null)
[[ -n "$got" && "$got" == "$want" ]] && ok "X-2 commit from the container arrived as sandbox-$NAME/$TAG" || bad "X-2 sandbox-$NAME/$TAG = '$got', container commit '$want'"
author=$(git -C "$REPO" log -1 --format='%an <%ae>' "refs/remotes/sandbox-$NAME/$TAG" 2>/dev/null)
[[ "$author" == "$host_id" ]] && ok "D-6 agent commit author = host user" || bad "D-6 author '$author'"
unset REPO
cx 'test -d /work/trees' && ok "L-4 /work/trees exists (created by init)" || bad "L-4 /work/trees missing after init"
cx 'test -d /work/main/.git' && ok "L-4 /work/main is a git repo (after init)" || bad "L-4 /work/main is not a git repo after init"

step "7. Files without git (X-11 put-files, X-6 pull-files: no symlinks, no setuid, path checks)"
mkdir -p "$SRC/d" && echo data >"$SRC/d/file" && chmod 4755 "$SRC/d/file" && ln -s /etc/passwd "$SRC/d/link"
check_log put sb put-files "$SRC/d" "$TAG"
st=$(cx "cd /work/inbox/$TAG && stat -c '%U %a %n' * 2>&1; test -e link && echo HAS-LINK")
echo "$st" >"$LOG/put-stat.txt"
[[ "$st" == *"dev 755 file"* && "$st" != *HAS-LINK* ]] && ok "X-11 copy owned by dev, setuid stripped, symlink skipped" || bad "X-11 in container: $st"
sb put-files "$SRC/d" "$TAG" >"$LOG/put-again.log" 2>&1 && bad "X-11 second put without --force succeeded" || ok "X-11 overwrite refused without --force"
sb put-files "$SRC/d" 'bad;name' >/dev/null 2>&1 && bad "X-11 bad name accepted" || ok "X-11 bad name rejected"
cx "chmod 4755 /work/inbox/$TAG/file; ln -sf /etc/passwd /work/inbox/$TAG/link"
check_log pull sb pull-files "inbox/$TAG"
[[ -f "$SBX/sandbox-out/$TAG/file" && ! -e "$SBX/sandbox-out/$TAG/link" && ! -u "$SBX/sandbox-out/$TAG/file" ]] \
    && ok "X-6 pulled: file present, no symlink, no setuid" || bad "X-6 pulled: $(ls -la "$SBX/sandbox-out/$TAG" 2>&1 | tr '\n' ' ')"
sb pull-files ../etc >/dev/null 2>&1 && bad "X-6 path with .. accepted" || ok "X-6 path with .. rejected"
sb pull-files /etc >/dev/null 2>&1 && bad "X-6 absolute path accepted" || ok "X-6 absolute path rejected"
cx "rm -rf /work/inbox/$TAG"      # the setuid test file would (rightly) fail the final check (N-4)

step "8. No root command and the manual pause (G-0d no root command, G-13 freeze/thaw, N-2 subcommands)"
# G-0d: refused with any arguments; a marker shows that nothing ran in dev
for args in "" "--" "-- id -u" "-- touch /tmp/$TAG.root" "-- bash" "id -u"; do
    # shellcheck disable=SC2086
    out=$(./sandbox.sh -C "$SBX" root $args 2>&1); rc=$?
    [[ $rc -ne 0 && "$out" != 0 ]] && ok "G-0d root ${args:-(no args)}: refused (rc=$rc)" || bad "G-0d root ${args:-(no args)}: rc=$rc, output: $out"
    # shellcheck disable=SC2086
    out=$(./sandbox.sh task root $args 2>&1); rc=$?
    [[ $rc -ne 0 && "$out" != 0 ]] && ok "G-0d task root ${args:-(no args)}: refused (rc=$rc)" || bad "G-0d task root ${args:-(no args)}: rc=$rc, output: $out"
done
cx "test -e /tmp/$TAG.root" && bad "G-0d a root command ran in dev (/tmp/$TAG.root exists)" || ok "G-0d nothing ran in dev"
sb freeze >/dev/null 2>&1
[[ $(podman inspect -f '{{.State.Paused}}' "$DEV") == true ]] && ok "G-13 freeze pauses dev" || bad "G-13 freeze did not pause"
sbroot true >/dev/null 2>&1 && bad "G-0d root ran while frozen" || ok "G-0d root refused while frozen"
sb check 2>&1 | grep -qi frozen && ok "G-0b check reports the frozen sandbox" || bad "G-0b check did not report frozen"
sb up 2>&1 | grep -qi frozen && ok "G-0b up reports the frozen sandbox" || bad "G-0b up did not report frozen"
[[ $(podman inspect -f '{{.State.Paused}}' "$DEV") == true ]] && ok "G-0b up did not lift the pause" || bad "G-0b up lifted the pause"
sb thaw >/dev/null 2>&1
[[ $(podman inspect -f '{{.State.Paused}}' "$DEV") == false ]] && ok "G-13 thaw resumes dev" || bad "G-13 thaw did not resume"

step "9. Recreate containers: volumes survive, the rest does not (D-3/D-4 home and work volumes)"
cx "echo $TAG >/work/$TAG.marker; echo $TAG >/home/dev/.$TAG.marker"
cx "echo $TAG >/var/tmp/$TAG.marker"      # outside the volumes, written as dev (no root command, G-0d)
check_log down sb down
if [[ -n "$OTHERS0" ]]; then
    for u in $OTHERS0; do
        systemctl --user is-active -q "$u" && ok "M-12 down leaves the Weston of another sandbox ($u)" || bad "M-12 down stopped $u"
    done
else
    echo "  INFO no other sandbox in display: checked offline (tests/test-sandbox-dir.py)"
fi
check_log up-again sb up
cx "test -f /work/$TAG.marker" && ok "D-3 /work survives recreation" || bad "D-3 /work marker lost"
cx "test -f /home/dev/.$TAG.marker" && ok "D-4 /home/dev (agent logins) survives recreation" || bad "D-4 home marker lost"
cx "test -e /var/tmp/$TAG.marker" && bad "D-3 the /var/tmp marker outside the volumes survived (container not recreated?)" || ok "D-3 change outside the volumes is gone"
cx 'test -d /home/dev/.claude' && ok "D-4 Claude state dir in the home volume" || echo "  INFO D-4 no ~/.claude yet (no login in this sandbox)"

step "10. Stopped dev, e.g. after a relogin (L-5: up removes stopped containers first)"
podman stop -t 5 "$DEV" >/dev/null 2>&1
check_log up-after-stop sb up
[[ $(podman inspect -f '{{.State.Running}}' "$DEV") == true ]] && ok "L-5 dev running again after up" || bad "L-5 dev not running"

step "11. Final check (G-0b: no gate unit)"
systemctl --user is-active -q "agnt-snbx-$NAME-sudo-gate.service" && bad "G-0b a gate unit runs for $NAME" || ok "G-0b no gate unit for $NAME"
check_log check-final sb check

if [[ "${1:-}" == --display ]]; then
    step "12. Profile display (A-3 sound restrictions, P-* Weston); a Weston window opens"
    check_log up-display sb up display
    check_log check-display sb check
    check_log down-display sb down
    systemctl --user is-active -q "$WESTON" && bad "M-12 down left its Weston running" || ok "M-12 down stops its own Weston"
else
    echo; echo "  INFO profile display skipped (A-3): run with --display at the desk"
fi

step "Result: $pass passed, $fail failed (total $SECONDS s)"
[[ $fail -eq 0 ]]
