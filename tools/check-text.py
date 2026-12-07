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
      instructions are listed for review (host/task/pull-exclude + build files)
  --engine (with --changes): REF is a branch of the engine repo (M-3); changed files that run on
      the host or as root in a sandbox (all of container/) are listed as HOST CODE (X-18)
Options only before `--` or the first path (a file named --repo is a path, review S4).
Findings show only file:line:column and the byte, never the line itself; names are printed
with non-printable characters as '?'.
Exit code: 0 clean, 1 findings, 2 usage error, 3 internal error. Binary files are skipped
(except --changes). --changes compares with the host's checked-out and default branches (not a
detached HEAD); symlinks and submodules are listed for review, blobs over 50 MB are findings.
"""
import fnmatch
import os
import subprocess
import sys

# X-8: changed files that host tools run or read as instructions are listed for review: the
# patterns of host/task/pull-exclude (agent instructions, IDE/CI/direnv config, git repository
# markers; X-6/X-14) plus build files. Matched against every path component, case-sensitive
# (Linux tools read the exact names; review 2026-12-06 of a6d6094).
BUILD = ["CMakeLists.txt", "CMakePresets.json", "CMakeUserPresets.json", "*.cmake", "Makefile",
         "makefile", "GNUmakefile", "*.mk", "meson.build", "configure", ".gitattributes", ".githooks",
         "opencode.json", ".devcontainer.json"]
# X-18 (review 2026-12-06 item 1, docs review 2026-12-07 D10): engine files that run on the host
# (as the user) after ./install.sh or decide what the host agent may do, and everything under
# container/ (built into the image as root or run as root in a container; literally all of it,
# KISS, one rule): a branch changing them must be reviewed before install. fnmatch's * also
# matches '/', so "dir/*" covers the whole subtree.
# N-17: tests/host/* run on the host (tools/test-all), the other tests in a container.
HOST_CODE = ["host/*", "install.sh", "sandbox.sh", "tools/*", ".githooks/*", "compose*.yaml",
             ".claude/*", "container/*", "tests/host/*"]
EXCLUDE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "host", "task", "pull-exclude")
MAX_SIZE = 50 * 1024 * 1024       # a bigger blob is a finding, not read (review: fetch stall)
INTERNAL = 3                      # exit code of an internal error (not "findings")


def review_patterns():
    with open(EXCLUDE, encoding="ascii") as f:
        return [l.strip() for l in f if l.strip() and not l.startswith("#")] + BUILD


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


def host_bases(ref, repo):
    """Merge bases of REF with the host's own branches: the checked-out one and the default one
    (origin/HEAD, init.defaultBranch, main, master). Not HEAD itself: a detached HEAD or a branch
    made from the agent's ref would hide all changes (review 2026-12-06)."""
    heads = []
    r = git(repo, "symbolic-ref", "-q", "HEAD")
    if r.returncode == 0:
        heads.append(r.stdout.decode().strip())
    r = git(repo, "symbolic-ref", "-q", "refs/remotes/origin/HEAD")
    if r.returncode == 0:
        heads.append("refs/heads/" + r.stdout.decode().strip().rsplit("/", 1)[-1])
    r = git(repo, "config", "init.defaultBranch")
    heads += ["refs/heads/" + b for b in ([r.stdout.decode().strip()] if r.returncode == 0 else []) + ["main", "master"]]
    bases = []
    for h in dict.fromkeys(heads):
        if git(repo, "rev-parse", "-q", "--verify", h + "^{commit}").returncode != 0:
            continue
        r = git(repo, "merge-base", h, ref)
        if r.returncode == 0:
            bases.append(r.stdout.decode().strip())
    return bases or [git(repo, "hash-object", "-t", "tree", "/dev/null").stdout.decode().strip()]


def changes(ref, repo):
    """{path: new mode} of entries added/changed/type-changed in REF against the host branches
    (union over host_bases)."""
    out = {}
    for base in host_bases(ref, repo):
        r = git(repo, "diff", "-z", "--raw", "--no-renames", "--no-abbrev", "--diff-filter=ACMT", base, ref, "--")
        if r.returncode != 0:
            raise RuntimeError(f"git diff failed for {shown(ref)}")
        f = r.stdout.split(b"\0")
        for meta, path in zip(f[0::2], f[1::2]):       # ":old new oldsha newsha status" NUL path NUL
            if meta:
                out[path.decode("utf-8", "surrogateescape")] = meta.split()[1].decode()
    return out


def main(argv):
    rev = repo = ref = None
    every = engine = False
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
        elif a == "--engine":
            engine = True
        elif a.startswith("-"):
            print(__doc__, file=sys.stderr)
            return 2
        else:
            paths.append(a)
    modes = {}
    if ref is not None:
        if rev is not None or every or paths:
            print(__doc__, file=sys.stderr)
            return 2
        modes = changes(ref, repo)
        rev, paths = ref, sorted(modes)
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
        if modes.get(p) in ("120000", "160000"):
            continue                          # symlink / submodule: listed for review below
        if rev is not None:                   # "" = git index (staged content)
            if ref is not None:
                r = git(repo, "cat-file", "-s", f"{rev}:{p}")
                if r.returncode == 0 and int(r.stdout) > MAX_SIZE:
                    findings.append(f"{shown(p)}: larger than {MAX_SIZE >> 20} MB, not checked - inspect")
                    continue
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
        pats = review_patterns()
        for p in paths:
            kind = {"120000": " (symlink)", "160000": " (submodule)"}.get(modes[p])
            if kind or any(fnmatch.fnmatchcase(c, g) for c in p.split("/") for g in pats):
                print(f"review before merge: {shown(p)}{kind or ''}")
        if engine:
            for p in paths:
                if any(fnmatch.fnmatchcase(p, g) for g in HOST_CODE):
                    print(f"HOST CODE (runs on the host or as root in a sandbox): {shown(p)}")
    return 1 if findings else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as e:                    # not "findings": fetch must say the check did not run
        print(f"check-text: internal error: {shown(str(e))}", file=sys.stderr)
        sys.exit(INTERNAL)
