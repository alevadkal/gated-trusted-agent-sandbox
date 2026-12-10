# Claude Code harness checks (D-5, D-13b, M-11: harness code lives in its own directory).
# Sourced by check-sandbox.sh; uses its ok/bad helpers. Runs as dev in the sandbox.
# Claude Code must be able to read managed-settings (directory with the x bit!), but not modify it.
if python3 -I -c 'import json; json.load(open("/etc/claude-code/managed-settings.json"))' 2>/dev/null \
   && [[ ! -w /etc/claude-code/managed-settings.json && ! -w /etc/claude-code ]]; then
    ok "managed-settings is readable by dev and not writable"
else
    bad "managed-settings is not readable by dev or is writable"
fi
# M-11: Claude's hints start with the common AGENTS.md (one source for every harness).
c=/usr/share/agnt-snbx/AGENTS.md
if [[ -r $c ]] && head -c "$(wc -c <"$c")" /etc/claude-code/CLAUDE.md 2>/dev/null | cmp -s - "$c"; then
    ok "Claude hints = common AGENTS.md + Claude additions"
else
    bad "/etc/claude-code/CLAUDE.md does not start with $c"
fi

# D-13b: the shared Claude login store. The host passes CHECK_AUTH (shared, or none: a sandbox
# without the store - AGENT other than claude, or CLAUDE_AUTH=none, the throwaway sandboxes of
# automated tests) and CHECK_AUTH_ID ("device inode" of its claude-auth/ directory).
echo "== Claude login store (D-13b)"
at=/var/lib/agnt-snbx/claude-auth
lines=$(awk -v t="$at" '$5 == t' /proc/self/mountinfo 2>/dev/null)
if [[ "${CHECK_AUTH:-shared}" == none ]]; then
    [[ -z "$lines" ]] && ok "no store for this sandbox: nothing mounted at $at" || bad "no store for this sandbox (AGENT, CLAUDE_AUTH) but $at is mounted"
    [[ -z "${CLAUDE_SECURESTORAGE_CONFIG_DIR+x}" ]] && ok "no store for this sandbox: CLAUDE_SECURESTORAGE_CONFIG_DIR is not set" \
        || bad "no store for this sandbox (AGENT, CLAUDE_AUTH) but CLAUDE_SECURESTORAGE_CONFIG_DIR is set"
else
    if [[ "${CLAUDE_SECURESTORAGE_CONFIG_DIR-}" == "$at/store" && "${CLAUDE_SECURESTORAGE_CONFIG_DIR+x}" ]]; then
        ok "CLAUDE_SECURESTORAGE_CONFIG_DIR=$at/store"
    else
        v=${CLAUDE_SECURESTORAGE_CONFIG_DIR-(unset)}
        bad "CLAUDE_SECURESTORAGE_CONFIG_DIR is '$(printf '%s' "${v:0:80}" | LC_ALL=C tr -c ' -~' '?')', not $at/store"
    fi
    if [[ -z "$lines" ]]; then
        bad "the login store is not mounted at $at (agnt-snbx up / task up)"
    elif [[ $(printf '%s\n' "$lines" | wc -l) -ne 1 ]]; then
        bad "more than one mount at $at"
    else
        # mountinfo: $4 root in the source fs, $6 mount options; after " - ": fs type, source, super options
        read -r _ _ _ root _ mopts _ <<< "$lines"
        sopts=${lines##* - }; sopts=${sopts##* }
        if [[ ",$mopts," == *,rw,* && ",$sopts," != *,ro,* ]]; then
            ok "the login store at $at is read-write"
        else
            bad "the login store at $at is read-only ($mopts)"
        fi
        # F11: the property is "the host claude-auth/ itself": device and inode only (its path in
        # the source fs is not used: a host dir that is a file-system root has the path "/")
        id=$(stat -c '%d %i' -- "$at" 2>/dev/null)
        if [[ -n "$id" && "$id" == "${CHECK_AUTH_ID:-?}" ]]; then
            ok "the login store comes from the host claude-auth/ directory"
        else
            bad "the login store at $at comes from another host directory ($(printf '%s' "${root:0:120}" | LC_ALL=C tr -c ' -~' '?'))"
        fi
    fi
fi
