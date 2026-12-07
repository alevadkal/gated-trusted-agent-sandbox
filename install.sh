#!/bin/bash
# Install the host components into the user's environment (H-1..H-3). No root, no package.
#   ./install.sh            copy the whole engine (files tracked by git) to ~/.agnt-snbx (M-2: the
#                           installed engine; repo edits and branch switches do not affect it)
#                           Refused from a tree with uncommitted changes or a detached HEAD (review 2
#                           F3: a checked-out agent branch must never be installed unseen). No --link
#                           any more (it made a checked-out agent branch live on the host at once).
#   ./install.sh --uninstall
# Besides ~/.agnt-snbx it creates three links, adds three hooks and two deny rules; nothing else is touched:
#   ~/.local/bin/agnt-snbx          -> ~/.agnt-snbx/sandbox.sh (the installed engine, M-7)
#   ~/.local/bin/sandbox-task       -> ~/.agnt-snbx/host/task/sandbox-task
#   ~/.claude/skills/sandbox-task   -> ~/.agnt-snbx/host/skills/sandbox-task
#   ~/.claude/settings.json         PreToolUse hooks task-hook (Bash; it also asks for every
#                                   `agnt-snbx root` / `task root`: G-0b), edit-scope-hook (Edit|Write|...)
#                                   and answer-read-hook (Read|Grep|Glob: sandbox agent text, D-7);
#                                   permissions.deny entry Read(~/.local/share/containers/storage/volumes/**)
#                                   (H-7) and Read(~/.local/share/agnt-snbx/claude-auth/**) (D-13b: the
#                                   shared Claude login store of the sandboxes); uninstall removes
#                                   exactly these entries, other entries are kept
# It also installs and starts the user unit agnt-snbx-auth-watch.service (D-13c, the store watcher);
# uninstall stops and removes it.
# Host services are stopped; the next `./sandbox.sh up` starts them from the new copy.
set -euo pipefail

ROOT=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
HOST_HOME="$HOME/.agnt-snbx"
SOURCE="$HOST_HOME/.agnt-snbx-source"     # M-2: the repo path and commit the copy was made from
BIN_LINK="$HOME/.local/bin/sandbox-task"
CLI_LINK="$HOME/.local/bin/agnt-snbx"
REG="$HOME/.config/agnt-snbx/sandboxes"      # M-6 registry (written by sandbox.sh)
SKILL_LINK="$HOME/.claude/skills/sandbox-task"
SETTINGS="$HOME/.claude/settings.json"
WATCH_UNIT="agnt-snbx-auth-watch.service"      # D-13c: the store watcher, a systemd user unit
WATCH_UNIT_FILE="$HOME/.config/systemd/user/$WATCH_UNIT"

die() { echo "install: $*" >&2; exit 1; }

# link TARGET LINK - create/replace a symlink; never replaces a real file or directory.
link() {
    [[ -L "$2" || ! -e "$2" ]] || die "$2 exists and is not a link: remove it first"
    mkdir -p "$(dirname "$2")"
    ln -sfn "$1" "$2"
}
unlink_ours() { [[ -L "$1" ]] && rm -- "$1" || true; }

# hooks add|remove - edit only our PreToolUse entries (matched by script name) and our one
# permissions.deny entries (H-7, D-13b; matched exactly); backup first.
hooks() {
    mkdir -p "$(dirname "$SETTINGS")"
    [[ -e "$SETTINGS" ]] || echo '{}' > "$SETTINGS"
    cp -p "$SETTINGS" "$SETTINGS.agnt-snbx.bak"
    python3 -I - "$1" "$SETTINGS" "$HOST_HOME/host/task" <<'PY'
import json, os, sys
mode, path, task = sys.argv[1:]
with open(path) as f:
    cfg = json.load(f)
pre = cfg.setdefault("hooks", {}).setdefault("PreToolUse", [])
ours = ("task-hook", "edit-scope-hook", "answer-read-hook")
def is_ours(e):
    return any(os.path.basename(h.get("command", "")) in ours for h in e.get("hooks", []))
pre[:] = [e for e in pre if not is_ours(e)]
if mode == "add":
    pre.append({"matcher": "Bash", "hooks": [{"type": "command", "command": task + "/task-hook"}]})
    pre.append({"matcher": "Edit|Write|MultiEdit|NotebookEdit",
                "hooks": [{"type": "command", "command": task + "/edit-scope-hook"}]})
    pre.append({"matcher": "Read|Grep|Glob",
                "hooks": [{"type": "command", "command": task + "/answer-read-hook"}]})
# H-7: deny the host agent reading the sandbox volumes (agent-written text, S-15);
# D-13b: and the shared Claude login store (the token and text any sandbox may plant there)
DENIES = ["Read(~/.local/share/containers/storage/volumes/**)",
          "Read(~/.local/share/agnt-snbx/claude-auth/**)"]
if mode == "add":
    deny = cfg.setdefault("permissions", {}).setdefault("deny", [])
    for d in DENIES:
        if d not in deny:
            deny.append(d)
else:
    deny = cfg.get("permissions", {}).get("deny")
    if isinstance(deny, list):
        deny[:] = [d for d in deny if d not in DENIES]
tmp = path + ".tmp"
with open(tmp, "w") as f:
    json.dump(cfg, f, indent=2)
    f.write("\n")
os.replace(tmp, path)
PY
}

# D-13c: write the user unit of the store watcher (the installed copy), enable and (re)start it
install_watch_unit() {
    mkdir -p "$(dirname "$WATCH_UNIT_FILE")"
    cat > "$WATCH_UNIT_FILE" <<UNIT
[Unit]
Description=agnt-snbx store watcher (D-13c: tripwire on the shared Claude login store)

[Service]
ExecStart=$HOST_HOME/host/auth-watch/agnt-snbx-auth-watch
Restart=on-failure
RestartSec=2

[Install]
WantedBy=default.target
UNIT
    systemctl --user daemon-reload \
        && systemctl --user enable "$WATCH_UNIT" \
        && systemctl --user restart "$WATCH_UNIT" \
        || echo "note: could not start $WATCH_UNIT (no user systemd?): up and task up refuse until it is active"
}
remove_watch_unit() {
    systemctl --user disable --now "$WATCH_UNIT" 2>/dev/null || systemctl --user stop "$WATCH_UNIT" 2>/dev/null || true
    rm -f -- "$WATCH_UNIT_FILE"
    systemctl --user daemon-reload 2>/dev/null || true
}

stop_host() {
    # display units of all sandboxes (M-12) and the old single-sandbox unit names
    systemctl --user stop 'agnt-snbx-*-weston.service' 'agnt-snbx-*-pulse.service' \
        agnt-snbx-weston.service agnt-snbx-pulse.service 2>/dev/null || true
}

case "${1:-}" in
    "")
        # the installed copy cannot install itself (rsync --delete onto its own source)
        [[ -L "$HOST_HOME" || "$ROOT" != "$(readlink -f "$HOST_HOME" 2>/dev/null)" ]] \
            || die "run install.sh from the engine repo, not from $HOST_HOME"
        git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1 || die "$ROOT is not a git repo (the copy is made of tracked files)"
        # review 2 F3: install only what you committed on your own branch
        git -C "$ROOT" symbolic-ref -q HEAD >/dev/null \
            || die "detached HEAD (e.g. a checked-out agent branch): switch to your branch; review agent branches with git diff/show, merge after review"
        [[ -z "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ]] \
            || die "uncommitted changes in $ROOT: commit (after review) or stash them first - the installed copy runs on the host"
        stop_host
        if true; then
            [[ -L "$HOST_HOME" ]] && rm -- "$HOST_HOME"     # an old --link install
            # M-2: the files tracked by git as they are in the working tree (no .git, no
            # untracked or ignored files), staged first so --delete sees the whole new set
            rm -rf -- "$HOME/.agnt-snbx.stage"
            mkdir -m 700 "$HOME/.agnt-snbx.stage"
            git -C "$ROOT" ls-files -z | rsync -a --from0 --ignore-missing-args --files-from=- "$ROOT/" "$HOME/.agnt-snbx.stage/"
            printf '%s\n%s\n' "$ROOT" "$(git -C "$ROOT" describe --always --dirty)" > "$HOME/.agnt-snbx.stage/.agnt-snbx-source"
            # Old layout (hooks of running Claude Code sessions call ~/.agnt-snbx/task/*): keep
            # that path working until the sessions restart, else the edit guard silently stops
            ln -s host/task "$HOME/.agnt-snbx.stage/task"
            mkdir -p "$HOST_HOME"
            rsync -a --delete "$HOME/.agnt-snbx.stage/" "$HOST_HOME/"
            rm -rf -- "$HOME/.agnt-snbx.stage"
        fi
        link "$HOST_HOME/sandbox.sh" "$CLI_LINK"
        link "$HOST_HOME/host/task/sandbox-task" "$BIN_LINK"
        link "$HOST_HOME/host/skills/sandbox-task" "$SKILL_LINK"
        hooks add
        install_watch_unit
        if [[ -L "$HOST_HOME" ]]; then echo "installed: $HOST_HOME -> $(readlink -f "$HOST_HOME") (link)"
        else echo "installed: $HOST_HOME (copy of the engine $(tail -1 "$SOURCE") from $ROOT)"; fi
        command -v sandbox-task >/dev/null || echo "note: ~/.local/bin is not on PATH (task-hook needs sandbox-task there)"
        echo "restart Claude Code sessions to pick up the hooks; then: agnt-snbx new DIR --name NAME, cd DIR, agnt-snbx up" ;;
    --uninstall)
        # M-6: sandboxes would lose their CLI; list them and say how to remove them.
        if [[ -d "$REG" && -n "$(ls -A "$REG")" ]]; then
            echo "install: sandboxes are still registered:" >&2
            "$ROOT/sandbox.sh" list >&2 || true
            die "remove them first: agnt-snbx rm NAME (each), then ./install.sh --uninstall"
        fi
        stop_host
        hooks remove
        remove_watch_unit
        unlink_ours "$CLI_LINK"
        unlink_ours "$BIN_LINK"
        unlink_ours "$SKILL_LINK"
        if [[ -L "$HOST_HOME" ]]; then rm -- "$HOST_HOME"
        elif [[ -d "$HOST_HOME" ]]; then rm -r -- "$HOME/.agnt-snbx"; fi
        echo "uninstalled (left: the task container and its volumes - ./sandbox.sh task down)" ;;
    --link) die "--link was removed (review 2 F3): ./install.sh copies the committed engine" ;;
    *) echo "usage: $0 [--uninstall]" >&2; exit 2 ;;
esac
