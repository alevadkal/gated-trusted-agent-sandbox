#!/bin/bash
# Root-only image checks (N-4). Run: ./sandbox.sh check (podman exec -u 0).
set -u
fails=0
ok()   { printf '  \e[32mOK\e[0m   %s\n' "$*"; }
bad()  { printf '  \e[31mFAIL\e[0m %s\n' "$*"; fails=$((fails+1)); }

echo "== Image (N-4, as root)"
now=$(find / -xdev -type f -perm /6000 2>/dev/null | sort)
[[ -z "$now" ]] && ok "no setuid/setgid file in the image" || bad "setuid/setgid files: $(echo $now)"
caps=$(getcap -r / 2>/dev/null | head -5)
[[ -z "$caps" ]] && ok "no file capabilities" || bad "file capabilities: $caps"

(( fails == 0 )) || exit 1
