#!/usr/bin/python3 -I
"""Reject hidden / deceptive characters (Trojan Source, homoglyphs). KISS rule (N-5):
every text file (code, configs, scripts, docs incl. *.md) is printable ASCII, TAB and LF only.

Usage:
  check-text.py [--] FILE...                        check files on disk
  check-text.py --rev REV [--repo DIR] [--] PATH...  check PATHs as of git revision REV
                                                    (--rev "" = staged content in the index)
  check-text.py --all [--repo DIR]                  check every file tracked by git, on disk
  check-text.py --changes REF [--repo DIR]          `fetch` (X-5, X-8): files added or changed in
      REF since its merge base with HEAD; a binary file there is a finding too (a NUL byte must
      not hide text from the check), and changed files a host tool runs or reads as
      instructions are listed for review (REVIEW)
Options only before `--` or the first path (a file named --repo is a path, review S4).
Findings show only file:line:column and the byte, never the line itself; names are printed
with non-printable characters as '?'.
Exit code: 0 clean, 1 findings, 2 usage error. Binary files are skipped (except --changes).
"""
import fnmatch
import os
import subprocess
import sys

# X-8 (review S5): run or read as instructions by host tools when the branch is opened or built
REVIEW = [".vscode/*", ".devcontainer/*", "CMakeLists.txt", "*/CMakeLists.txt", "CMakePresets.json",
          "CMakeUserPresets.json", "*.cmake", "Makefile", "*/Makefile", ".envrc", ".gitmodules",
          ".gitattributes", "*/.gitattributes", ".claude/*", "*/.claude/*", ".mcp.json", "CLAUDE.md",
          "*/CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "*/AGENTS.md", "opencode.json", ".opencode/*",
          ".github/*", ".githooks/*", "agnt-snbx.conf", "*/agnt-snbx.conf"]


def shown(name):
    return "".join(c if " " <= c <= "~" else "?" for c in name)


def check(name, data):
    out = []
    for n, line in enumerate(data.split(b"\n"), 1):
        for c, b in enumerate(line, 1):
            if not (0x20 <= b <= 0x7E or b == 0x09):
                out.append(f"{shown(name)}:{n}:{c}: non-ASCII/control byte 0x{b:02X} "
                           f"(only printable ASCII allowed)")
                break                         # one finding per line is enough
    return out


def git(repo, *args):
    return subprocess.run(["git"] + (["-C", repo] if repo else []) + list(args), capture_output=True)


def changes(ref, repo):
    """Files added/changed in REF since the merge base with HEAD (all of REF if none)."""
    r = git(repo, "merge-base", "HEAD", ref)
    base = r.stdout.decode().strip() if r.returncode == 0 else \
        git(repo, "hash-object", "-t", "tree", "/dev/null").stdout.decode().strip()
    r = git(repo, "diff", "-z", "--name-only", "--no-renames", "--diff-filter=ACM", base, ref, "--")
    if r.returncode != 0:
        raise SystemExit(f"check-text: git diff failed for {shown(ref)}")
    return [f.decode("utf-8", "surrogateescape") for f in r.stdout.split(b"\0") if f]


def main(argv):
    rev = repo = ref = None
    every = False
    paths = []
    it = iter(argv)
    for a in it:
        if paths or a == "--":
            if a != "--" or paths:
                paths.append(a)
            paths += list(it)
            break
        if a in ("--rev", "--repo", "--changes"):
            v = next(it, None)
            if v is None:
                print(__doc__, file=sys.stderr)
                return 2
            if a == "--rev":
                rev = v
            elif a == "--repo":
                repo = v
            else:
                ref = v
        elif a == "--all":
            every = True
        elif a.startswith("-"):
            print(__doc__, file=sys.stderr)
            return 2
        else:
            paths.append(a)
    if ref is not None:
        if rev is not None or every or paths:
            print(__doc__, file=sys.stderr)
            return 2
        rev, paths = ref, changes(ref, repo)
    if every:
        if rev is not None or paths:
            print(__doc__, file=sys.stderr)
            return 2
        top = git(repo, "rev-parse", "--show-toplevel").stdout.decode().strip()
        ls = git(top, "ls-files", "-z").stdout
        paths = [top + "/" + f.decode() for f in ls.split(b"\0") if f]
    elif not paths and ref is None:
        print(__doc__, file=sys.stderr)
        return 2
    findings = []
    for p in paths:
        if every and not os.path.isfile(p):
            continue                          # deleted in the working tree, or a submodule
        if rev is not None:                   # "" = git index (staged content)
            r = git(repo, "cat-file", "blob", f"{rev}:{p}")
            if r.returncode != 0:
                if ref is not None:           # listed by diff, so it must be readable
                    findings.append(f"{shown(p)}: cannot read at {shown(rev)} (not checked)")
                continue                      # deleted at REV
            data = r.stdout
        else:
            with open(p, "rb") as f:
                data = f.read()
        if b"\0" in data[:8192]:
            if ref is not None:
                findings.append(f"{shown(p)}: binary (NUL byte), not checked as text - inspect")
            continue                          # binary
        findings += check(p, data)
    for f in findings:
        print(f)
    if ref is not None:
        review = [p for p in paths if any(fnmatch.fnmatchcase(p, g) for g in REVIEW)]
        for p in review:
            print(f"review before merge: {shown(p)}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
