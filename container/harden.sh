#!/bin/bash
# Last root layer of EVERY image (T-8, D-1, N-4, G-0a): strip setuid/setgid from every file
# (no exceptions: no sudo, su, pkexec, ... runs anything as root) and all file capabilities,
# and fail the build if any is left. Records only rpm-qa.txt.
# Running it last covers setuid binaries brought in by any package above (fuse3 -> fusermount3).
set -euo pipefail
find / -xdev -type f -perm /6000 -exec chmod ug-s {} +
# getcap prints "PATH CAPS": drop the last field only, so paths with spaces stay whole.
getcap -r / 2>/dev/null | sed 's/ [^ ]*$//' | xargs -r -d '\n' -n1 setcap -r
caps=$(getcap -r / 2>/dev/null) || true
[[ -z "$caps" ]] || { echo "harden: file capabilities left:"; echo "$caps"; exit 1; }
left=$(find / -xdev -type f -perm /6000) || true
[[ -z "$left" ]] || { echo "harden: setuid/setgid left:"; echo "$left"; exit 1; }
rpm -qa | sort > /usr/share/agnt-snbx/rpm-qa.txt
