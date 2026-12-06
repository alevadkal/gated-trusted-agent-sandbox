#!/usr/bin/python3 -I
"""Offline test of tools/check-text.py (N-5) and its `fetch` mode --changes (X-5, X-8):
review 2026-12-06 S4 (options from file names, NUL hides text, quoted names skipped) and S5
(review list)."""
# req: N-5 X-8
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "..", "tools", "check-text.py")
fails = 0


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + extra))
    fails += 0 if cond else 1


def tool(*args, cwd=None):
    r = subprocess.run([sys.executable, "-I", TOOL, *args], cwd=cwd, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def git(d, *args):
    subprocess.run(["git", "-C", d, *args], check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                            GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL="/dev/null"))


def write(d, name, data):
    path = os.path.join(d, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


BAD = "x = 1  # \u202e hidden\n".encode()     # Trojan Source: RLO override

with tempfile.TemporaryDirectory() as d:
    git(d, "init", "-q", "-b", "main")
    write(d, "base.txt", b"ok\n")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "base")
    # the agent's branch
    git(d, "switch", "-q", "-c", "agent")
    write(d, "--repo", b"/nonexistent\n")                   # S4: option-like file names
    write(d, "--rev", b"HEAD\n")
    write(d, "trojan.c", BAD)
    write(d, "hidden-by-nul.c", b"\0" + BAD)                # S4: one NUL byte made it "binary"
    write(d, "caf\u00e9.c".encode().decode("utf-8"), BAD)    # S4: quoted by git without -z
    write(d, "CLAUDE.md", b"instructions\n")                 # S5: read as instructions
    write(d, ".claude/settings.json", b"{}\n")
    write(d, ".github/workflows/ci.yml", b"on: push\n")
    write(d, "src/CMakeLists.txt", b"project(x)\n")
    write(d, "plain.c", b"int x;\n")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "agent work")
    git(d, "switch", "-q", "main")

    rc, out = tool("--repo", d, "--changes", "agent")
    ok(rc == 1, "--changes: findings -> exit 1", out)
    ok("trojan.c:1:" in out, "hidden character found in a changed file", out)
    ok("hidden-by-nul.c: binary (NUL byte), not checked as text" in out, "a NUL byte does not hide a file", out)
    ok("caf?.c:1:" in out, "a file name git would quote is checked, shown without non-ASCII", out)
    for f in ("CLAUDE.md", ".claude/settings.json", ".github/workflows/ci.yml", "src/CMakeLists.txt"):
        ok(f"review before merge: {f}" in out, f"review list: {f}", out)
    ok("review before merge: plain.c" not in out and "base.txt" not in out,
       "ordinary and unchanged files are not listed", out)

    rc, out = tool("--repo", d, "--rev", "agent", "--", "--repo", "trojan.c")
    ok(rc == 1 and "trojan.c:1:" in out, "after --, a file named --repo is a path, not an option", out)
    rc, out = tool("--repo", d, "--rev", "agent", "plain.c", "--repo", "trojan.c")
    ok(rc == 1 and "trojan.c:1:" in out, "after the first path, --repo is a path too (S4)", out)

    git(d, "switch", "-q", "agent")
    rc, out = tool("--", "--rev", cwd=d)
    ok(rc == 0, "file mode: a file named --rev after -- is checked", out)
    rc, out = tool("--all", "--repo", d)
    ok(rc == 1 and "trojan.c:1:" in out and "hidden-by-nul" not in out, "--all: binary files still skipped", out)

rc, out = tool("--changes")
ok(rc == 2, "--changes without a ref: usage error", out)

# Cold review 2026-12-06 of a6d6094: type changes, symlinked directories, submodules, a HEAD on
# the agent's branch, the full review list, internal errors.
with tempfile.TemporaryDirectory() as d:
    git(d, "init", "-q", "-b", "main")
    os.symlink("base.txt", os.path.join(d, "lnk"))
    write(d, "base.txt", b"ok\n")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "base")
    git(d, "switch", "-q", "-c", "agent")
    os.remove(os.path.join(d, "lnk"))
    write(d, "lnk", BAD)                                    # T: symlink -> file with RLO
    write(d, "evil/settings.json", b"{}\n")
    os.symlink("evil", os.path.join(d, ".claude"))           # a directory under another name
    write(d, "sub/x/HEAD", b"ref: refs/heads/main\n")         # an embedded repository
    write(d, "sub/.envrc", b"echo\n")
    write(d, "GEMINI.md", b"x\n")
    write(d, "rules.mk", b"x\n")
    git(d, "add", "-A")
    git(d, "update-index", "--add", "--cacheinfo", "160000,1111111111111111111111111111111111111111,mod")
    git(d, "commit", "-q", "-m", "agent")
    for how in ("main", "detached", "branch"):
        git(d, "switch", "-q", "main")
        if how == "detached":
            git(d, "switch", "-q", "--detach", "agent")
        elif how == "branch":
            git(d, "switch", "-q", "-c", "try", "agent")
        rc, out = tool("--repo", d, "--changes", "agent")
        ok(rc == 1 and "lnk:1:" in out, f"type change symlink -> file checked (HEAD {how})", out)
    ok("review before merge: .claude (symlink)" in out and "review before merge: mod (submodule)" in out,
       "symlink and submodule listed for review", out)
    for f in ("sub/x/HEAD", "sub/.envrc", "GEMINI.md", "rules.mk"):
        ok(f"review before merge: {f}" in out, f"review list from pull-exclude + build files: {f}", out)
    ok("evil/settings.json" not in out, "an ordinary path is not listed", out)
    rc, out = tool("--repo", d, "--changes", "refs/remotes/none/x")
    ok(rc == 3 and "internal error" in out, "a failing git diff is an internal error (exit 3), not findings", out)

print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
