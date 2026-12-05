#!/bin/bash
# One-time move of the old single sandbox (agnt-snbx-dev, volumes agnt-snbx-work/-home, remote
# `sandbox`, unit agnt-snbx-sudo-gate) to the named layout of M-5 (part of M-16, user's decision
# 2026-12-05: done right after the names step). Run on the host from the engine repo:
#   tools/migrate-single-sandbox.sh NAME
# What it does: stops and removes the old containers (their state is in the volumes), copies the
# volumes into agnt-snbx-NAME-work/-home (owners and modes kept), moves refs/remotes/sandbox/* to
# refs/remotes/sandbox-NAME/* and renames the remote in the project repo and in this repo, moves the
# sandbox VS Code profile to sandboxes/NAME, writes NAME into .env, stops the old gate unit.
# The OLD VOLUMES ARE KEPT: remove them yourself after checking the new sandbox:
#   podman volume rm agnt-snbx-work agnt-snbx-home
set -euo pipefail
cd "$(dirname "$0")/.."
NAME=${1:-}
[[ "$NAME" =~ ^[a-z][a-z0-9]{0,15}$ && " task env base netguard dev " != *" $NAME "* ]] \
    || { echo "usage: $0 NAME   ([a-z][a-z0-9]{0,15}, not task/env/base/netguard/dev)"; exit 2; }
old=$(sed -n 's/^NAME=//p' .env 2>/dev/null | tail -1)
[[ -z "$old" ]] || { echo "NAME=$old is already set in .env: nothing to migrate"; exit 1; }
repo=$(sed -n 's/^GAME_REPO=//p' .env 2>/dev/null | tail -1)
for v in work home; do
    podman volume exists "agnt-snbx-$v" || { echo "old volume agnt-snbx-$v not found"; exit 1; }
    if podman volume exists "agnt-snbx-$NAME-$v"; then echo "agnt-snbx-$NAME-$v already exists"; exit 1; fi
done

echo "== stop and remove the old containers (volumes stay)"
# dev first: it lives in netguard's namespaces, netguard cannot go while dev exists
podman rm -f -t 10 agnt-snbx-dev >/dev/null 2>&1 || true
podman rm -f -t 10 agnt-snbx-netguard >/dev/null 2>&1 || true
podman network rm agnt-snbx >/dev/null 2>&1 || true
systemctl --user stop agnt-snbx-sudo-gate.service 2>/dev/null || true

echo "== copy volumes"
for v in work home; do
    podman volume create --label "agnt-snbx.sandbox=$NAME" "agnt-snbx-$NAME-$v" >/dev/null
    # Same user namespace as the sandbox (keep-id), root inside: cp -a keeps owners and modes.
    podman run --rm --network none --userns keep-id:uid=1000,gid=1000 --user 0 \
        -v "agnt-snbx-$v:/from:ro" -v "agnt-snbx-$NAME-$v:/to" agnt-snbx-base:latest \
        cp -a /from/. /to/
    echo "  agnt-snbx-$v -> agnt-snbx-$NAME-$v"
done

move_refs() {           # move_refs REPO: remote sandbox -> sandbox-NAME with its refs
    local r=$1 ref
    git -C "$r" remote get-url sandbox >/dev/null 2>&1 || { echo "  $r: no remote 'sandbox'"; return 0; }
    for ref in $(git -C "$r" for-each-ref --format='%(refname)' refs/remotes/sandbox/); do
        git -C "$r" update-ref "refs/remotes/sandbox-$NAME/${ref#refs/remotes/sandbox/}" "$ref"
        git -C "$r" update-ref -d "$ref"
    done
    git -C "$r" remote rename sandbox "sandbox-$NAME"
    echo "  $r: remote sandbox -> sandbox-$NAME (URL is updated by the next push/fetch)"
}
echo "== git remotes"
[[ -n "$repo" ]] && move_refs "$repo"
move_refs "$PWD"

echo "== VS Code profile"
vsc="$HOME/.config/agnt-snbx-vscode"
if [[ -d "$vsc/User" && ! -e "$vsc/sandboxes/$NAME" ]]; then
    mkdir -p "$vsc/sandboxes/$NAME"
    for e in "$vsc"/* "$vsc"/.[!.]*; do
        [[ -e "$e" && "$e" != "$vsc/sandboxes" ]] && mv "$e" "$vsc/sandboxes/$NAME/"
    done
    echo "  $vsc -> $vsc/sandboxes/$NAME"
else
    echo "  nothing to move"
fi

echo "NAME=$NAME" >> .env
echo "== done: NAME=$NAME in .env. Next: ./sandbox.sh up && ./sandbox.sh check"
echo "   after checking the new sandbox: podman volume rm agnt-snbx-work agnt-snbx-home"
