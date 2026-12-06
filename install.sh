#!/bin/bash
# Install the host components into the user's environment (H-1..H-3). No root, no package.
#   ./install.sh            copy host/ to ~/.agnt-snbx (the running copy; repo edits do not affect it)
#   ./install.sh --link     ~/.agnt-snbx -> host/ in this repo (debugging: edits take effect at once)
#   ./install.sh --uninstall
# Besides ~/.agnt-snbx it creates three links and adds two hooks; nothing else is touched:
#   ~/.local/bin/agnt-snbx          -> sandbox.sh in this repo (the engine, M-7)
#   ~/.local/bin/sandbox-task       -> ~/.agnt-snbx/task/sandbox-task
#   ~/.claude/skills/sandbox-task   -> ~/.agnt-snbx/skills/sandbox-task
#   ~/.claude/settings.json         PreToolUse hooks task-hook (Bash) and edit-scope-hook (Edit|Write|...)
# Host services are stopped; the next `./sandbox.sh up` starts them from the new copy.
set -euo pipefail

ROOT=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
HOST_HOME="$HOME/.agnt-snbx"
BIN_LINK="$HOME/.local/bin/sandbox-task"
CLI_LINK="$HOME/.local/bin/agnt-snbx"
REG="$HOME/.config/agnt-snbx/sandboxes"      # M-6 registry (written by sandbox.sh)
SKILL_LINK="$HOME/.claude/skills/sandbox-task"
SETTINGS="$HOME/.claude/settings.json"

die() { echo "install: $*" >&2; exit 1; }

# link TARGET LINK - create/replace a symlink; never replaces a real file or directory.
link() {
    [[ -L "$2" || ! -e "$2" ]] || die "$2 exists and is not a link: remove it first"
    mkdir -p "$(dirname "$2")"
    ln -sfn "$1" "$2"
}
unlink_ours() { [[ -L "$1" ]] && rm -- "$1" || true; }

# hooks add|remove - edit only our PreToolUse entries (matched by script name); backup first.
hooks() {
    mkdir -p "$(dirname "$SETTINGS")"
    [[ -e "$SETTINGS" ]] || echo '{}' > "$SETTINGS"
    cp -p "$SETTINGS" "$SETTINGS.agnt-snbx.bak"
    python3 -I - "$1" "$SETTINGS" "$HOST_HOME/task" <<'PY'
import json, os, sys
mode, path, task = sys.argv[1:]
with open(path) as f:
    cfg = json.load(f)
pre = cfg.setdefault("hooks", {}).setdefault("PreToolUse", [])
ours = ("task-hook", "edit-scope-hook")
def is_ours(e):
    return any(os.path.basename(h.get("command", "")) in ours for h in e.get("hooks", []))
pre[:] = [e for e in pre if not is_ours(e)]
if mode == "add":
    pre.append({"matcher": "Bash", "hooks": [{"type": "command", "command": task + "/task-hook"}]})
    pre.append({"matcher": "Edit|Write|MultiEdit|NotebookEdit",
                "hooks": [{"type": "command", "command": task + "/edit-scope-hook"}]})
tmp = path + ".tmp"
with open(tmp, "w") as f:
    json.dump(cfg, f, indent=2)
    f.write("\n")
os.replace(tmp, path)
PY
}

stop_host() {
    # gate units of all sandboxes (M-13) and the old single-sandbox unit name
    systemctl --user stop 'agnt-snbx-*-sudo-gate.service' 'agnt-snbx-*-weston.service' 'agnt-snbx-*-pulse.service' \
        agnt-snbx-sudo-gate.service agnt-snbx-weston.service agnt-snbx-pulse.service \
        2>/dev/null || true
}

case "${1:-}" in
    ""|--link)
        stop_host
        if [[ "${1:-}" == --link ]]; then
            # ~/.agnt-snbx is ours: a copy made by this script may be replaced.
            [[ -d "$HOST_HOME" && ! -L "$HOST_HOME" ]] && rm -r -- "$HOME/.agnt-snbx"
            link "$ROOT/host" "$HOST_HOME"
        else
            [[ -L "$HOST_HOME" ]] && rm -- "$HOST_HOME"
            mkdir -p "$HOST_HOME"
            rsync -a --delete "$ROOT/host/" "$HOST_HOME/"
        fi
        link "$ROOT/sandbox.sh" "$CLI_LINK"
        link "$HOST_HOME/task/sandbox-task" "$BIN_LINK"
        link "$HOST_HOME/skills/sandbox-task" "$SKILL_LINK"
        hooks add
        if [[ -L "$HOST_HOME" ]]; then echo "installed: $HOST_HOME -> $(readlink -f "$HOST_HOME") (link)"
        else echo "installed: $HOST_HOME (copy of $ROOT/host)"; fi
        command -v sandbox-task >/dev/null || echo "note: ~/.local/bin is not on PATH (task-hook needs sandbox-task there)"
        echo "restart Claude Code sessions to pick up the hooks; then: agnt-snbx new DIR --name NAME, cd DIR, agnt-snbx up" ;;
    --uninstall)
        # M-6: sandboxes would lose their gate daemon and CLI; list them and say how to remove them.
        if [[ -d "$REG" && -n "$(ls -A "$REG")" ]]; then
            echo "install: sandboxes are still registered:" >&2
            "$ROOT/sandbox.sh" list >&2 || true
            die "remove them first: agnt-snbx rm NAME (each), then ./install.sh --uninstall"
        fi
        stop_host
        hooks remove
        unlink_ours "$CLI_LINK"
        unlink_ours "$BIN_LINK"
        unlink_ours "$SKILL_LINK"
        if [[ -L "$HOST_HOME" ]]; then rm -- "$HOST_HOME"
        elif [[ -d "$HOST_HOME" ]]; then rm -r -- "$HOME/.agnt-snbx"; fi
        echo "uninstalled (left: the task container and its volumes - ./sandbox.sh task down)" ;;
    *) echo "usage: $0 [--link|--uninstall]" >&2; exit 2 ;;
esac
