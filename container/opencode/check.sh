# OpenCode harness checks (O-1..O-6, M-11: harness code lives in its own directory).
# Sourced by check-sandbox.sh; uses its ok/bad helpers. Runs as dev in the sandbox.
echo "== OpenCode (O-1/O-2/O-3/O-4/O-6)"
cfg=/etc/opencode/opencode.jsonc
pin_file=/usr/share/agnt-snbx/harness/opencode/version
if command -v opencode >/dev/null 2>&1; then
    ver=$(opencode --version 2>/dev/null | head -1 || echo unknown)
    if [[ -r "$pin_file" ]]; then
        pin=$(cat "$pin_file")
        [[ "$ver" == *"$pin"* ]] && ok "opencode $ver matches pin $pin" \
            || bad "opencode '$ver' does not match pin '$pin'"
    else
        bad "no OpenCode pin file: $pin_file"
    fi
else
    bad "opencode is not installed"
fi
for f in "$cfg" /usr/share/agnt-snbx/AGENTS.md; do
    if [[ -f "$f" && ! -w "$f" ]]; then ok "$f root-owned/non-writable"; else bad "$f is missing or writable"; fi
done
# The system config must keep every deny rule (policies hard-deny) and the instructions path.
# JSONC: the file has only full-line // comments, so drop those and parse the rest.
if [[ -r "$cfg" ]]; then
    out=$(python3 -I - "$cfg" <<'PY' 2>&1
import json, sys
p = sys.argv[1]
raw = "".join(line for line in open(p, encoding="utf-8") if not line.lstrip().startswith("//"))
try:
    d = json.loads(raw)
except Exception as e:
    print("PARSE " + str(e)); sys.exit(2)
cmds = ["git push *", "gh pr *", "gh release *", "gh issue *", "gh repo create *",
        "npm publish *", "twine upload *", "docker push *", "podman push *"]
missing = []
for c in cmds:
    pol = any(x.get("action") == "tool.use" and x.get("resource") == "shell:" + c and x.get("effect") == "deny"
              for x in d.get("policies", []))
    perm = any(x.get("action") == "shell" and x.get("resource") == c and x.get("effect") == "deny"
               for x in d.get("permissions", []))
    if not (pol and perm):
        missing.append(c)
if d.get("update") != "disable":
    missing.append("update:disable")
if "/usr/share/agnt-snbx/AGENTS.md" not in d.get("instructions", []):
    missing.append("instructions")
print("OK" if not missing else "MISSING " + " ".join(missing))
sys.exit(0 if not missing else 1)
PY
)
    [[ "$out" == OK ]] && ok "system config: update disabled, deny rules and instructions present" \
        || bad "system config: $out"
fi
# O-6b: no host credentials planted in the agent's XDG/OpenCode directories.
found=$(find "$HOME/.config/opencode" "$HOME/.local/share/opencode" -maxdepth 4 \
    \( -name '*.pem' -o -name 'id_rsa*' -o -name 'id_ed25519*' -o -name '.netrc' \
       -o -name '.git-credentials' -o -name 'hosts.yml' \) 2>/dev/null | head -5)
[[ -z "$found" ]] && ok "no host credentials in XDG/OpenCode dirs" \
    || bad "host credentials in XDG/OpenCode dirs: $found"
