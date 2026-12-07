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

# X-18 (docs review 2026-12-07, D10): the HOST CODE list after G-0. In the engine repo (--engine)
# a changed file that runs on the host, or anything under container/ (built into the image as
# root or run as root in a container), is marked with the line
# "HOST CODE (runs on the host or as root in a sandbox): PATH"; a doc is not.
# req: X-18
NEW_LINE = "HOST CODE (runs on the host or as root in a sandbox): "
HOST_PATHS = ["host/task/task-hook", "install.sh", "sandbox.sh", "tools/check-text.py",
              ".githooks/pre-commit", "compose.yaml", ".claude/settings.json"]
CONTAINER_PATHS = ["container/check-root.sh", "container/no-sudo", "container/harden.sh",
                   "container/Dockerfile.base", "container/netguard/rules.sh", "container/entrypoint.sh",
                   "container/agents/AGENTS.md", "container/capture/pipewire.conf.d/10-x.conf"]
PLAIN_PATHS = ["docs/x.md", "README.md", "tests/test-x.py"]
with tempfile.TemporaryDirectory() as d:
    git(d, "init", "-q", "-b", "main")
    for p in HOST_PATHS + CONTAINER_PATHS + PLAIN_PATHS:
        write(d, p, b"old\n")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "base")
    git(d, "switch", "-q", "-c", "agent")
    for p in HOST_PATHS + CONTAINER_PATHS + PLAIN_PATHS:
        write(d, p, b"new\n")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "agent")
    git(d, "switch", "-q", "main")
    rc, out = tool("--repo", d, "--engine", "--changes", "agent")
    lines = out.splitlines()
    ok(rc == 0, "X-18: --engine --changes with only clean text files: exit 0", out)
    for p in ("container/check-root.sh", "container/no-sudo"):
        ok(NEW_LINE + p in lines, f"X-18: a changed {p} is marked HOST CODE (row test)", out)
    ok(not any("docs/x.md" in l and "HOST CODE" in l for l in lines),
       "X-18: a changed docs/x.md is not marked HOST CODE (row test)", out)
    for p in CONTAINER_PATHS:
        ok(NEW_LINE + p in lines, f"X-18: everything under container/ is HOST CODE: {p}", out)
    for p in HOST_PATHS:
        ok(NEW_LINE + p in lines, f"X-18: host code keeps its mark, in the new wording: {p}", out)
    for p in PLAIN_PATHS:
        ok(not any(p in l and "HOST CODE" in l for l in lines), f"X-18: not host code: {p}", out)
    ok(sum(l.startswith(NEW_LINE) for l in lines) == len(HOST_PATHS + CONTAINER_PATHS),
       "X-18: exactly one HOST CODE line per marked path", out)
    ok("after ./install.sh" not in out, "X-18: the old HOST CODE wording is gone", out)
    rc, out = tool("--repo", d, "--changes", "agent")
    ok(rc == 0 and "HOST CODE" not in out, "X-18: without --engine (a project repo) nothing is HOST CODE", out)


# N-17: tests/host/* run on the host (tools/test-all runs them there), so a change to them is HOST
# CODE; tests/test-*.py run in the test container and are not. Both other paths stay unmarked.
# req: N-17 X-18
with tempfile.TemporaryDirectory() as d:
    N17 = ["tests/host/x.py", "tests/host/test-x.py", "tests/test-x.py", "tests/manual/x.sh"]
    git(d, "init", "-q", "-b", "main")
    for p in N17:
        write(d, p, b"old\n")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "base")
    git(d, "switch", "-q", "-c", "agent")
    for p in N17:
        write(d, p, b"new\n")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "agent")
    git(d, "switch", "-q", "main")
    rc, out = tool("--repo", d, "--engine", "--changes", "agent")
    lines = out.splitlines()
    for p in ("tests/host/x.py", "tests/host/test-x.py"):
        ok(NEW_LINE + p in lines, f"N-17: a changed {p} is marked HOST CODE", out)
    ok(not any("tests/test-x.py" in l and "HOST CODE" in l for l in lines),
       "N-17: a changed tests/test-x.py (runs in the test container) is not HOST CODE", out)
    ok(sum(l.startswith(NEW_LINE) for l in lines) == 2, "N-17: exactly the two tests/host/ files are marked", out)

print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
