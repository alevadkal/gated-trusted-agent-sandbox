#!/bin/bash
# Last root layer of EVERY image (T-8, D-1, N-4, G-0a): strip setuid/setgid from every file
# (no exceptions: no sudo, su, pkexec, ... runs anything as root) and all file capabilities,
# then record the reference for the N-4 comparison.
# Running it last covers setuid binaries brought in by any package above (fuse3 -> fusermount3).
set -euo pipefail
find / -xdev -type f -perm /6000 -exec chmod ug-s {} +
# getcap prints "PATH CAPS": drop the last field only, so paths with spaces stay whole.
getcap -r / 2>/dev/null | sed 's/ [^ ]*$//' | xargs -r -d '\n' -n1 setcap -r
caps=$(getcap -r / 2>/dev/null) || true
[[ -z "$caps" ]] || { echo "harden: file capabilities left:"; echo "$caps"; exit 1; }
find / -xdev -type f -perm /6000 | sort > /usr/share/agnt-snbx/setuid.txt
# The reference must be empty: otherwise the build fails (a missed file would silently become
# part of the reference and N-4 would pass).
[[ ! -s /usr/share/agnt-snbx/setuid.txt ]] \
    || { echo "harden: setuid/setgid left:"; cat /usr/share/agnt-snbx/setuid.txt; exit 1; }
rpm -qa | sort > /usr/share/agnt-snbx/rpm-qa.txt
files=(/usr/local/bin/sudo
       /etc/claude-code/managed-settings.json /etc/claude-code/CLAUDE.md
       /etc/opencode/opencode.jsonc /usr/share/agnt-snbx/AGENTS.md)
sha256sum "${files[@]}" > /usr/share/agnt-snbx/reference.sha256
