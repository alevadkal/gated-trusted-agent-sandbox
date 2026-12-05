#!/bin/bash
# Live test (no questions; the user or, with the user's confirmation of the whole run, an agent
# runs it): live verification pass after the Podman switch (N-8).
# Description: tests/manual/README.md. Run on the host: tests/manual/podman-live.sh SANDBOX_DIR [--display]
# It drives podman/systemd on the host (every podman call of an agent prompts the user, H-5),
# recreates the containers (volumes stay) and leaves the sandbox up in the profile from its agnt-snbx.conf.
# It never approves gate requests: the only sudo calls are the auto-denied ones of `check`.
set -u
SBX=$(cd "${1:?usage: podman-live.sh SANDBOX_DIR [--display]}" && pwd -P) || exit 1
CONF=$SBX/agnt-snbx.conf
cd "$(dirname "$0")/../.." || exit 1
sb() { ./sandbox.sh "$@" -C "$SBX"; }                              # the sandbox under test (M-7)
NAME=$(sed -n 's/^NAME=//p' "$CONF" 2>/dev/null | tail -1)   # sandbox name (M-5)
[[ -n "$NAME" ]] || { echo "NAME is not set in $CONF"; exit 1; }
DEV=agnt-snbx-$NAME-dev
TAG=n8$$
LOG=$SBX/sandbox-out/n8-$(date +%Y%m%d-%H%M%S)
mkdir -p "$LOG"
exec > >(tee "$LOG/run.log") 2>&1          # the whole run is kept with the logs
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

cleanup() {
    step "Cleanup"
    podman exec -u dev "$DEV" bash -c "rm -rf /work/inbox/$TAG /work/$TAG.marker /home/dev/.$TAG.marker" 2>/dev/null
    # /work/main only if this run created it (the sandbox had no project repo before)
    [[ -n "$MAIN_NEW" ]] && podman exec -u dev "$DEV" rm -rf /work/main 2>/dev/null
    rm -rf "$SBX/sandbox-out/$TAG" "$SRC"
    echo "  logs kept in $LOG/"
}
SRC=$(mktemp -d)
MAIN_NEW=
PROFILE0=$(sed -n 's/^PROFILE=//p' "$CONF" 2>/dev/null); PROFILE0=${PROFILE0:-headless}
trap cleanup EXIT

step "1. Build and start (N-4 rebuilt reference, T-8 two images, L-5 lifecycle)"
check_log up sb up        # its time = T-9 cached rebuild time

step "2. sandbox.sh check (N-3 checks inside dev, S-2 caps/no engine socket, S-6/S-9 netguard and DNS, N-4 root reference, G-8 gate dir)"
check_log check sb check

step "3. Task container (P-6 separate task container, T-8 base image without graphics)"
check_log task-up sb task up
check_log task-check sb task check

step "4. Limits and gate mounts in dev (S-4 pids/oom, G-8 gate directories)"
want=$(sed -n 's/^PIDS_LIMIT=//p' "$CONF" 2>/dev/null); want=${want:-8192}
got=$(cx 'cat /sys/fs/cgroup/pids.max 2>/dev/null')
[[ "$got" == "$want" ]] && ok "S-4 pids.max = $got" || bad "S-4 pids.max = '$got', expected $want"
got=$(cx 'cat /proc/self/oom_score_adj')
[[ "$got" == 200 ]] && ok "S-4 oom_score_adj = 200" || bad "S-4 oom_score_adj = '$got'"
mi=$(cx 'grep " /run/sudo-gate" /proc/self/mountinfo')
echo "$mi" >"$LOG/gate-mounts.txt"
req=$(awk '$5 == "/run/sudo-gate/requests" {print $6}' <<<"$mi")
ans=$(awk '$5 == "/run/sudo-gate/answers" {print $6}' <<<"$mi")
[[ "$req" == rw,* && "$req" == *nosuid* && "$req" == *nodev* ]] && ok "G-8 requests: rw,nosuid,nodev" || bad "G-8 requests mount: '$req'"
[[ "$ans" == ro,* && "$ans" == *nosuid* && "$ans" == *nodev* ]] && ok "G-8 answers: ro,nosuid,nodev" || bad "G-8 answers mount: '$ans'"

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
cx 'test -e /work/main' || MAIN_NEW=1
[[ -n "$MAIN_NEW" ]] || echo "  INFO /work/main exists: the round trip uses it as is"
export REPO=$SRC/repo                  # REPO from the environment overrides agnt-snbx.conf (tests)
check_log init sb init
cx "cd /work/main && git switch -q -c $TAG host/$br && git commit -q --allow-empty -m 'n8 round trip' && git rev-parse HEAD" >"$LOG/commit.txt" 2>&1
check_log fetch sb fetch
want=$(tail -1 "$LOG/commit.txt")
got=$(git -C "$REPO" rev-parse -q --verify "refs/remotes/sandbox-$NAME/$TAG" 2>/dev/null)
[[ -n "$got" && "$got" == "$want" ]] && ok "X-2 commit from the container arrived as sandbox-$NAME/$TAG" || bad "X-2 sandbox-$NAME/$TAG = '$got', container commit '$want'"
author=$(git -C "$REPO" log -1 --format='%an <%ae>' "refs/remotes/sandbox-$NAME/$TAG" 2>/dev/null)
[[ "$author" == "$host_id" ]] && ok "D-6 agent commit author = host user" || bad "D-6 author '$author'"
[[ -n "$MAIN_NEW" ]] && cx "git -C /work/main switch -q --detach; git -C /work/main branch -q -D $TAG"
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

step "8. Manual pause (G-13 freeze/thaw, N-2 subcommands)"
sb freeze >/dev/null 2>&1
[[ $(podman inspect -f '{{.State.Paused}}' "$DEV") == true ]] && ok "G-13 freeze pauses dev" || bad "G-13 freeze did not pause"
sb thaw >/dev/null 2>&1
[[ $(podman inspect -f '{{.State.Paused}}' "$DEV") == false ]] && ok "G-13 thaw resumes dev" || bad "G-13 thaw did not resume"

step "9. Recreate containers: volumes survive, the rest does not (D-3/D-4 home and work volumes)"
cx "echo $TAG >/work/$TAG.marker; echo $TAG >/home/dev/.$TAG.marker"
podman exec -u 0 "$DEV" sh -c "echo $TAG >/etc/$TAG.marker"
check_log down sb down
check_log up-again sb up
cx "test -f /work/$TAG.marker" && ok "D-3 /work survives recreation" || bad "D-3 /work marker lost"
cx "test -f /home/dev/.$TAG.marker" && ok "D-4 /home/dev (agent logins) survives recreation" || bad "D-4 home marker lost"
podman exec "$DEV" test -e "/etc/$TAG.marker" && bad "D-3 /etc change survived (container not recreated?)" || ok "D-3 change outside the volumes is gone"
cx 'test -d /home/dev/.claude' && ok "D-4 Claude state dir in the home volume" || echo "  INFO D-4 no ~/.claude yet (no login in this sandbox)"

step "10. Stopped dev, e.g. after a relogin (L-5: up removes stopped containers first)"
podman stop -t 5 "$DEV" >/dev/null 2>&1
check_log up-after-stop sb up
[[ $(podman inspect -f '{{.State.Running}}' "$DEV") == true ]] && ok "L-5 dev running again after up" || bad "L-5 dev not running"

step "11. stop-host and back (N-2, H-2 host units), final check"
check_log stop-host sb stop-host
check_log up-after-stop-host sb up
check_log check-final sb check

if [[ "${2:-}" == --display ]]; then
    step "12. Profile display (A-3 sound restrictions, P-* Weston); a Weston window opens"
    check_log up-display sb up display
    check_log check-display sb check
    check_log up-back sb up "$PROFILE0"
else
    echo; echo "  INFO profile display skipped (A-3): run with --display at the desk"
fi

step "Result: $pass passed, $fail failed (total $SECONDS s)"
[[ $fail -eq 0 ]]
