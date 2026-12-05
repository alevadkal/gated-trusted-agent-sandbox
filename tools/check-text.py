#!/usr/bin/python3 -I
"""Reject hidden / deceptive characters (Trojan Source, homoglyphs). KISS rule (N-5):
every text file (code, configs, scripts, docs incl. *.md) is printable ASCII, TAB and LF only.

Usage:
  check-text.py FILE...                          check files on disk
  check-text.py --rev REV [--repo DIR] PATH...   check PATHs as of git revision REV
                                                 (--rev "" = staged content in the index)
  check-text.py --all [--repo DIR]               check every file tracked by git, on disk
Findings show only file:line:column and the byte, never the line itself.
Exit code: 0 clean, 1 findings, 2 usage error. Binary files are skipped.
"""
import os
import subprocess
import sys


def check(name, data):
    out = []
    for n, line in enumerate(data.split(b"\n"), 1):
        for c, b in enumerate(line, 1):
            if not (0x20 <= b <= 0x7E or b == 0x09):
                out.append(f"{name}:{n}:{c}: non-ASCII/control byte 0x{b:02X} "
                           f"(only printable ASCII allowed)")
                break                         # one finding per line is enough
    return out


def main(argv):
    rev = repo = None
    every = False
    paths = []
    it = iter(argv)
    for a in it:
        if a == "--rev":
            rev = next(it, None)
        elif a == "--all":
            every = True
        elif a == "--repo":
            repo = next(it, None)
        elif a.startswith("-"):
            print(__doc__, file=sys.stderr)
            return 2
        else:
            paths.append(a)
    if every:
        if rev is not None or paths:
            print(__doc__, file=sys.stderr)
            return 2
        top = subprocess.run(["git"] + (["-C", repo] if repo else []) + ["rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, check=True).stdout.strip()
        ls = subprocess.run(["git", "-C", top, "ls-files", "-z"], capture_output=True, check=True).stdout
        paths = [top + "/" + f.decode() for f in ls.split(b"\0") if f]
    elif not paths:
        print(__doc__, file=sys.stderr)
        return 2
    findings = []
    for p in paths:
        if every and not os.path.isfile(p):
            continue                          # deleted in the working tree, or a submodule
        if rev is not None:                   # "" = git index (staged content)
            cmd = ["git"] + (["-C", repo] if repo else []) + ["cat-file", "blob", f"{rev}:{p}"]
            r = subprocess.run(cmd, capture_output=True)
            if r.returncode != 0:
                continue                      # deleted at REV
            data = r.stdout
        else:
            with open(p, "rb") as f:
                data = f.read()
        if b"\0" in data[:8192]:
            continue                          # binary
        findings += check(p, data)
    for f in findings:
        print(f)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
