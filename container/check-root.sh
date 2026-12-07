#!/bin/bash
# Comparison with the image reference (N-4) and no sudo (G-0a). Run: ./sandbox.sh check (exec -u 0).
set -u
fails=0
ok()   { printf '  \e[32mOK\e[0m   %s\n' "$*"; }
bad()  { printf '  \e[31mFAIL\e[0m %s\n' "$*"; fails=$((fails+1)); }

echo "== Image reference (N-4, as root)"
out=$(sha256sum --quiet -c /usr/share/agnt-snbx/reference.sha256 2>&1) \
    && ok "hashes of the sudo replacement/managed-settings/agent hints match" || bad "modified: $out"
# G-0a: no setuid/setgid file at all (no program runs a command as root on the agent's request).
now=$(find / -xdev -type f -perm /6000 2>/dev/null | sort)
[[ -z "$now" ]] && ok "no setuid/setgid file in the image" || bad "setuid/setgid files: $(echo $now)"
# An image built before G-0a has setuid sudo in its reference: rebuild it.
ref=$(cat /usr/share/agnt-snbx/setuid.txt 2>/dev/null) || ref="<no reference>"
[[ -z "$ref" ]] && ok "the setuid reference is empty (image without sudo)" \
    || bad "the setuid reference is not empty (an old image?): $(echo $ref)"
vol=$(find /work /home/dev -xdev -type f -perm /6000 2>/dev/null | head -5)
[[ -z "$vol" ]] && ok "no setuid/setgid in /work and /home/dev" || bad "setuid in volume: $vol"
caps=$(getcap -r / 2>/dev/null | head -5)
[[ -z "$caps" ]] && ok "no file capabilities" || bad "file capabilities: $caps"

echo "== No sudo (G-0a, as root)"
left=()
for p in /etc/sudoers /etc/sudoers.d /etc/sudo.conf /usr/etc/sudoers /usr/etc/sudoers.d /usr/etc/sudo.conf \
         /usr/lib/pam.d/sudo /usr/lib/pam.d/sudo-i /etc/pam.d/sudo /etc/pam.d/sudo-i \
         /usr/libexec/agnt-snbx/sudo_gate.py /usr/libexec/sudo; do
    [[ -e $p || -L $p ]] && left+=("$p")
done
(( ${#left[@]} == 0 )) && ok "no sudoers, sudo.conf, sudo PAM files or gate plugin" \
    || bad "sudo parts present: ${left[*]}"

(( fails == 0 )) || { echo "Differences from the reference -> ./sandbox.sh reset --all (an image older than G-0a: rebuild)"; exit 1; }
