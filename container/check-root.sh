#!/bin/bash
# Comparison with the image reference (N-4). Run: ./sandbox.sh check (exec -u 0).
set -u
fails=0
ok()   { printf '  \e[32mOK\e[0m   %s\n' "$*"; }
bad()  { printf '  \e[31mFAIL\e[0m %s\n' "$*"; fails=$((fails+1)); }

echo "== Image reference (N-4, as root)"
out=$(sha256sum --quiet -c /usr/share/agnt-snbx/reference.sha256 2>&1) \
    && ok "hashes of sudoers/sudo.conf/plugin/managed-settings match" || bad "modified: $out"
now=$(find / -xdev -type f -perm /6000 2>/dev/null | sort)
# Plain string comparison: no dependency on diff (absent in agnt-snbx-base), fails closed.
ref=$(cat /usr/share/agnt-snbx/setuid.txt 2>/dev/null) || ref="<no reference>"
[[ -n "$now" && "$now" == "$ref" ]] && ok "setuid/setgid in the image match the reference (sudo only)" \
    || bad "setuid differs: now [$now] reference [$ref]"
vol=$(find /work /home/dev -xdev -type f -perm /6000 2>/dev/null | head -5)
[[ -z "$vol" ]] && ok "no setuid/setgid in /work and /home/dev" || bad "setuid in volume: $vol"
caps=$(getcap -r / 2>/dev/null | head -5)
[[ -z "$caps" ]] && ok "no file capabilities" || bad "file capabilities: $caps"

(( fails == 0 )) || { echo "Differences from the reference -> ./sandbox.sh reset --all"; exit 1; }
