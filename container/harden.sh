#!/bin/bash
# Last root layer of EVERY image (T-8, D-1, N-4): strip setuid/setgid from everything except
# sudo and all file capabilities, then record the reference for the N-4 comparison.
# Running it last covers setuid binaries brought in by any package above (fuse3 -> fusermount3).
set -euo pipefail
find / -xdev -type f -perm /6000 ! -path /usr/bin/sudo -exec chmod ug-s {} +
getcap -r / 2>/dev/null | awk '{print $1}' | xargs -r -n1 setcap -r
find / -xdev -type f -perm /6000 | sort > /usr/share/agnt-snbx/setuid.txt
# The reference must be exactly "sudo only": otherwise the build fails (a missed file would
# silently become part of the reference and N-4 would pass).
[[ "$(cat /usr/share/agnt-snbx/setuid.txt)" == /usr/bin/sudo ]] \
    || { echo "harden: unexpected setuid/setgid:"; cat /usr/share/agnt-snbx/setuid.txt; exit 1; }
rpm -qa | sort > /usr/share/agnt-snbx/rpm-qa.txt
files=(/etc/sudoers /etc/sudo.conf /usr/libexec/agnt-snbx/sudo_gate.py
       /usr/bin/sudo /usr/libexec/sudo/sudo/sudoers.so /usr/libexec/sudo/sudo/python_plugin.so
       /usr/lib/pam.d/sudo
       /etc/claude-code/managed-settings.json /etc/claude-code/CLAUDE.md
       /etc/opencode/opencode.jsonc /usr/share/agnt-snbx/opencode/AGENTS.md)
sha256sum "${files[@]}" > /usr/share/agnt-snbx/reference.sha256
