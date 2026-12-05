#!/usr/bin/python3 -I
"""Static checks of the repo's scripts (N-9; Python linters come with N-10).

Usage: tools/lint.py [FILE...]    no FILE: every file tracked by git

Shell scripts are found by their shebang (sh, bash, dash), not by extension: several of
ours have none. They must pass `shellcheck -S warning`; a deliberate exception is an inline
`# shellcheck disable=SCnnnn` with the reason. A missing linter is a failure, not a skip.
"""
import re
import shutil
import subprocess
import sys

SHELL = re.compile(rb"^#!\s*\S*(/|env\s+)(ba|da)?sh\b")


def shebang_shell(path):
    try:
        with open(path, "rb") as f:
            return bool(SHELL.match(f.readline()))
    except (IsADirectoryError, FileNotFoundError):
        return False


def main(argv):
    files = argv or subprocess.run(["git", "ls-files", "-z"], capture_output=True,
                                   check=True).stdout.decode().split("\0")
    sh = [f for f in files if f and shebang_shell(f)]
    if not sh:
        return 0
    if not shutil.which("shellcheck"):
        print("FAIL shellcheck not installed (package ShellCheck)")
        return 1
    rc = subprocess.run(["shellcheck", "-S", "warning", "-f", "gcc", "--", *sh]).returncode
    print(f"shellcheck: {len(sh)} scripts, " + ("OK" if rc == 0 else "FAIL"))
    return 1 if rc else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
