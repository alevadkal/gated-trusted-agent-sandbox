#!/bin/bash
# agnt-snbx sandbox management (docs/requirements/checks.md, N-2).
set -euo pipefail

ROOT=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
ENV_FILE="$ROOT/.env"
TASK=agnt-snbx-task
# H-1: installed host components (copy of host/ made by install.sh, or a link to it while debugging).
HOST_HOME="$HOME/.agnt-snbx"

die() { echo "sandbox: $*" >&2; exit 1; }

# M-5: sandbox name. Every host-side name is derived from it; inside the container nothing changes.
# NAME comes from .env (key NAME=...); AGNT_SNBX_NAME in the environment overrides it (tests).
NAME_RE='^[a-z][a-z0-9]{0,15}$'
RESERVED=" task env base netguard dev "
valid_name() { [[ "$1" =~ $NAME_RE && "$RESERVED" != *" $1 "* ]]; }
NAME=${AGNT_SNBX_NAME:-$(sed -n 's/^NAME=//p' "$ENV_FILE" 2>/dev/null | tail -1)}
# Set only for commands that work on the named sandbox (need_name); task commands do not need it.
DEV='' NETGUARD='' GATE_UNIT='' GATE_DIR='' VOL_WORK='' VOL_HOME='' REMOTE='' VSC_DIR=''
need_name() {
    [[ -n "$NAME" ]] || die "NAME (sandbox name) is not set in .env"
    valid_name "$NAME" || die "bad sandbox name '$NAME': [a-z][a-z0-9]{0,15}, not one of:$RESERVED"
    DEV=agnt-snbx-$NAME-dev
    NETGUARD=agnt-snbx-$NAME-netguard
    GATE_UNIT=agnt-snbx-$NAME-sudo-gate.service
    GATE_DIR="${XDG_RUNTIME_DIR:?XDG_RUNTIME_DIR is not set}/agnt-snbx-$NAME-sudo-gate"
    VOL_WORK=agnt-snbx-$NAME-work
    VOL_HOME=agnt-snbx-$NAME-home
    REMOTE=sandbox-$NAME                  # git remote in the project repo (X-2/X-5)
    VSC_DIR="$HOME/.config/agnt-snbx-vscode/sandboxes/$NAME"
    export NAME
}

# Compose files per profile; the same value is written to COMPOSE_FILE (.env) for manual runs.
compose_files() {
    local f="$ROOT/compose.yaml"
    [[ "${PROFILE:-headless}" == display ]] && f+=":$ROOT/compose.display.yaml"
    echo "$f"
}
# Engine: rootless Podman (open.md, decision 2026-12-03). Compose = docker-compose as the
# provider of `podman compose`, talking to the user podman.socket (started on demand, H-2).
pcompose() {
    systemctl --user start podman.socket
    PODMAN_COMPOSE_WARNING_LOGS=false podman compose "$@"
}
compose() {
    local args=() f
    IFS=: read -ra f <<< "$(compose_files)"
    for x in "${f[@]}"; do args+=(-f "$x"); done
    pcompose --project-directory "$ROOT" "${args[@]}" "$@"
}

# set_env KEY VALUE - write/update only our own variable in .env (L-5)
set_env() {
    local key=$1 val=$2
    if grep -q "^${key}=" "$ENV_FILE"; then
        sed -i "s|^${key}=.*|${key}=${val}|" "$ENV_FILE"
    else
        echo "${key}=${val}" >> "$ENV_FILE"
    fi
}

load_env() {
    # GAME_REPO and GATE_UI from the environment take precedence over .env (handy for tests).
    local keep_repo=${GAME_REPO:-} keep_ui=${GATE_UI:-} keep_name=$NAME
    # shellcheck disable=SC1090
    source "$ENV_FILE"
    NAME=$keep_name               # validated by need_name, exported for compose
    [[ -n "$keep_repo" ]] && GAME_REPO=$keep_repo
    [[ -n "$keep_ui" ]] && GATE_UI=$keep_ui
    return 0
}

# --- Code exchange (section 3) ----------------------------------------------
# Two repos can be exchanged: the game repo (default, $GAME_REPO <-> /work/main) and,
# with --env, this environment repo ($ROOT <-> /work/env, L-1). Agent branches of the
# env repo change the sandbox itself: review them with extra care.
REPO='' CDIR='' SANDBOX_URL=''

select_repo() {           # sets REPO/CDIR/SANDBOX_URL; returns 0 if --env was consumed
    if [[ "${1:-}" == --env ]]; then
        REPO=$ROOT CDIR=/work/env
    else
        load_env
        [[ -n "${GAME_REPO:-}" ]] || die "GAME_REPO (path to the game repo on the host) is not set in .env"
        REPO=$GAME_REPO CDIR=/work/main
    fi
    git -C "$REPO" rev-parse --git-dir >/dev/null 2>&1 || die "$REPO - not a git repo"
    SANDBOX_URL="ext::podman exec -i -u dev $DEV git %s $CDIR"
    [[ "${1:-}" == --env ]]
}

# X-3: protocol.ext.allow only via -c, never in config; submodules are left alone.
ggit() { git -C "$REPO" -c protocol.ext.allow=always "$@"; }

ensure_remote() {
    local cur
    if cur=$(git -C "$REPO" remote get-url "$REMOTE" 2>/dev/null); then
        # An older ext:: URL of ours (docker engine, old container name) is updated in place.
        if [[ "$cur" != "$SANDBOX_URL" && "$cur" == "ext::"*" exec -i -u dev "*" git %s $CDIR" ]]; then
            git -C "$REPO" remote set-url "$REMOTE" "$SANDBOX_URL"; cur=$SANDBOX_URL
        fi
        [[ "$cur" == "$SANDBOX_URL" ]] \
            || die "remote '$REMOTE' in $REPO points elsewhere; remove it: git remote remove $REMOTE"
    else
        git -C "$REPO" remote add "$REMOTE" "$SANDBOX_URL"
    fi
    # No fetch refspec: otherwise push creates sandbox-NAME/host/*, and a bare `git fetch` would pull everything.
    git -C "$REPO" config --unset-all "remote.$REMOTE.fetch" || true
}

# X-9: init [--env] - empty repo in the container + first push.
cmd_init() {
    local env=; select_repo "${1:-}" && { env=--env; shift; }
    podman exec -u dev "$DEV" bash -c "
        set -e
        mkdir -p /work/trees
        if [[ ! -d $CDIR/.git ]]; then git init -q $CDIR; echo 'created $CDIR'
        else echo '$CDIR already exists'; fi"
    cmd_push $env "$@"
}

# X-4: push [--env] [branch] - host -> container, into refs/heads/host/<branch>.
cmd_push() {
    select_repo "${1:-}" && shift
    ensure_remote
    local branch=${1:-$(git -C "$REPO" symbolic-ref --short HEAD)}
    [[ "$branch" =~ ^[A-Za-z0-9._/-]+$ ]] || die "odd branch name: $branch"
    # git refuses to update a checked-out branch: if host/<branch> is checked out, detach it.
    podman exec -u dev "$DEV" bash -c "
        [[ \$(git -C $CDIR symbolic-ref -q HEAD) != refs/heads/host/$branch ]] || git -C $CDIR switch -q --detach" 2>/dev/null || true
    ggit push --no-recurse-submodules "$REMOTE" "+refs/heads/$branch:refs/heads/host/$branch"
    echo "pushed: $branch -> host/$branch in $CDIR"
}

# X-5: fetch [--env] - container -> host, into refs/remotes/sandbox-NAME/*, except host/*.
cmd_fetch() {
    select_repo "${1:-}" || true
    ensure_remote
    ggit fetch --no-recurse-submodules --prune "$REMOTE" \
        "+refs/heads/*:refs/remotes/$REMOTE/*" '^refs/heads/host/*'
    git -C "$REPO" branch -r --list "$REMOTE/*" -v --no-abbrev | cut -c1-120
    # Hidden/deceptive characters in files the agents changed (Trojan Source etc.).
    local ref base files bad=0 out
    for ref in $(git -C "$REPO" for-each-ref --format='%(refname)' "refs/remotes/$REMOTE/"); do
        base=$(git -C "$REPO" merge-base HEAD "$ref" 2>/dev/null) || base=$(git -C "$REPO" hash-object -t tree /dev/null)
        mapfile -t files < <(git -C "$REPO" diff --name-only --diff-filter=ACMR "$base" "$ref")
        (( ${#files[@]} )) || continue
        out=$("$ROOT/tools/check-text.py" --repo "$REPO" --rev "$ref" "${files[@]}") \
            || { bad=1; echo "== ${ref#refs/remotes/}"; echo "$out"; }
    done
    (( bad == 0 )) || echo "!! hidden/non-ASCII characters found above - inspect before merging"
    echo "Review before merge: .vscode/ .devcontainer/ CMake* Makefile .envrc .gitmodules .gitattributes (X-8)"
    [[ "$REPO" != "$ROOT" ]] || echo "!! env repo: agent branches change the sandbox itself (Dockerfile, sudoers, netguard) - review with extra care"
}

# Target container of put-files/pull-files: the sandbox's dev, or agnt-snbx-task with --task (P-6).
running() { podman inspect -f '{{.State.Running}}' "$1" 2>/dev/null | grep -q true; }
TARGET=
select_target() {         # sets TARGET; returns 0 if --task was consumed
    if [[ "${1:-}" == --task ]]; then TARGET=$TASK; else need_name; TARGET=$DEV; fi
    running "$TARGET" || die "$TARGET is not running"
    [[ "${1:-}" == --task ]]
}

# X-6: pull-files [--task] <path> - files outside git into sandbox-out/, no symlinks, no setuid.
cmd_pull_files() {
    select_target "${1:-}" && shift
    local path=${1:-}
    [[ -n "$path" ]] || die "usage: pull-files [--task] <path inside /work>"
    [[ "$path" =~ ^[A-Za-z0-9._/@+-]+$ ]] || die "invalid characters in path"
    [[ "$path" != /* && "/$path/" != */../* ]] || die "path must be relative and without .."
    mkdir -p "$ROOT/sandbox-out"
    rsync -rtp --no-links --chmod=ug-s,go-w --blocking-io --rsh="podman exec -i -u dev" \
        "$TARGET:/work/$path" "$ROOT/sandbox-out/"
    echo "copied from $TARGET to sandbox-out/$(basename "$path")"
}

# X-11: put-files [--task] [--force] <host dir> [name] - copy INTO /work/inbox/<name>
# (no mounts, D-8): no symlinks, no setuid/setgid, owner dev.
cmd_put_files() {
    select_target "${1:-}" && shift
    local force=
    [[ "${1:-}" == --force ]] && { force=1; shift; }
    local src=${1:-} name=${2:-}
    [[ -d "$src" ]] || die "usage: put-files [--task] [--force] <host dir> [name]"
    src=$(readlink -f "$src")
    [[ -n "$name" ]] || name=$(basename "$src")
    [[ "$name" =~ ^[A-Za-z0-9._-]+$ && "$name" != . && "$name" != .. ]] || die "name: only [A-Za-z0-9._-]"
    if podman exec -u dev "$TARGET" test -e "/work/inbox/$name"; then
        [[ -n "$force" ]] || die "/work/inbox/$name exists in $TARGET (use --force to overwrite)"
    fi
    podman exec -u dev "$TARGET" sh -c 'umask 022; mkdir -p "$1"' sh "/work/inbox/$name"
    rsync -rtp --no-links --chmod=ug-s,go-w --blocking-io --rsh="podman exec -i -u dev" \
        "$src/" "$TARGET:/work/inbox/$name/"
    echo "copied to $TARGET:/work/inbox/$name"
}

# X-9: reset - recreate the work volume (--all: the home volume too).
cmd_reset() {
    local all=${1:-}
    [[ -z "$all" || "$all" == --all ]] || die "usage: reset [--all]"
    load_env
    if podman inspect "$DEV" >/dev/null 2>&1 && [[ -n "${GAME_REPO:-}" ]]; then
        echo "== fetching commits from the container before reset"
        cmd_fetch
    else
        echo "!! fetch failed (container not running or no GAME_REPO): commits in /work will be lost"
    fi
    if podman exec "$DEV" test -d /work/env/.git 2>/dev/null; then
        echo "== fetching env-repo branches from the container before reset"
        cmd_fetch --env
    fi
    if podman inspect "$DEV" >/dev/null 2>&1; then
        echo "== uncommitted in /work (will be lost):"
        podman exec -u dev "$DEV" bash -c '
            for r in /work/main /work/trees/*; do
                [[ -e "$r/.git" ]] || continue
                s=$(git -C "$r" status --short | head -20)
                [[ -n "$s" ]] && printf "%s:\n%s\n" "$r" "$s"
            done; true'
    fi
    local vols=$VOL_WORK
    [[ "$all" == --all ]] && vols="$VOL_WORK $VOL_HOME (agent logins!)"
    read -r -p "Delete volume: $vols ? Type yes: " ans
    [[ "$ans" == yes ]] || die "cancelled"
    compose down
    podman volume rm "$VOL_WORK"
    [[ "$all" == --all ]] && podman volume rm "$VOL_HOME"
    echo "done; next: ./sandbox.sh up && ./sandbox.sh init"
}

# --- VS Code (S-11, V-1): own profile per sandbox (VSC_DIR, M-5) --------------

cmd_code() {
    podman inspect -f '{{.State.Running}}' "$DEV" 2>/dev/null | grep -q true || die "container is not running"
    local cfg="$VSC_DIR/User/globalStorage/ms-vscode-remote.remote-containers/nameConfigs"
    mkdir -p "$cfg" "$VSC_DIR/ext"
    cat > "$VSC_DIR/User/settings.json" <<'JSON'
{
  "dev.containers.gitCredentialHelperConfigLocation": "none",
  "dev.containers.copyGitConfig": false,
  "dev.containers.dockerCredentialHelper": false,
  "dev.containers.dockerPath": "podman",
  "remote.autoForwardPorts": false,
  "dev.containers.mountWaylandSocket": false,
  "telemetry.telemetryLevel": "off"
}
JSON
    cat > "$cfg/$DEV.json" <<'JSON'
{
  "remoteUser": "dev",
  "workspaceFolder": "/work",
  "extensions": [
    "llvm-vs-code-extensions.vscode-clangd",
    "ms-vscode.cmake-tools",
    "vadimcn.vscode-lldb"
  ]
}
JSON
    # Empty GNUPGHOME: Dev Containers will forward a socket with no host agent behind it.
    install -d -m 700 "$VSC_DIR/gnupg-empty"
    local vsc=(env -u SSH_AUTH_SOCK -u GPG_AGENT_INFO GNUPGHOME="$VSC_DIR/gnupg-empty" code --user-data-dir "$VSC_DIR" --extensions-dir "$VSC_DIR/ext")
    "${vsc[@]}" --list-extensions | grep -qx ms-vscode-remote.remote-containers \
        || "${vsc[@]}" --install-extension ms-vscode-remote.remote-containers
    local hex
    hex=$(printf '{"containerName":"/%s"}' "$DEV" | od -An -tx1 | tr -d ' \n')
    echo "VS Code is a trusted channel: keep its window closed while agents run autonomously (section 0)."
    "${vsc[@]}" --folder-uri "vscode-remote://attached-container+$hex/work"
}


need_install() {
    [[ -x "$HOST_HOME/sudo-gate/agnt-snbx-sudo-gate" ]] || die "host components are not installed: ./install.sh"
}
# H-1: warning (not FAIL) when the installed copy differs from host/ in this repo.
check_install() {
    echo "== Host: installed components (H-1)"
    if [[ "$(readlink -f "$HOST_HOME")" == "$ROOT/host" ]]; then
        echo "  OK   $HOST_HOME is a link to this repo (debugging)"
    elif diff -rq "$ROOT/host" "$HOST_HOME" >/dev/null 2>&1; then
        echo "  OK   $HOST_HOME matches host/ in this repo"
    else
        echo "  WARN $HOST_HOME differs from host/ in this repo: ./install.sh"
    fi
}

# H-2: host services run from ~/.agnt-snbx as transient systemd --user units (no package,
# no unit files). Started on first use, they live until logout or `sandbox.sh stop-host`.
# run_unit UNIT CMD... - start UNIT unless it is already active.
run_unit() {
    local unit=$1; shift
    systemctl --user is-active -q "$unit" && return 0
    systemctl --user reset-failed "$unit" 2>/dev/null || true
    systemd-run --user -q --collect --unit="$unit" -p Restart=on-failure -p RestartSec=2 \
        --setenv=DISPLAY="${DISPLAY:-}" --setenv=XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}" "$@" \
        || die "cannot start $unit"
}
start_gate() {
    need_install
    local ui=${GATE_UI:-both}
    [[ "$ui" == both || "$ui" == console ]] || die "GATE_UI must be both or console (G-17), not '$ui'"
    # G-17: a running daemon with another mode is restarted (it answers deny to nothing pending: G-13)
    if systemctl --user is-active -q "$GATE_UNIT" \
        && ! systemctl --user show -p Environment "$GATE_UNIT" | grep -qw "GATE_UI=$ui"; then
        systemctl --user stop "$GATE_UNIT"
    fi
    run_unit "$GATE_UNIT" --setenv=GATE_UI="$ui" --setenv=AGNT_SNBX_NAME="$NAME" "$HOST_HOME/sudo-gate/agnt-snbx-sudo-gate"
    for _ in {1..50}; do
        [[ -d "$GATE_DIR/requests" && -d "$GATE_DIR/answers" ]] && return 0
        sleep 0.1
    done
    die "gate daemon did not create $GATE_DIR (journalctl --user -u $GATE_UNIT)"
}

# Profile display: Weston and a separate pipewire-pulse on the host (section 6).
DISPLAY_DIR="$XDG_RUNTIME_DIR/agnt-snbx-display"
AUDIO_DIR="$XDG_RUNTIME_DIR/agnt-snbx-audio"
start_display() {
    mkdir -p "$DISPLAY_DIR" "$AUDIO_DIR" && chmod 700 "$DISPLAY_DIR" "$AUDIO_DIR"   # also if they exist
    # No --debug (debug/screenshot protocols), kiosk: clients fill the whole window.
    run_unit agnt-snbx-weston.service --setenv=XDG_RUNTIME_DIR="$DISPLAY_DIR" \
        /usr/bin/weston --backend=x11 --renderer=gl --shell=kiosk --socket=agnt-snbx-wayland \
        --width=1920 --height=1080 --no-config
    # A-1: separate pipewire-pulse, no modules, no recording.
    run_unit agnt-snbx-pulse.service --setenv=PULSE_RUNTIME_PATH="$AUDIO_DIR" \
        /usr/bin/pipewire-pulse -c "$HOST_HOME/pulse/pipewire-pulse-agnt-snbx.conf"
    for _ in {1..50}; do
        [[ -S "$DISPLAY_DIR/agnt-snbx-wayland" && -S "$AUDIO_DIR/native" ]] && return 0
        sleep 0.1
    done
    die "no Weston/audio sockets (journalctl --user -u agnt-snbx-weston -u agnt-snbx-pulse)"
}

# L-5/G-8: dev is stale if its gate directory bind points to a deleted directory
# (logout wiped $XDG_RUNTIME_DIR) or its netns belongs to a previous netguard.
gate_inode_mismatch() {
    local host_ino dev_ino
    host_ino=$(stat -c %i "$GATE_DIR/requests" 2>/dev/null) || return 0
    dev_ino=$(podman exec "$DEV" stat -c %i /run/sudo-gate/requests 2>/dev/null) || return 0
    [[ "$host_ino" != "$dev_ino" ]]
}
# L-5: under Podman a container another one depends on (netguard: dev/task join its user and
# network namespaces) cannot be recreated while the dependent exists, so `compose up` fails when
# netguard's config changed (e.g. HOST_IPS after a relogin). Stopped containers hold no state
# (volumes do): if the main container exists but is not running, remove the project's containers.
stopped() { podman container exists "$1" && ! podman inspect -f '{{.State.Running}}' "$1" | grep -qx true; }

dev_stale() {
    podman inspect -f '{{.State.Running}}' "$DEV" 2>/dev/null | grep -q true || return 1
    gate_inode_mismatch && return 0
    local ng mode
    ng=$(podman inspect -f '{{.Id}}' "$NETGUARD" 2>/dev/null)
    mode=$(podman inspect -f '{{.HostConfig.NetworkMode}}' "$DEV" 2>/dev/null)
    [[ "$mode" != "container:$ng" ]]
}

# Agents commit as the host user: copy ONLY user.name/user.email from the host global git
# config (no credential helpers, url rewrites etc. - same spirit as copyGitConfig=false).
sync_git_identity() {
    local c=${1:-$DEV} name email
    name=$(git config --global user.name || true)
    email=$(git config --global user.email || true)
    [[ -n "$name" ]] && podman exec -u dev "$c" git config --global user.name "$name"
    [[ -n "$email" ]] && podman exec -u dev "$c" git config --global user.email "$email"
    return 0
}

# T-8: agnt-snbx-base is built before compose (agnt-snbx-dev is FROM it; agnt-snbx-task uses it as is).
build_base() {
    podman build -q -f "$ROOT/container/Dockerfile.base" -t agnt-snbx-base:latest "$ROOT/container" >/dev/null \
        || die "agnt-snbx-base build failed (rerun: podman build -f container/Dockerfile.base -t agnt-snbx-base:latest container)"
}

prep_env() {
    [[ -f "$ENV_FILE" ]] || cp "$ROOT/.env.example" "$ENV_FILE"
    # Host IPv4 (S-6): all addresses except loopback.
    local host_ips
    host_ips=$(ip -4 -o addr show | awk '$2 != "lo" {split($4, a, "/"); print a[1]}' | sort -u | tr '\n' ' ')
    set_env HOST_IPS "\"${host_ips% }\""
}

cmd_up() {
    local profile=${1:-}
    prep_env
    [[ -n "$profile" ]] && set_env PROFILE "$profile"
    set_env GATE_DIR "$GATE_DIR"
    set_env DISPLAY_DIR "$DISPLAY_DIR"
    set_env AUDIO_DIR "$AUDIO_DIR"
    load_env
    case "${PROFILE:-headless}" in
        headless|display) ;;
        *) die "unknown profile '$PROFILE'" ;;
    esac
    set_env COMPOSE_FILE "$(compose_files)"
    start_gate
    [[ "$PROFILE" == display ]] && start_display
    build_base
    stopped "$DEV" && { echo "sandbox: dev is stopped - removing the stopped containers (volumes stay)"; compose down --remove-orphans; }
    compose up -d --build --remove-orphans
    sync_git_identity
    if dev_stale; then
        echo "sandbox: dev points to an old gate directory or netns - recreating dev"
        compose up -d --force-recreate --no-deps dev
    fi
}

cmd_down() {
    load_env
    compose down
    # The gate daemon stays (cheap, H-2); the Weston window and the audio instance go.
    systemctl --user stop agnt-snbx-weston.service agnt-snbx-pulse.service 2>/dev/null || true
}

# Stops the gate units of ALL sandboxes and the display units (M-12).
cmd_stop_host() {
    systemctl --user stop 'agnt-snbx-*-sudo-gate.service' agnt-snbx-weston.service agnt-snbx-pulse.service 2>/dev/null || true
}

# umask: podman exec uses 0000, the tmux server would inherit it.
# shell: tmux session `main` (survives closing the terminal); shell --plain: a plain bash.
cmd_shell() {
    case "${1:-}" in
        "") exec podman exec -it -u dev -w /work "$DEV" bash -c 'umask 022; exec tmux new -A -s main' ;;
        --plain) exec podman exec -it -u dev -w /work "$DEV" bash -c 'umask 022; exec bash -l' ;;
        *) die "usage: shell [--plain]" ;;
    esac
}

# Maintenance root login for the user from the host, bypassing the gate (N-2).
cmd_root() { exec podman exec -it -u 0 -w /root "$DEV" bash; }

# G-13: manual pause. The daemon does not unpause while the flag is set.
cmd_freeze() {
    touch "$GATE_DIR/frozen"
    [[ $(podman inspect -f '{{.State.Paused}}' "$DEV") == true ]] || podman pause "$DEV" >/dev/null
    echo "container paused (thaw to resume)"
}
cmd_thaw() {
    rm -f "$GATE_DIR/frozen" "$GATE_DIR/paused-by-gate"
    [[ $(podman inspect -f '{{.State.Paused}}' "$DEV") == true ]] && podman unpause "$DEV" >/dev/null
    echo "unpaused"
}

# Checks run inside the container as dev; the script is taken from the host
# and passed via stdin so the agent cannot substitute it.
cmd_check() {
    load_env
    local rc=0
    podman exec -i -u dev -e HOST_IPS="$HOST_IPS" -e HOST_PORTS="$(host_ports)" -e DNS_SERVER="$DNS_SERVER" -e CHECK_PROFILE=dev \
        -e PULSE_RAW_TEST="$(cat "$ROOT/container/pulse-raw-record.py")" "$DEV" \
        bash -s < "$ROOT/container/check-sandbox.sh" || rc=1
    podman exec -i -u 0 "$DEV" bash -s < "$ROOT/container/check-root.sh" || rc=1
    if [[ "${PROFILE:-headless}" == headless ]]; then
        echo "== Host: noVNC (profile headless, S-5)"
        curl -fsS -o /dev/null --max-time 5 "http://127.0.0.1:${VNC_WEB_PORT:-6080}/vnc.html" \
            && echo "  OK   noVNC: http://127.0.0.1:${VNC_WEB_PORT:-6080}/vnc.html" \
            || { echo "  FAIL noVNC does not respond on 127.0.0.1:${VNC_WEB_PORT:-6080}"; rc=1; }
    fi
    echo "== Host: gate (G-8)"
    if gate_inode_mismatch; then
        echo "  FAIL dev points to an orphaned gate directory: ./sandbox.sh up"; rc=1
    else
        echo "  OK   gate directory in dev = daemon directory on the host"
    fi
    systemctl --user is-active -q "$GATE_UNIT" && echo "  OK   gate daemon is running" \
        || { echo "  FAIL gate daemon is not running: ./sandbox.sh up"; rc=1; }
    check_install
    echo "== Host: sandbox VS Code (S-11)"
    local keys="$VSC_DIR/gnupg-empty/private-keys-v1.d"
    if [[ -d "$keys" && -n "$(ls -A "$keys")" ]]; then
        echo "  FAIL $VSC_DIR/gnupg-empty contains secret keys"; rc=1
    else
        echo "  OK   sandbox VS Code GNUPGHOME has no keys"
    fi
    local pid
    for pid in $(pgrep -f -- "--user-data-dir $VSC_DIR" || true); do
        if ! tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null | grep -qx "GNUPGHOME=$VSC_DIR/gnupg-empty"; then
            echo "  FAIL VS Code (pid $pid) was not started via sandbox.sh code: host gpg-agent is reachable"; rc=1
            break
        fi
    done
    return $rc
}

# N-3: TCP ports the host listens on beyond loopback (at most 10): they must be closed from the container.
host_ports() {
    ss -Htln 2>/dev/null | awk '{print $4}' | grep -vE '^(127\.|\[::1\]|\[::ffff:127\.)' \
        | sed 's/.*://' | sort -un | tr '\n' ' '
}

# --- Task container (P-6) -----------------------------------------------------
task_compose() { pcompose --project-directory "$ROOT" -f "$ROOT/compose.task.yaml" "$@"; }

cmd_task() {
    case "${1:-}" in
        up)
            prep_env; load_env
            build_base
            # Always (cached): a changed rules.sh must not leave the task with stale rules.
            # Via the dev compose, not podman build: same labels -> one image, no re-tagging
            # of agnt-snbx-netguard:latest back and forth between `up` and `task up`.
            NAME=${NAME:-x} compose build -q netguard     # NAME only for interpolation of compose.yaml
            stopped "$TASK" && { echo "sandbox: the task container is stopped - removing it (volumes stay)"; task_compose down --remove-orphans; }
            task_compose up -d
            sync_git_identity "$TASK"
            echo "agnt-snbx-task is up: ./sandbox.sh task shell; for agents on the host: sandbox-task help" ;;
        down)  task_compose down ;;
        shell) exec podman exec -it -u dev -w /work "$TASK" bash -c 'umask 022; exec tmux new -A -s task' ;;
        check)
            load_env
            local rc=0
            podman exec -i -u dev -e HOST_IPS="$HOST_IPS" -e HOST_PORTS="$(host_ports)" -e DNS_SERVER="$DNS_SERVER" -e CHECK_PROFILE=task \
                "$TASK" bash -s < "$ROOT/container/check-sandbox.sh" || rc=1
            podman exec -i -u 0 "$TASK" bash -s < "$ROOT/container/check-root.sh" || rc=1
            return $rc ;;
        reset)
            local all=${2:-} vols="agnt-snbx-task-work"
            [[ -z "$all" || "$all" == --all ]] || die "usage: task reset [--all]"
            [[ "$all" == --all ]] && vols+=" agnt-snbx-task-home (agent login in the task container)"
            read -r -p "Delete volume: $vols ? Type yes: " ans
            [[ "$ans" == yes ]] || die "cancelled"
            task_compose down
            podman volume rm agnt-snbx-task-work
            [[ "$all" == --all ]] && podman volume rm agnt-snbx-task-home
            echo "done; next: ./sandbox.sh task up" ;;
        *) die "usage: task {up|down|shell|check|reset [--all]}" ;;
    esac
}

case "${1:-}" in
    init|push|fetch|reset|code|up|down|shell|root|freeze|thaw|check|gate) need_name ;;
esac
case "${1:-}" in
    init)     shift; cmd_init "$@" ;;
    push)     shift; cmd_push "$@" ;;
    fetch)    shift; cmd_fetch "$@" ;;
    pull-files) shift; cmd_pull_files "$@" ;;
    put-files)  shift; cmd_put_files "$@" ;;
    task)     shift; cmd_task "$@" ;;
    reset)    shift; cmd_reset "$@" ;;
    code)     cmd_code ;;
    up)       shift; cmd_up "$@" ;;
    down)     cmd_down ;;
    stop-host) cmd_stop_host ;;
    shell)    shift; cmd_shell "$@" ;;
    root)     cmd_root ;;
    freeze)   cmd_freeze ;;
    thaw)     cmd_thaw ;;
    check)    cmd_check ;;
    gate)     shift; need_install; AGNT_SNBX_NAME=$NAME exec "$HOST_HOME/sudo-gate/agnt-snbx-sudo-gate" "${@:-list}" ;;
    *) echo "usage: $0 {up [headless|display]|down|stop-host|shell [--plain]|root|code|init [--env]|push [--env] [branch]|fetch [--env]|pull-files [--task] <path>|put-files [--task] [--force] <dir> [name]|task {up|down|shell|check|reset}|freeze|thaw|gate [list|show|allow|deny|stop|watch]|reset [--all]|check}" >&2; exit 2 ;;
esac
