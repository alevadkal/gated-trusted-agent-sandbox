#!/bin/bash
# agnt-snbx sandbox management (docs/requirements/checks.md, N-2).
set -euo pipefail

ROOT=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)   # the engine: compose files, container/, tools/
TASK=agnt-snbx-task
# M-2/H-1: host components of the engine that runs: the installed copy (~/.agnt-snbx, via the
# agnt-snbx link) or, run as ./sandbox.sh in the engine repo, that repo (tests, debugging).
HOST="$ROOT/host"
INSTALLED="$HOME/.agnt-snbx"
# M-2: images of the installed engine are :latest; any other engine (./sandbox.sh of a repo, tests)
# builds and runs :repo, so a checked-out agent branch never replaces the images of the sandboxes.
IMAGE_TAG=repo
[[ "$ROOT" == "$(readlink -f "$INSTALLED" 2>/dev/null)" ]] && IMAGE_TAG=latest
export IMAGE_TAG
# M-6: registry NAME -> link to the sandbox directory. Not in ~/.agnt-snbx: install.sh replaces it.
REG="$HOME/.config/agnt-snbx/sandboxes"

die() { echo "sandbox: $*" >&2; exit 1; }
# M-23: `help`, `--help`, `-h` print this to stdout (exit 0); no or an unknown subcommand: stderr, exit 2.
usage() {
    cat <<'USAGE'
usage: agnt-snbx SUBCOMMAND [args] [-C DIR]   (DIR: sandbox directory; default: found upwards from .)
  sandboxes:   new DIR --name NAME [--repo PATH] | list | rm [NAME]
  store watch: auth-watch status   (D-13c: the last events and the unit state)
  a sandbox:   up [headless|display] | down | shell [--plain] | code | check
               init | push [branch] | fetch | pull-files [--all] <path> | put-files [--force] <dir> [name]
               agent run [--model M] TOPIC TASK   (Claude Code in /work/trees/TOPIC, branch agent/TOPIC; D-7)
               freeze | thaw | reset [--all]
  engine-wide: task {up|down|shell|check|freeze|thaw|reset [--all]} | pull-files --task [--all] <path>
               put-files --task [--force] <dir> [name] | stop-host
  this text:   help | --help | -h
USAGE
}

# M-5: sandbox name. Every host-side name is derived from it; inside the container nothing changes.
NAME_RE='^[a-z][a-z0-9]{0,15}$'
RESERVED=" task env base netguard dev "
valid_name() { [[ "$1" =~ $NAME_RE && "$RESERVED" != *" $1 "* ]]; }
# REPO from the environment takes precedence over agnt-snbx.conf (handy for tests).
ENV_REPO=${REPO:-}

# M-4 (review 2026-12-06, S2/C4): agnt-snbx.conf is data, never code. One parser for every reader
# (need_name, list, check, compose.vars): each line is empty, a `# comment` or KEY=value; known
# keys only, each once; values from a fixed character set per key (no quotes, `$`, backslashes:
# compose --env-file then reads compose.vars the same way). A bad line stops with its number.
CONF_KEYS="NAME PROFILE AGENT REPO DNS_SERVER ALLOW_HOST PIDS_LIMIT RENDER_GID CLAUDE_AUTH"
TASK_KEYS="DNS_SERVER TASK_PIDS_LIMIT"
IP4='[0-9]{1,3}(\.[0-9]{1,3}){3}'
conf_hint() {
    case "$1" in
        NAME) echo "[a-z][a-z0-9]{0,15}, not one of:$RESERVED" ;;
        PROFILE) echo "headless or display" ;;
        AGENT) echo "claude or opencode" ;;
        CLAUDE_AUTH) echo "shared or none" ;;
        REPO) echo "an absolute path of [A-Za-z0-9_./+@-] (no spaces: use a symlink)" ;;
        DNS_SERVER) echo "an IPv4 address" ;;
        ALLOW_HOST) echo "ip:port, space separated" ;;
        *) echo "a number 1..999999999" ;;
    esac
}
conf_value_ok() {      # conf_value_ok KEY VALUE; empty = the default
    local v=$2
    [[ -z "$v" ]] && return 0
    case "$1" in
        NAME) valid_name "$v" ;;
        PROFILE) [[ "$v" == headless || "$v" == display ]] ;;
        AGENT) [[ "$v" == claude || "$v" == opencode ]] ;;
        CLAUDE_AUTH) [[ "$v" == shared || "$v" == none ]] ;;
        REPO) [[ "$v" =~ ^/[A-Za-z0-9_./+@-]*$ ]] ;;
        DNS_SERVER) [[ "$v" =~ ^$IP4$ ]] ;;
        ALLOW_HOST) [[ "$v" =~ ^$IP4:[0-9]{1,5}( $IP4:[0-9]{1,5})*$ ]] ;;
        *) [[ "$v" =~ ^[1-9][0-9]{0,8}$ ]] ;;    # 0 would mean "no limit" for compose
    esac
}
# read_conf FILE KEYS: sets the keys found in FILE (the others are unset); dies on anything else.
# Values are never printed (S6: no raw file text on the terminal).
read_conf() {
    local file=$1 keys=" $2 " line key val n=0 seen=" "
    for key in $2; do unset "$key"; done
    [[ -f "$file" && -r "$file" ]] || die "cannot read $file"
    while IFS= read -r line || [[ -n "$line" ]]; do
        n=$((n + 1))
        [[ "$line" =~ ^[[:space:]]*(#.*)?$ ]] && continue
        [[ "$line" =~ ^([A-Z_][A-Z0-9_]*)=(.*)$ ]] || die "$file:$n: not KEY=value (the file is data, not a script)"
        key=${BASH_REMATCH[1]} val=${BASH_REMATCH[2]}
        [[ "$val" == [\"\']* ]] && die "$file:$n: $key: no quotes, KEY=value as is (also for lists: ALLOW_HOST=1.2.3.4:80 5.6.7.8:443)"
        [[ "$key" == GAME_REPO ]] && die "$file:$n: the key GAME_REPO is now REPO (M-4), rename it"
        # noVNC removed (review 2 F1, 2026-12-06): an old line is ignored with a hint
        [[ "$key" == VNC_WEB_PORT ]] && { echo "$file:$n: VNC_WEB_PORT is no longer used (noVNC removed): delete the line" >&2; continue; }
        [[ "$keys" == *" $key "* ]] || die "$file:$n: unknown key $key (known:$keys)"
        [[ "$seen" != *" $key "* ]] || die "$file:$n: $key is set twice"
        conf_value_ok "$key" "$val" || die "$file:$n: bad value of $key: $(conf_hint "$key")"
        seen+="$key "
        printf -v "$key" '%s' "$val"
    done < "$file"
}

# M-4/M-7: the sandbox directory holds agnt-snbx.conf (the user's settings, KEY=value), compose.vars
# (generated by `up` for compose --env-file, never edited; not named .env: deny rules for .env*
# are kept for secrets) and sandbox-out/. Found by -C DIR (an option after the subcommand) or by
# walking up from the current directory.
ARGS=() SBX_ARG='' SBX_HOW=walk
if [[ "${1:-}" == -C ]]; then           # git order: agnt-snbx -C DIR SUBCOMMAND (C9)
    (( $# >= 2 )) && [[ -n "$2" ]] || die "-C needs a directory"
    SBX_ARG=$2; shift 2
fi
CMD=${1:-}; (( $# )) && shift
# M-23: help ignores every other argument (also -C without DIR) and needs no agnt-snbx.conf
case "$CMD" in help|--help|-h) usage; exit 0 ;; esac
while (( $# )); do
    if [[ "$1" == -C ]]; then
        (( $# >= 2 )) || die "-C needs a directory"
        [[ -z "$SBX_ARG" ]] || die "-C given twice"
        [[ -n "$2" ]] || die "-C needs a directory"
        SBX_ARG=$2; shift 2
    else
        ARGS+=("$1"); shift
    fi
done
set -- "${ARGS[@]}"
inside() { [[ "$1/" == "$2/"* ]]; }      # inside A B: directory A is B or below it
# M-3: a git repo is the engine repo if any of its refs ever had the gate daemon (any path or clone;
# also when the checked-out branch deleted it). in_engine DIR: DIR is in the running engine or in
# the work tree of an engine repo.
engine_repo() { [[ -n "$(git -C "$1" rev-list --all -1 -- host/sudo-gate/agnt-snbx-sudo-gate 2>/dev/null)" ]]; }
in_engine() {
    local top
    inside "$1" "$ROOT" && return 0
    top=$(git -C "$1" rev-parse --show-toplevel 2>/dev/null) && engine_repo "$top"
}

SBX='' CONF='' VARS='' NAME=''
find_sbx() {
    local d
    if [[ -n "$SBX_ARG" ]]; then
        d=$(cd "$SBX_ARG" 2>/dev/null && pwd -P) || die "-C $SBX_ARG: no such directory"
        [[ -f "$d/agnt-snbx.conf" ]] || die "$d has no agnt-snbx.conf (create a sandbox: agnt-snbx new DIR --name NAME)"
        SBX_HOW=arg
    else
        d=$(pwd -P)
        until [[ -f "$d/agnt-snbx.conf" ]]; do
            [[ "$d" != / ]] || die "no agnt-snbx.conf in $(pwd) or above: cd into a sandbox directory or add -C DIR; all sandboxes: agnt-snbx list; a new one: agnt-snbx new DIR --name NAME"
            d=$(dirname "$d")
        done
    fi
    in_engine "$d" && die "agnt-snbx.conf in the engine repo $d (old layout): create a sandbox directory outside it (agnt-snbx new DIR --name NAME) and remove $d/agnt-snbx.conf"
    SBX=$d CONF=$d/agnt-snbx.conf VARS=$d/compose.vars
}

# Set only for commands that work on one sandbox (need_name); engine-wide commands do not need it.
DEV='' NETGUARD='' VOL_WORK='' VOL_HOME='' REMOTE='' VSC_DIR=''
WESTON_UNIT='' PULSE_UNIT='' DISPLAY_DIR='' AUDIO_DIR='' PULSE_DIR=''
derive_names() {
    valid_name "$NAME" || die "bad sandbox name '$NAME': [a-z][a-z0-9]{0,15}, not one of:$RESERVED"
    DEV=agnt-snbx-$NAME-dev
    NETGUARD=agnt-snbx-$NAME-netguard
    VOL_WORK=agnt-snbx-$NAME-work
    VOL_HOME=agnt-snbx-$NAME-home
    REMOTE=sandbox-$NAME                  # git remote in the project repo (X-2/X-5)
    VSC_DIR="$HOME/.config/agnt-snbx-vscode/sandboxes/$NAME"
    # M-12: display host units per sandbox (own Weston window and pulse instance)
    WESTON_UNIT=agnt-snbx-$NAME-weston.service
    PULSE_UNIT=agnt-snbx-$NAME-pulse.service
    DISPLAY_DIR="$XDG_RUNTIME_DIR/agnt-snbx-$NAME-display"     # mounted ro: only the Weston socket
    AUDIO_DIR="$XDG_RUNTIME_DIR/agnt-snbx-$NAME-audio"         # mounted ro: only the pulse socket and pid
    PULSE_DIR="$XDG_RUNTIME_DIR/agnt-snbx-$NAME-pulse"         # host-only: the pulse config of this sandbox
    export NAME
}
need_name() {
    find_sbx
    read_conf "$CONF" "$CONF_KEYS"
    [[ -n "${NAME:-}" ]] || die "NAME (sandbox name) is not set in $CONF"
    derive_names
    check_reg
}

# M-6: one directory per name. Another existing directory with the same NAME is refused (it would
# take over the volumes and agent logins); a vanished one is re-pointed only after a confirmation.
# S2 (review 2026-12-06): a directory found by walking up is used only if it is registered under
# its NAME; registering or re-pointing needs -C DIR (or new): an agnt-snbx.conf in a cloned repo or
# an agent branch must not become a sandbox just because the user ran agnt-snbx below it.
check_reg() {
    local link=$REG/$NAME old ans
    if [[ -L "$link" ]]; then
        old=$(readlink "$link")
        [[ "$old" == "$SBX" ]] && return 0
    fi
    if [[ "$SBX_HOW" == walk ]]; then
        die "$CONF (found above $(pwd)) is not a registered sandbox directory (agnt-snbx list).
  If it is yours: agnt-snbx $CMD -C $SBX (registers it). Not yours (a cloned repo, an agent branch)? Leave it alone."
    fi
    if [[ -L "$link" ]]; then
        [[ -d "$old" ]] && die "sandbox '$NAME' belongs to $old, not to $SBX. Change NAME in $CONF, or remove the other sandbox: agnt-snbx rm $NAME (all sandboxes: agnt-snbx list)"
        echo "sandbox '$NAME' was registered to $old, which is gone; this directory: $SBX"
        echo "Re-pointing gives this directory the sandbox's volumes and agent logins."
        read -r -p "Re-point '$NAME' to $SBX? Type yes: " ans
        [[ "$ans" == yes ]] || die "cancelled"
    else
        echo "sandbox: registered '$NAME' -> $SBX"
    fi
    mkdir -p "$REG"
    ln -sfn "$SBX" "$link"
}

# Compose files per profile; the same value is written to COMPOSE_FILE (compose.vars) for manual runs.
compose_files() {
    local f="$ROOT/compose.yaml"
    [[ "${PROFILE:-headless}" == display ]] && f+=":$ROOT/compose.display.yaml"
    auth_shared && f+=":$ROOT/compose.auth.yaml"
    echo "$f"
}

# D-13b: one Claude login store for the dev container of every sandbox with AGENT=claude (F6:
# one sandbox = one agent, another provider's agent never gets the Claude token) and the task
# container. The host dir claude-auth/ (not store/) is mounted: the CLI keeps a lock store.lock
# next to the store. CLAUDE_CONFIG_DIR stays private per container (home volume). CLAUDE_AUTH=none
# in agnt-snbx.conf: the throwaway sandboxes of automated tests (no store, no shared login).
AUTH_DIR="$HOME/.local/share/agnt-snbx/claude-auth"
auth_shared() { [[ "${AGENT:-claude}" == claude && "${CLAUDE_AUTH:-shared}" == shared ]]; }
# D-13c: the store watcher (host user unit, installed by install.sh) must run while a container gets the store
AUTH_WATCH_UNIT=agnt-snbx-auth-watch.service
need_auth_watch() {
    systemctl --user is-active --quiet "$AUTH_WATCH_UNIT" \
        || die "the store watcher is not active ($AUTH_WATCH_UNIT): start it with systemctl --user start $AUTH_WATCH_UNIT (or run install.sh); status: agnt-snbx auth-watch status"
}
# ensure_auth: create what is missing (mode 700); refuse (and leave alone) a symlink, a
# non-directory or a path of another owner. Everything is checked before anything is created.
# F8: claude-auth/ is writable from every container that mounts it, so store/ may be swapped for
# a symlink at any moment: the checks and the mode change act on the directory opened with
# O_DIRECTORY|O_NOFOLLOW (fstat, fchmod), never on the path a second time; a swap seen meanwhile
# refuses.
AUTH_PY='import errno, os, stat, sys
auth = sys.argv[1]
parent, base = os.path.split(auth.rstrip("/"))
FL = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
def refuse(msg):
    print(msg)
    sys.exit(1)
def opendir(dfd, name, path):
    """Opened directory fd (no symlink followed), checked by fstat; None if it does not exist."""
    try:
        st = os.lstat(name, dir_fd=dfd)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(st.st_mode):
        refuse(path + " is a symlink: refusing to start (D-13b; it is not followed, changed or removed: inspect and remove it yourself)")
    if not stat.S_ISDIR(st.st_mode):
        refuse(path + " is not a directory: refusing to start (D-13b; it is not changed or removed: inspect and remove it yourself)")
    try:
        fd = os.open(name, FL, dir_fd=dfd)
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENOENT):
            refuse(path + " changed while being checked: refusing to start (D-13b)")
        refuse("cannot open " + path + ": " + e.strerror)
    fst = os.fstat(fd)
    if not stat.S_ISDIR(fst.st_mode):
        refuse(path + " changed while being checked: refusing to start (D-13b)")
    if fst.st_uid != os.getuid():
        refuse(path + " is not owned by you: refusing to start (D-13b; it is not changed or removed: inspect it)")
    return fd
def same(dfd, name, fd):
    """The name still names the opened directory (a swap seen meanwhile refuses)."""
    try:
        st = os.lstat(name, dir_fd=dfd)
    except OSError:
        return False
    fst = os.fstat(fd)
    return stat.S_ISDIR(st.st_mode) and (st.st_dev, st.st_ino) == (fst.st_dev, fst.st_ino)
try:
    pfd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
except OSError as e:
    refuse("cannot open " + parent + ": " + e.strerror)
# 1. check what exists, change nothing
afd = opendir(pfd, base, auth)
if afd is not None:
    sfd = opendir(afd, "store", auth + "/store")
    if sfd is not None:
        os.close(sfd)
    os.close(afd)
# 2. create what is missing, open (no symlink followed), check again, fchmod the opened dir
dfd = pfd
for name, path in ((base, auth), ("store", auth + "/store")):
    try:
        os.mkdir(name, 0o700, dir_fd=dfd)
    except FileExistsError:
        pass
    except OSError as e:
        refuse("cannot create " + path + ": " + e.strerror)
    fd = opendir(dfd, name, path)
    if fd is None:
        refuse(path + " changed while being created: refusing to start (D-13b)")
    try:
        os.fchmod(fd, 0o700)
    except OSError as e:
        refuse("cannot set mode 700 on " + path + ": " + e.strerror)
    if not same(dfd, name, fd):
        refuse(path + " changed while being checked: refusing to start (D-13b)")
    dfd = fd
'
ensure_auth() {
    local msg
    mkdir -p -- "$(dirname "$AUTH_DIR")" || die "cannot create $(dirname "$AUTH_DIR")"
    msg=$(python3 -I -c "$AUTH_PY" "$AUTH_DIR" 2>&1) || die "${msg:-cannot prepare $AUTH_DIR (D-13b)}"
}
# auth_id: "device inode" of the host store mount source (compared from inside by check).
auth_id() { stat -c '%d %i' -- "$AUTH_DIR" 2>/dev/null || echo "missing"; }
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
    pcompose --project-directory "$ROOT" --env-file "$VARS" "${args[@]}" "$@"
}

# set_conf KEY VALUE - write/update one key of the user's agnt-snbx.conf (`up display` sets PROFILE).
# The value is checked before anything is written (S8); no sed: a value is never a pattern (C4).
set_conf() {
    local key=$1 val=$2 line found=0
    conf_value_ok "$key" "$val" || die "bad value of $key: $(conf_hint "$key")"
    {
        while IFS= read -r line || [[ -n "$line" ]]; do
            if [[ "$line" == "$key="* ]]; then echo "$key=$val"; found=1; else printf '%s\n' "$line"; fi
        done < "$CONF"
        (( found )) || echo "$key=$val"
    } > "$CONF.tmp"
    cat "$CONF.tmp" > "$CONF"         # in place: keeps the mode and a symlinked conf
    rm -f -- "$CONF.tmp"
}

# Settings of the sandbox: read by need_name (read_conf); here the environment overrides and REPO.
load_env() {
    [[ -n "$ENV_REPO" ]] && REPO=$ENV_REPO
    PROFILE=${PROFILE:-headless}
    if [[ -n "${REPO:-}" ]]; then
        REPO=$(cd "$REPO" 2>/dev/null && pwd -P) || die "REPO in $CONF: no such directory"
        conf_value_ok REPO "$REPO" || die "REPO $(conf_hint REPO)"
        # M-4: agent branches of REPO must not be able to change this sandbox's settings.
        inside "$SBX" "$REPO" && die "sandbox directory $SBX is inside REPO $REPO (M-4): move the sandbox directory out of the repo"
    fi
    return 0
}

# --- Code exchange (section 3) ----------------------------------------------
# The project repo REPO (optional, agnt-snbx.conf) <-> /work/main in the container. Without REPO
# the sandbox exchanges files only (put-files/pull-files). The --env exchange is gone (M-3).
CDIR=/work/main SANDBOX_URL=''
select_repo() {
    load_env
    [[ -n "${REPO:-}" ]] || die "REPO (project repo on the host) is not set in $CONF; without a repo use put-files/pull-files"
    git -C "$REPO" rev-parse --git-dir >/dev/null 2>&1 || die "$REPO - not a git repo"
    SANDBOX_URL="ext::podman exec -i -u dev $DEV git %s $CDIR"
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

# X-9: init - empty repo in the container + first push.
cmd_init() {
    select_repo
    podman exec -u dev "$DEV" bash -c "
        set -e
        mkdir -p /work/trees
        if [[ ! -d $CDIR/.git ]]; then git init -q $CDIR; echo 'created $CDIR'
        else echo '$CDIR already exists'; fi"
    cmd_push "$@"
}

# X-4: push [branch] - host -> container, into refs/heads/host/<branch>.
cmd_push() {
    [[ "${1:-}" != -* ]] || die "usage: push [branch] (--env was removed, M-3)"
    select_repo
    ensure_remote
    local branch=${1:-$(git -C "$REPO" symbolic-ref --short HEAD)}
    [[ "$branch" =~ ^[A-Za-z0-9._/-]+$ ]] || die "odd branch name: $branch"
    # git refuses to update a checked-out branch: if host/<branch> is checked out, detach it.
    podman exec -u dev "$DEV" bash -c "
        [[ \$(git -C $CDIR symbolic-ref -q HEAD) != refs/heads/host/$branch ]] || git -C $CDIR switch -q --detach" 2>/dev/null || true
    ggit push --no-recurse-submodules "$REMOTE" "+refs/heads/$branch:refs/heads/host/$branch"
    echo "pushed: $branch -> host/$branch in $CDIR"
}

# X-5: fetch - container -> host, into refs/remotes/sandbox-NAME/*, except host/*.
# Review 2 F5 (user 2026-12-06): the whole fetch report is agent text (branch names, commit
# subjects, file paths), so it is not read automatically: `fetch` writes it to
# sandbox-out/fetch-<time>.txt (printable ASCII) and prints only what this script counted (branches,
# new commits, findings, HOST CODE) and the file name - the report is read in the review (the host
# agent: via sandbox-answer-reader). `fetch --print` shows it on the terminal (for the user).
F_BR=0 F_NEW=0 F_BAD=0 F_ERR=0 F_HOST=0 F_ENG=0 F_RC=0
fetch_report() {
    # architecture review 2026-12-06 (4): objects from the agent are checked (malformed trees,
    # `.git` entries, bad names) before they enter REPO
    ggit -c transfer.fsckObjects=true fetch --no-recurse-submodules --prune "$REMOTE" \
        "+refs/heads/*:refs/remotes/$REMOTE/*" '^refs/heads/host/*' 2>&1 || F_RC=$?
    (( F_RC == 0 )) || { echo "!! git fetch failed (exit $F_RC): nothing new was taken"; return 0; }
    git -C "$REPO" branch -r --list "$REMOTE/*" -v --no-abbrev | cut -c1-160
    # Hidden/deceptive characters in files the agents changed (Trojan Source etc.), and the
    # changed files host tools run or read as instructions (X-8); check-text.py --changes.
    local ref out rc eng=()
    engine_repo "$REPO" && { eng=(--engine); F_ENG=1; }     # M-3, architecture review 2026-12-06 item 1
    for ref in $(git -C "$REPO" for-each-ref --format='%(refname)' "refs/remotes/$REMOTE/"); do
        F_BR=$((F_BR + 1))
        # new = commits not yet in any local branch of REPO (otherwise nothing to review)
        [[ -n "$(git -C "$REPO" rev-list -1 "$ref" --not --branches)" ]] && F_NEW=$((F_NEW + 1))
        rc=0; out=$("$ROOT/tools/check-text.py" --repo "$REPO" "${eng[@]}" --changes "$ref" 2>&1) || rc=$?
        [[ "$out" == *"HOST CODE"* ]] && F_HOST=1
        (( rc == 1 )) && F_BAD=1
        (( rc > 1 )) && F_ERR=1
        [[ -n "$out" ]] && { echo "== ${ref#refs/remotes/}"; echo "$out"; }
    done
    return 0
}
fetch_summary() {      # only values counted here, never agent text
    (( F_RC == 0 )) || { echo "!! git fetch failed (exit $F_RC): nothing new was taken (the report says why)"; return; }
    echo "branches: $F_BR, with new commits: $F_NEW"
    (( F_NEW > 0 )) || echo "no new commits from the agents (all branches are already in REPO's local branches)"
    (( F_BAD == 0 )) || echo "!! findings (hidden/non-ASCII characters, binary or huge files) - inspect before merging"
    (( F_ERR == 0 )) || echo "!! the check did NOT run on some branches - do not merge them unchecked"
    (( F_NEW == 0 )) || echo "Accepted code runs on the host without a sandbox: review it before opening or building (X-8)"
    (( F_ENG == 0 || F_NEW == 0 )) || echo "!! engine repo: agent branches change the sandbox itself (Dockerfile, container scripts, netguard) - review with extra care"
    (( F_HOST == 0 )) || echo "!! HOST CODE: changed files run on the host or as root in a sandbox - read every line before merging and installing"
}
cmd_fetch() {
    local print=0 out
    case "${1:-}" in
        "") ;;
        --print) print=1 ;;
        *) die "usage: fetch [--print] (--env was removed, M-3)" ;;
    esac
    select_repo
    ensure_remote
    # the report goes to a file first (no pipeline: the counters stay in this shell)
    mkdir -p "$SBX/sandbox-out"
    out=$SBX/sandbox-out/fetch-$(date +%Y%m%d-%H%M%S).txt
    fetch_report > "$out.raw" 2>&1
    head -c 1000000 "$out.raw" | LC_ALL=C tr -c '\n -~' '?' > "$out"     # S6: printable ASCII only
    rm -f -- "$out.raw"
    if (( print )); then
        cat -- "$out"
        fetch_summary
    else
        fetch_summary
        echo "report (agent text: branch names, commit subjects, paths; read it in the review): $out"
    fi
    return "$F_RC"
}

# D-7: agent run [--model M] TOPIC TASK - the host agent (or you) gives TASK to the sandbox's agent (AGENT in
# agnt-snbx.conf: claude, default, or opencode; D-12). It works in the worktree /work/trees/TOPIC on
# branch agent/TOPIC (new: from host/<REPO's current branch>; existing: claude continues the
# conversation with -c, opencode starts a new session). TASK goes as one argv word, never
# through a shell. The agent's answer is untrusted: it goes to a file in sandbox-out/ (printable
# ASCII), the terminal gets only the exit code, the file name and the number of commits; the
# code comes back only as a branch via fetch. Fixed container and user (dev), so the host
# agent's hook may allow exactly this command (H-5), never a bare `podman exec`.
# --model M (user 2026-12-06): `claude --model M` for small tasks on a cheaper model; M is an alias
# (sonnet, haiku, opus) or a full id, checked strictly; claude only (opencode names models differently).
# shellcheck disable=SC2016  # expanded by bash in the container, from its arguments
AGENT_SCRIPT='set -eu
work=$1 agent=$2 topic=$3 base=$4 task=$5 model=${6:-}
export AGNT_SNBX_RUN=$7    # D-7b: every process of the run inherits it; REAP_SCRIPT finds them by it
main=$work/main tree=$work/trees/$topic
mkdir -p "$work/trees"
exec 9>"$work/trees/.$topic.lock"
flock -n 9 || { echo "an agent is already running on $topic" >&2; exit 2; }
cont=-c
if [ ! -d "$tree" ]; then
    cont=
    if git -C "$main" rev-parse -q --verify "refs/heads/agent/$topic" >/dev/null; then
        git -C "$main" worktree add -q "$tree" "agent/$topic" >&2
    else
        git -C "$main" worktree add -q -b "agent/$topic" "$tree" "$base" >&2
    fi
fi
cd "$tree"
pre="You work in $tree on branch agent/$topic (sandbox; the host takes the result only as this branch). Commit your work there; do not switch branches, do not push. End with a short plain-text report: what was done, which tests ran, open questions. If blocked, write STOP: and the reason."
msg="$pre

Task: $task"
case $agent in
    claude) claude ${model:+--model "$model"} $cont -p "$msg" ;;
    opencode) [ -z "$model" ] || { echo "--model: claude only" >&2; exit 2; }
        opencode run --auto "$msg" ;;    # a new session per run: its -c is not per topic
    *) echo "unknown agent $agent" >&2; exit 2 ;;
esac
echo
echo "commits: $(git rev-list --count "$base..agent/$topic")"'
# D-7b: after a run (done, failed or interrupted) stop every process of the container user whose
# environment holds the run's marker AGNT_SNBX_RUN=$1 (own session or process group included):
# TERM, then KILL after 5 s. Prints how many there were. The marker is an argument here, not in
# this script's environment, so the reaper is not its own target. Known issue, deferred: a process
# that clears its environment escapes; the top bash of AGENT_SCRIPT exports the marker only to its
# children (it ends by itself when they are gone).
# shellcheck disable=SC2016  # expanded by bash in the container, from its arguments
REAP_SCRIPT='m=AGNT_SNBX_RUN=$1 seen=" "
pids() { grep -lxzF "$m" /proc/[0-9]*/environ 2>/dev/null | cut -d/ -f3; }
left=$(pids)
for sig in TERM KILL; do
    for _ in $(seq 50); do
        [ -n "$left" ] || break
        for p in $left; do case $seen in *" $p "*) ;; *) seen="$seen$p " ;; esac; done
        kill -"$sig" $left 2>/dev/null || true
        sleep 0.1
        left=$(pids)
    done
done
set -- $seen
echo $#'
agent_reap() {    # agent_reap TOPIC RUN: D-7b, stop what the run left in the container
    local n
    n=$(podman exec -i -u dev -w /work "$DEV" bash -c "$REAP_SCRIPT" reap "$2" </dev/null 2>/dev/null) || true
    if [[ ! "$n" =~ ^[0-9]{1,6}$ ]]; then
        echo "agent $1: could not check for leftover processes (marker AGNT_SNBX_RUN=$2)" >&2
    elif [[ "$n" != 0 ]]; then
        echo "agent $1: stopped $n leftover process(es)"
    fi
}
cmd_agent() {
    local usage="usage: agent run [--model M] TOPIC TASK (M: e.g. sonnet, haiku, claude-sonnet-5-5; TOPIC: [a-z0-9-], TASK: one argument)"
    [[ "${1:-}" == run ]] || die "$usage"
    shift
    local model=
    if [[ "${1:-}" == --model ]]; then
        [[ $# -ge 2 ]] || die "$usage"
        model=$2
        shift 2
        [[ "$model" =~ ^[a-z0-9][a-z0-9.-]{0,63}$ ]] \
            || die "--model: a-z, 0-9, . and -, up to 64 characters (an alias like sonnet, haiku, opus or a full id like claude-sonnet-5-5)"
    fi
    [[ $# -eq 2 && -n "$2" ]] || die "$usage"
    local topic=$1 task=$2 base out rc run
    [[ "$topic" =~ ^[a-z0-9][a-z0-9-]{0,39}$ ]] || die "TOPIC: a-z, 0-9 and -, up to 40 characters"
    select_repo
    [[ -z "$model" || "${AGENT:-claude}" == claude ]] \
        || die "--model works only with AGENT=claude (this sandbox: AGENT=$AGENT); run without --model"
    running "$DEV" || die "$DEV is not running: agnt-snbx up"
    base=host/$(git -C "$REPO" symbolic-ref --short HEAD) || die "REPO $REPO: no current branch"
    # preconditions checked here, so their messages are ours (the agent's output goes to a file)
    podman exec -u dev "$DEV" test -d /work/main/.git || die "no /work/main in $DEV: agnt-snbx init"
    podman exec -u dev "$DEV" git -C /work/main rev-parse -q --verify "refs/heads/$base" >/dev/null \
        || die "no branch $base in /work/main: agnt-snbx push"
    out=$SBX/sandbox-out/agent-$topic-$(date +%Y%m%d-%H%M%S).txt
    mkdir -p "$SBX/sandbox-out"
    echo "agent $topic: ${AGENT:-claude}${model:+ (model $model)} in $DEV (base $base) ..."
    rc=0
    run=$topic-$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')
    trap 'agent_reap "$topic" "$run"; exit 130' INT TERM HUP    # Ctrl-C: the container side goes on
    podman exec -i -u dev -w /work "$DEV" bash -c "$AGENT_SCRIPT" agent /work "${AGENT:-claude}" "$topic" "$base" "$task" "$model" "$run" </dev/null 2>&1 \
        | head -c 1000000 | LC_ALL=C tr -c '\n -~' '?' > "$out" || rc=$?
    agent_reap "$topic" "$run"
    trap - INT TERM HUP
    # the last line is ours (commits: N); everything else is the agent's text
    local commits
    commits=$(tail -1 "$out" | sed -n 's/^commits: \([0-9]\{1,6\}\)$/\1/p')
    echo "agent $topic: exit $rc, commits ${commits:-?}; its answer (untrusted, read via a review without tools): $out"
    echo "next: agnt-snbx fetch, then review sandbox-$NAME/agent/$topic"
    return $rc
}

# Target container of put-files/pull-files: the sandbox's dev, or agnt-snbx-task with --task (P-6).
running() { podman inspect -f '{{.State.Running}}' "$1" 2>/dev/null | grep -q true; }
TARGET=
select_target() {         # sets TARGET; returns 0 if --task was consumed
    if [[ "${1:-}" == --task ]]; then TARGET=$TASK; else need_name; TARGET=$DEV; fi
    running "$TARGET" || die "$TARGET is not running"
    [[ "${1:-}" == --task ]]
}

# X-6: pull-files [--task] [--all] <path> - files outside git into DIR/sandbox-out/ (--task:
# ./sandbox-out/), no symlinks, no setuid, no exec bits; without --all not what host tools run or
# read as instructions (host/task/pull-exclude, the list of `sandbox-task pull`; review S1).
cmd_pull_files() {
    select_target "${1:-}" && shift
    local all='' pat comp excl=() comps
    [[ "${1:-}" == --all ]] && { all=1; shift; }
    local path=${1:-}
    [[ -n "$path" && $# -eq 1 ]] || die "usage: pull-files [--task] [--all] <path inside /work>"
    while [[ "$path" == */ ]]; do path=${path%/}; done   # foo/ would copy the contents into sandbox-out/
    [[ "$path" =~ ^[A-Za-z0-9._/@+-]+$ ]] || die "invalid characters in path"
    [[ "$path" != /* && "/$path/" != */../* ]] || die "path must be relative and without .."
    if [[ -z "$all" ]]; then
        IFS=/ read -ra comps <<< "$path"
        while IFS= read -r pat; do
            pat=${pat//[[:space:]]/}       # like sandbox-task: no blanks, no CR
            [[ -z "$pat" || "$pat" == '#'* ]] && continue
            excl+=("--exclude=$pat")
            for comp in "${comps[@]}"; do
                # shellcheck disable=SC2053   # pattern match intended
                [[ "$comp" == $pat ]] && die "$path: excluded by default (host/task/pull-exclude: $pat); --all to copy anyway"
            done
        done < "$ROOT/host/task/pull-exclude"
    fi
    local out=$PWD/sandbox-out          # --task: like sandbox-task pull
    [[ -n "$SBX" ]] && out=$SBX/sandbox-out
    [[ -L "$out" || ( -e "$out" && ! -d "$out" ) ]] && die "$out is a symlink or not a directory"
    mkdir -p "$out"
    rsync -rtp --no-links --chmod=ug-s,go-w,Fa-x --blocking-io --rsh="podman exec -i -u dev" \
        "${excl[@]}" "$TARGET:/work/$path" "$out/"
    echo "copied from $TARGET to $out/$(basename "$path") (untrusted data; files without the exec bit)"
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
    if podman inspect "$DEV" >/dev/null 2>&1 && [[ -n "${REPO:-}" ]]; then
        echo "== fetching commits from the container before reset"
        cmd_fetch
    else
        echo "!! no fetch (container not running or no REPO): commits in /work will be lost"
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
    echo "done; next: agnt-snbx up && agnt-snbx init"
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
    [[ -x "$HOST/task/task-hook" ]] || die "no host components in $HOST: ./install.sh in the engine repo"
}
# M-2/H-1: which engine runs; WARN (not FAIL) when the installed copy differs from its source repo.
# tree_sum DIR < NUL list of paths: mode and sha256 of the regular files among them (review: files
# left in the copy and exec bits count too)
tree_sum() {
    (cd "$1" && sort -z | while IFS= read -r -d '' f; do [[ -f "$f" && ! -L "$f" ]] && printf '%s\0' "$f"; done \
        | xargs -0 -r sh -c 'stat -c "%a %n" "$@"; sha256sum "$@"' sh)
}
check_install() {
    echo "== Engine (M-2)"
    local src
    if [[ "$ROOT" != "$(readlink -f "$INSTALLED" 2>/dev/null)" ]]; then
        echo "  INFO running the engine from $ROOT, not the installed $INSTALLED"
    elif [[ -L "$INSTALLED" ]]; then
        echo "  WARN $INSTALLED is a link to the repo $ROOT (old --link install: a checked-out branch runs on the host): ./install.sh"
    elif ! src=$(head -1 "$ROOT/.agnt-snbx-source" 2>/dev/null) || ! git -C "$src" rev-parse --git-dir >/dev/null 2>&1; then
        echo "  WARN installed engine: source repo unknown or gone (${src:-?}): ./install.sh in the engine repo"
    elif [[ "$(git -C "$src" ls-files -z | tree_sum "$src")" \
            == "$(cd "$ROOT" && find . -type f ! -path ./.agnt-snbx-source -printf '%P\0' | tree_sum "$ROOT")" ]]; then
        echo "  OK   installed engine matches $src ($(tail -1 "$ROOT/.agnt-snbx-source"))"
    else
        echo "  WARN installed engine differs from $src: ./install.sh there (after review), then agnt-snbx up"
    fi
    echo "  INFO images: agnt-snbx-*:$IMAGE_TAG"
}

# H-2: host services run from the engine's host/ (installed: ~/.agnt-snbx/host) as transient systemd --user units (no package,
# no unit files). Started on first use, they live until logout or `sandbox.sh stop-host`.
# run_unit UNIT CMD... - start UNIT unless it is already active.
run_unit() {
    local unit=$1; shift
    systemctl --user is-active -q "$unit" && return 0
    systemctl --user reset-failed "$unit" 2>/dev/null || true
    systemd-run --user -q --collect --unit="$unit" -p Restart=on-failure -p RestartSec=2 "$@" \
        || die "cannot start $unit"
}
# Profile display: Weston and a separate pipewire-pulse on the host (section 6), per sandbox (M-12).
start_display() {
    mkdir -p "$DISPLAY_DIR" "$AUDIO_DIR" "$PULSE_DIR" && chmod 700 "$DISPLAY_DIR" "$AUDIO_DIR" "$PULSE_DIR"   # also if they exist
    # A-1: own D-Bus name per sandbox (a second instance with a taken name does not start);
    # same file name as the installed config (its drop-in directories stay the checked ones)
    sed 's/^\( *server\.dbus-name = "org\.pulseaudio\.Server\.agnt-snbx\)"/\1.'"$NAME"'"/' \
        "$HOST/pulse/pipewire-pulse-agnt-snbx.conf" >"$PULSE_DIR/pipewire-pulse-agnt-snbx.conf.tmp"
    grep -q "^ *server.dbus-name = \"org.pulseaudio.Server.agnt-snbx.$NAME\"" "$PULSE_DIR/pipewire-pulse-agnt-snbx.conf.tmp" \
        || die "cannot set the pulse D-Bus name in $PULSE_DIR (host/pulse/pipewire-pulse-agnt-snbx.conf changed?)"
    mv "$PULSE_DIR/pipewire-pulse-agnt-snbx.conf.tmp" "$PULSE_DIR/pipewire-pulse-agnt-snbx.conf"
    # No --debug (debug/screenshot protocols), kiosk: clients fill the whole window.
    # only Weston gets the host X display (review 2 F15: not pulse)
    run_unit "$WESTON_UNIT" --setenv=XDG_RUNTIME_DIR="$DISPLAY_DIR" \
        --setenv=DISPLAY="${DISPLAY:-}" --setenv=XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}" \
        /usr/bin/weston --backend=x11 --renderer=gl --shell=kiosk --socket=agnt-snbx-wayland \
        --width=1920 --height=1080 --no-config
    # A-1: separate pipewire-pulse, no modules, no recording.
    run_unit "$PULSE_UNIT" --setenv=PULSE_RUNTIME_PATH="$AUDIO_DIR" \
        /usr/bin/pipewire-pulse -c "$PULSE_DIR/pipewire-pulse-agnt-snbx.conf"
    for _ in {1..50}; do
        [[ -S "$DISPLAY_DIR/agnt-snbx-wayland" && -S "$AUDIO_DIR/native" ]] && return 0
        sleep 0.1
    done
    die "no Weston/audio sockets (journalctl --user -u $WESTON_UNIT -u $PULSE_UNIT)"
}
stop_display() { systemctl --user stop "$WESTON_UNIT" "$PULSE_UNIT" 2>/dev/null || true; }

# L-5: under Podman a container another one depends on (netguard: dev/task join its user and
# network namespaces) cannot be recreated while the dependent exists, so `compose up` fails when
# netguard's config changed (e.g. HOST_IPS after a relogin). Stopped containers hold no state
# (volumes do): if the main container exists but is not running, remove the project's containers.
stopped() { podman container exists "$1" && ! podman inspect -f '{{.State.Running}}' "$1" | grep -qx true; }

# L-5: dev is stale if its netns belongs to a previous netguard.
dev_stale() {
    podman inspect -f '{{.State.Running}}' "$DEV" 2>/dev/null | grep -q true || return 1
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
    podman build -q -f "$ROOT/container/Dockerfile.base" -t "agnt-snbx-base:$IMAGE_TAG" "$ROOT/container" >/dev/null \
        || die "agnt-snbx-base build failed (rerun: podman build -f container/Dockerfile.base -t agnt-snbx-base:$IMAGE_TAG container)"
}

# write_vars: compose.vars = the user's keys + generated ones; rewritten on every up.
# Host IPv4 (S-6): all addresses except loopback, space-separated.
host_ips() { ip -4 -o addr show | awk '$2 != "lo" {split($4, a, "/"); print a[1]}' | sort -u | paste -sd' '; }
write_vars() {
    {
        echo "# GENERATED by sandbox.sh from agnt-snbx.conf - do not edit"
        local k
        for k in $CONF_KEYS; do     # checked by read_conf: no quotes, `$` or backslashes
            [[ "$k" != NAME && -n "${!k:-}" ]] && echo "$k=\"${!k}\""
        done
        echo "NAME=$NAME"
        echo "HOST_IPS=\"$(host_ips)\""
        echo "DISPLAY_DIR=$DISPLAY_DIR"
        echo "AUDIO_DIR=$AUDIO_DIR"
        echo "AUTH_DIR=$AUTH_DIR"
        echo "COMPOSE_FILE=$(compose_files)"
    } > "$VARS.tmp" && mv "$VARS.tmp" "$VARS"
}

# M-14: what `check` must find closed from inside: other running sandboxes' netguard addresses
# (their network namespace: agent servers listen there). No sandbox publishes host ports (S-5).
OTHER_IPS=''
other_sandboxes() {
    local link n ips
    for link in "$REG"/*; do
        [[ -L "$link" ]] || continue
        n=${link##*/}
        [[ "$n" == "$NAME" ]] && continue
        OTHER_IPS+=" $(podman inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "agnt-snbx-$n-netguard" 2>/dev/null || true)"
    done
    read -ra ips <<< "$OTHER_IPS"; OTHER_IPS="${ips[*]}"     # one space between
}

cmd_up() {
    local profile=${1:-}
    frozen && die "sandbox $NAME is frozen (agnt-snbx freeze): $DEV stays paused while the cause is investigated; lift it with: agnt-snbx thaw"
    # C7/S8: everything is checked before agnt-snbx.conf or compose.vars is written
    if [[ -n "$profile" ]]; then
        conf_value_ok PROFILE "$profile" || die "unknown profile (headless or display)"
        PROFILE=$profile
    fi
    load_env
    auth_shared && { need_auth_watch; ensure_auth; }
    [[ -n "$profile" ]] && set_conf PROFILE "$profile"
    write_vars
    # M-12: own units; leaving display (up headless) closes this sandbox's window
    [[ "$PROFILE" == display ]] || stop_display
    need_install
    [[ "$PROFILE" == display ]] && start_display
    build_base
    stopped "$DEV" && { echo "sandbox: dev is stopped - removing the stopped containers (volumes stay)"; compose down --remove-orphans; }
    # netguard owns dev's network namespace: when its config changed (e.g. the published port went
    # away, 2026-12-06), compose must recreate it, which podman refuses while dev depends on it.
    # Then the containers are removed (compose down: volumes stay - /work, logins; removing only dev
    # is not enough, compose has already renamed the old netguard, live 2026-12-06) and up retried once.
    if ! compose up -d --build --remove-orphans; then
        # also a renamed leftover "<id>_agnt-snbx-NAME-netguard" of an earlier failed recreate
        podman ps -a --format '{{.Names}}' | grep -qE "(^|_)agnt-snbx-$NAME-(dev|netguard)\$" || die "compose up failed"
        echo "sandbox: compose up failed with containers of $NAME present - removing them (volumes stay) and retrying once"
        compose down --remove-orphans
        compose up -d --build --remove-orphans || die "compose up failed"
    fi
    sync_git_identity
    if dev_stale; then
        echo "sandbox: dev points to an old netns - recreating dev"
        compose up -d --force-recreate --no-deps dev
    fi
}

cmd_down() {
    load_env
    compose down
    # This sandbox's Weston window and audio instance go.
    stop_display
}

# Stops the host units of ALL sandboxes: Weston, pulse (M-12); the old shared names too.
cmd_stop_host() {
    systemctl --user stop 'agnt-snbx-*-weston.service' 'agnt-snbx-*-pulse.service' \
        agnt-snbx-weston.service agnt-snbx-pulse.service 2>/dev/null || true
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

# G-0d: no root command. No engine command runs an agent-chosen or user-typed command as root
# in a container; `root` and `task root` are unknown subcommands. A package that is needed goes
# into the image recipe (T-9 top layer) and `up` rebuilds.

# G-13 (kept by G-0 without the gate daemon): emergency pause. freeze sets a host flag (survives a
# reboot) and pauses dev; only thaw lifts the pause and clears the flag; up refuses while it is
# set, check reports it. The task container's flag would be "task" (task is a
# reserved sandbox name).
FROZEN_DIR="$HOME/.local/state/agnt-snbx/frozen"
frozen() { [[ -e "$FROZEN_DIR/$NAME" ]]; }
cmd_freeze() {
    mkdir -p "$FROZEN_DIR"
    touch "$FROZEN_DIR/$NAME"
    [[ $(podman inspect -f '{{.State.Paused}}' "$DEV") == true ]] || podman pause "$DEV" >/dev/null
    echo "sandbox $NAME frozen: $DEV paused (it stays paused until: agnt-snbx thaw)"
}
cmd_thaw() {
    rm -f -- "$FROZEN_DIR/$NAME"
    [[ $(podman inspect -f '{{.State.Paused}}' "$DEV" 2>/dev/null) == true ]] && podman unpause "$DEV" >/dev/null
    echo "sandbox $NAME thawed: $DEV unpaused"
}

# Checks run inside the container as dev; the script is taken from the host
# and passed via stdin so the agent cannot substitute it.
cmd_check() {
    load_env
    other_sandboxes
    local rc=0
    if frozen; then
        # G-13: the containers are not touched while frozen (nothing run in them, no unpause)
        echo "== Sandbox $NAME (G-13)"
        echo "  FAIL frozen (agnt-snbx freeze): $DEV stays paused while the cause is investigated; lift it with: agnt-snbx thaw"
        rc=1
    else
        podman exec -i -u dev -e HOST_IPS="$(host_ips)" -e HOST_PORTS="$(host_ports)" -e DNS_SERVER="${DNS_SERVER:-192.168.0.1}" -e CHECK_PROFILE=dev \
            -e CHECK_NAME="$NAME" -e OTHER_IPS="$OTHER_IPS" \
            -e CHECK_AUTH="$(auth_shared && echo shared || echo none)" -e CHECK_AUTH_ID="$(auth_shared && auth_id || true)" \
            -e PULSE_RAW_TEST="$(cat "$ROOT/container/pulse-raw-record.py")" "$DEV" \
            bash -s < "$ROOT/container/check-sandbox.sh" || rc=1
        podman exec -i -u 0 "$DEV" bash -s < "$ROOT/container/check-root.sh" || rc=1
    fi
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
# The task container is engine-wide (M-15): its settings (DNS_SERVER, TASK_PIDS_LIMIT) come from the
# optional ~/.config/agnt-snbx/task.conf, the generated variables go to $XDG_RUNTIME_DIR.
TASK_CONF="$HOME/.config/agnt-snbx/task.conf"
TASK_VARS="${XDG_RUNTIME_DIR:-/nonexistent}/agnt-snbx-task.vars"
task_vars() {
    local k
    if [[ -f "$TASK_CONF" ]]; then read_conf "$TASK_CONF" "$TASK_KEYS"; else for k in $TASK_KEYS; do unset "$k"; done; fi
    DNS_SERVER=${DNS_SERVER:-192.168.0.1}
    {
        echo "# GENERATED by sandbox.sh from $TASK_CONF (optional) - do not edit"
        for k in $TASK_KEYS; do [[ -n "${!k:-}" ]] && echo "$k=\"${!k}\""; done
        echo "HOST_IPS=\"$(host_ips)\""
        echo "AUTH_DIR=$AUTH_DIR"
    } > "$TASK_VARS.tmp" && mv "$TASK_VARS.tmp" "$TASK_VARS"
}
task_compose() { task_vars; pcompose --project-directory "$ROOT" --env-file "$TASK_VARS" -f "$ROOT/compose.task.yaml" "$@"; }

task_pause() {
    if [[ $1 == freeze ]]; then
        mkdir -p "$FROZEN_DIR"
        touch "$FROZEN_DIR/task"
        local paused
        paused=$(podman inspect -f '{{.State.Paused}}' "$TASK" 2>/dev/null) || die "no container $TASK to pause (the flag is set; task thaw clears it)"
        [[ $paused == true ]] || podman pause "$TASK" >/dev/null
        echo "task container frozen: $TASK paused (it stays paused until: agnt-snbx task thaw)"
    else
        rm -f -- "$FROZEN_DIR/task"
        [[ $(podman inspect -f '{{.State.Paused}}' "$TASK" 2>/dev/null) == true ]] && podman unpause "$TASK" >/dev/null
        echo "task container thawed: $TASK unpaused"
    fi
    return 0
}

cmd_task() {
    case "${1:-}" in
        up)
            [[ -e "$FROZEN_DIR/task" ]] && die "$TASK is frozen (agnt-snbx task freeze): lift it with: agnt-snbx task thaw"
            ensure_auth          # D-13b: the task container always gets the shared store
            need_auth_watch      # D-13c
            task_vars
            build_base
            # Always (cached): a changed rules.sh must not leave the task with stale rules.
            # Via the dev compose, not podman build: same labels -> one image, no re-tagging
            # of agnt-snbx-netguard:$IMAGE_TAG back and forth between `up` and `task up`.
            # NAME only for the interpolation of compose.yaml (nothing named is created)
            NAME=x pcompose --project-directory "$ROOT" --env-file "$TASK_VARS" \
                -f "$ROOT/compose.yaml" build -q netguard
            stopped "$TASK" && { echo "sandbox: the task container is stopped - removing it (volumes stay)"; task_compose down --remove-orphans; }
            task_compose up -d
            sync_git_identity "$TASK"
            echo "agnt-snbx-task is up: agnt-snbx task shell; for agents on the host: sandbox-task help" ;;
        down)  task_compose down ;;
        shell) exec podman exec -it -u dev -w /work "$TASK" bash -c 'umask 022; exec tmux new -A -s task' ;;
        freeze | thaw)       # G-0b/G-13: the same pause as freeze/thaw of a sandbox (flag frozen/task)
            (( $# == 1 )) || die "usage: task freeze | task thaw (no arguments)"
            task_pause "$1" ;;
        check)
            if [[ -e "$FROZEN_DIR/task" ]]; then
                # G-13: nothing is run in the task container while frozen
                echo "== Task container (G-13)"
                echo "  FAIL frozen (agnt-snbx task freeze): $TASK stays paused while the cause is investigated; lift it with: agnt-snbx task thaw"
                return 1
            fi
            task_vars
            other_sandboxes
            local rc=0
            podman exec -i -u dev -e HOST_IPS="$(host_ips)" -e HOST_PORTS="$(host_ports)" -e DNS_SERVER="$DNS_SERVER" -e CHECK_PROFILE=task \
                -e OTHER_IPS="$OTHER_IPS" -e CHECK_AUTH=shared -e CHECK_AUTH_ID="$(auth_id)" \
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
            echo "done; next: agnt-snbx task up" ;;
        *) die "usage: task {up|down|shell|check|freeze|thaw|reset [--all]}" ;;
    esac
}

# --- Sandboxes: new, list, rm (M-4, M-6) -------------------------------------

# new_dirs PATH: 'mkdir -p PATH' is about to run; remember (in NEW_DIRS) every prefix of PATH that
# is missing now, resolved the way mkdir -p will create it (realpath -m; also covers '..').
new_dirs() {
    local rest=$1 p='' c r
    [[ "$rest" == /* ]] && p=/
    while [[ -n "$rest" ]]; do
        c=${rest%%/*}
        [[ "$rest" == */* ]] && rest=${rest#*/} || rest=''
        [[ -n "$c" ]] || continue
        p=${p:+${p%/}/}$c
        r=$(realpath -m -- "$p") || die "cannot resolve $p"
        [[ -e "$r" || -L "$r" ]] || NEW_DIRS+=("$r")
    done
}
# new_file PATH: 'new' is about to write PATH; remember it for new_undo if it does not exist yet.
new_file() { [[ -e "$1" || -L "$1" ]] || NEW_FILES+=("$1"); }
# new_undo (EXIT trap of cmd_new): remove what 'new' created, then exit non-zero.
new_undo() {
    local st=$? f i again=1
    trap '' INT TERM HUP
    trap - EXIT
    # the registry entry only if it is still the one 'new' wrote (re-point: the old target back)
    if [[ -n "$NEW_REG" && -L "$NEW_REG" && "$(readlink "$NEW_REG")" == "$SBX" && "$NEW_REG_OLD" != "$SBX" ]]; then
        if [[ -n "$NEW_REG_OLD" ]]; then ln -sfn -- "$NEW_REG_OLD" "$NEW_REG" || true; else rm -f -- "$NEW_REG" || true; fi
    fi
    for f in ${NEW_FILES[@]+"${NEW_FILES[@]}"}; do
        [[ -f "$f" && ! -L "$f" ]] && { rm -f -- "$f" || true; }
    done
    while (( again )); do   # deepest first; repeat while something was removed ('..' can reorder depths)
        again=0
        for (( i = ${#NEW_DIRS[@]} - 1; i >= 0; i-- )); do
            [[ -d "${NEW_DIRS[i]}" && ! -L "${NEW_DIRS[i]}" ]] && rmdir -- "${NEW_DIRS[i]}" 2>/dev/null && again=1
        done
    done
    (( st )) || st=1
    exit "$st"
}

# new DIR --name NAME [--repo PATH]: the sandbox directory with agnt-snbx.conf, .gitignore,
# sandbox-out/; registered under NAME. The directory may be kept in git by the user.
cmd_new() {
    local dir='' repo='' usage="usage: new DIR --name NAME [--repo PATH]"
    NAME=''
    while (( $# )); do
        case "$1" in
            --name|--repo) (( $# >= 2 )) || die "$usage"
                [[ "$1" == --name ]] && NAME=$2 || repo=$2; shift 2 ;;
            -*) die "$usage" ;;
            *) [[ -z "$dir" ]] || die "$usage"; dir=$1; shift ;;
        esac
    done
    [[ -n "$dir" && -n "$NAME" ]] || die "$usage"
    derive_names
    if [[ -L "$REG/$NAME" ]]; then
        die "sandbox '$NAME' already exists: $(readlink "$REG/$NAME"). Pick another name, or remove it first: agnt-snbx rm $NAME (all sandboxes: agnt-snbx list)"
    fi
    local v
    if [[ -e "$dir" ]]; then
        [[ -d "$dir" && -z "$(ls -A "$dir")" ]] || die "$dir exists and is not an empty directory"
    fi
    # M-4c: volumes of an earlier sandbox with this NAME would be reused silently (old logins, files)
    for v in "$VOL_WORK" "$VOL_HOME"; do
        if podman volume exists "$v" 2>/dev/null; then
            die "podman volume $v of an earlier sandbox '$NAME' still exists. Pick another name, or remove the leftovers: podman volume ls; podman volume rm $VOL_WORK $VOL_HOME (or agnt-snbx rm $NAME if it is registered)"
        fi
    done
    if [[ -n "$repo" ]]; then
        repo=$(cd "$repo" 2>/dev/null && pwd -P) && git -C "$repo" rev-parse --git-dir >/dev/null 2>&1 \
            || die "--repo: not a git repo"
        conf_value_ok REPO "$repo" || die "--repo: $(conf_hint REPO)"
    fi
    # M-4c/M-4e: whenever 'new' stops without success after this point -- a refusal, an error
    # (set -e) or SIGINT/SIGTERM/SIGHUP -- the EXIT trap (new_undo) removes exactly what 'new'
    # created: the files it wrote, the registry entry it wrote, sandbox-out, DIR if it did not exist
    # before, and the missing parents of DIR that 'mkdir -p' created (directories only if empty,
    # deepest first). Nothing that existed before, nor a registry entry made by someone else.
    NEW_DIRS=() NEW_FILES=() NEW_REG='' NEW_REG_OLD=''
    new_dirs "$dir/sandbox-out"
    trap new_undo EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
    mkdir -p "$dir/sandbox-out" || die "cannot create $dir/sandbox-out"
    SBX=$(cd "$dir" && pwd -P)
    in_engine "$SBX" && die "the sandbox directory must be outside the engine (repo or installed copy)"
    if [[ -n "$repo" ]]; then
        inside "$SBX" "$repo" && die "the sandbox directory must be outside REPO $repo (M-4)"
    fi
    CONF=$SBX/agnt-snbx.conf
    new_file "$CONF"; new_file "$CONF.tmp"
    cp "$ROOT/agnt-snbx.conf.example" "$CONF" || die "cannot copy $ROOT/agnt-snbx.conf.example to $CONF"
    set_conf NAME "$NAME"
    set_conf REPO "$repo"
    new_file "$SBX/.gitignore"
    printf '# generated by agnt-snbx\ncompose.vars\nsandbox-out/\n' > "$SBX/.gitignore"
    SBX_HOW=arg
    NEW_REG=$REG/$NAME
    [[ -L "$NEW_REG" ]] && NEW_REG_OLD=$(readlink "$NEW_REG")
    new_dirs "$REG"      # check_reg creates the registry directory if it is missing
    check_reg
    trap - EXIT INT TERM HUP
    echo "created $SBX (settings: agnt-snbx.conf); next: cd $SBX && agnt-snbx up"
}

# list: registered sandboxes with the state of their dev container.
cmd_auth_watch() {
    [[ "${1:-}" == status && $# -eq 1 ]] || die "usage: auth-watch status"
    local log="$HOME/.local/state/agnt-snbx/auth-watch.log"
    if [[ -f "$log" ]]; then
        echo "last events (newest last; time, reason, name, frozen, failed):"
        tail -n 20 -- "$log" | LC_ALL=C tr -c '\n -~' '?'
    else
        echo "no events logged"
    fi
    if systemctl --user is-active --quiet "$AUTH_WATCH_UNIT"; then echo "watcher unit: active"
    else echo "watcher unit: inactive ($AUTH_WATCH_UNIT)"; fi
    echo "resume after a freeze: agnt-snbx thaw (each sandbox), agnt-snbx task thaw"
}

cmd_list() {
    local link n d st
    printf '%-16s %-10s %s\n' NAME STATE DIRECTORY
    for link in "$REG"/*; do
        [[ -L "$link" ]] || continue
        n=${link##*/} d=$(readlink "$link")
        st=$(podman inspect -f '{{.State.Status}}' "agnt-snbx-$n-dev" 2>/dev/null) || st=none
        [[ -d "$d" ]] || d="$d (missing)"
        [[ -e "$FROZEN_DIR/$n" ]] && st+=" frozen"
        printf '%-16s %-10s %s\n' "$n" "$st" "$d"
    done
}

# rm [NAME]: containers, volumes, network, freeze flag, VS Code profile, registry entry; not the directory.
cmd_rm() {
    local dir='(not registered)' ans
    if [[ -n "${1:-}" ]]; then
        NAME=$1; derive_names
    else
        find_sbx; read_conf "$CONF" "$CONF_KEYS"; derive_names
        # C3/S2: without a name only the directory the sandbox is registered to (a copy or a
        # cloned agnt-snbx.conf must not delete another sandbox's volumes)
        [[ "$(readlink "$REG/$NAME" 2>/dev/null)" == "$SBX" ]] \
            || die "$SBX is not the registered directory of sandbox '$NAME' (agnt-snbx list); remove by name: agnt-snbx rm NAME"
    fi
    [[ -L "$REG/$NAME" ]] && dir=$(readlink "$REG/$NAME")
    echo "sandbox $NAME, directory $dir (kept)"
    echo "to delete: containers $DEV $NETGUARD, volumes $VOL_WORK $VOL_HOME (agent logins!),"
    echo "  network agnt-snbx-$NAME, $VSC_DIR, freeze flag (if any), registry entry"
    read -r -p "Delete sandbox '$NAME'? Type yes: " ans
    [[ "$ans" == yes ]] || die "cancelled"
    # M-6b: a container or volume still there after its removal keeps the registry entry (missing
    # objects are fine). `podman ... exists` exits 1 only for "does not exist", other codes are errors.
    local obj failed=()
    gone() { local st=0; podman "$1" exists "$2" 2>/dev/null || st=$?; [[ $st -eq 1 ]]; }
    for obj in "$DEV" "$NETGUARD"; do    # dev first: netguard cannot go while dev depends on it
        podman rm -f -i "$obj" >/dev/null || gone container "$obj" || failed+=("container $obj")
    done
    # one call per volume: podman stops at a missing name and would never remove the other one
    for obj in "$VOL_WORK" "$VOL_HOME"; do
        podman volume rm -f "$obj" >/dev/null 2>&1 || gone volume "$obj" || failed+=("volume $obj")
    done
    podman network rm -f "agnt-snbx-$NAME" >/dev/null 2>&1 || true
    rm -f -- "$FROZEN_DIR/$NAME"
    stop_display
    rm -f -- "$PULSE_DIR/pipewire-pulse-agnt-snbx.conf"
    [[ -d "$VSC_DIR" ]] && rm -r -- "$VSC_DIR"
    if (( ${#failed[@]} )); then
        echo "sandbox: could not remove: ${failed[*]}" >&2
        die "registry entry of '$NAME' kept; find the cause (podman ps -a, podman volume ls), then run again: agnt-snbx rm $NAME"
    fi
    rm -f -- "$REG/$NAME"
    echo "removed; left: the directory, and the git remote $REMOTE in its REPO (git remote remove $REMOTE)"
}

case "$CMD" in
    init|push|fetch|agent|reset|code|up|down|shell|freeze|thaw|check) need_name ;;
    *) ;;     # engine-wide; no or an unknown subcommand: the usage below, no agnt-snbx.conf needed (M-23)
esac
case "$CMD" in
    new)      cmd_new "$@" ;;
    list)     cmd_list ;;
    auth-watch) cmd_auth_watch "$@" ;;
    rm)       cmd_rm "$@" ;;
    init)     cmd_init "$@" ;;
    push)     cmd_push "$@" ;;
    fetch)    cmd_fetch "$@" ;;
    agent)    cmd_agent "$@" ;;
    pull-files) cmd_pull_files "$@" ;;
    put-files)  cmd_put_files "$@" ;;
    task)     cmd_task "$@" ;;
    reset)    cmd_reset "$@" ;;
    code)     cmd_code ;;
    up)       cmd_up "$@" ;;
    down)     cmd_down ;;
    stop-host) cmd_stop_host ;;
    shell)    cmd_shell "$@" ;;
    freeze)   cmd_freeze ;;
    thaw)     cmd_thaw ;;
    check)    cmd_check ;;
    *) usage >&2; exit 2 ;;
esac
