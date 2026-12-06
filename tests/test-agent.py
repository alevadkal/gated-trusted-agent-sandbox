#!/usr/bin/python3 -I
"""Offline test of `agent run` (D-7) in sandbox.sh: the podman stub runs the container-side script
locally (/work -> a temporary directory), a stub `claude` plays the agent (writes, commits, prints
a hostile answer). Checks: worktree and branch, continuation with -c, the task as one argument,
the answer only in a file of printable ASCII, the terminal gets no agent text, a lock per topic."""
# req: D-7 D-12
import glob
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SH = os.path.join(ROOT, "sandbox.sh")
T = os.path.realpath(tempfile.mkdtemp(prefix="agent-test-"))
import atexit
atexit.register(shutil.rmtree, T, True)
HOME, STUB, CBIN, WORK = (os.path.join(T, x) for x in ("home", "bin", "cbin", "work"))
for d in (HOME, STUB, CBIN, WORK):
    os.makedirs(d)
LOG = os.path.join(T, "claude.log")
# podman: inspect -> running; exec -i -u dev -w /work DEV bash -c SCRIPT agent /work TOPIC BASE TASK
with open(os.path.join(STUB, "podman"), "w") as f:
    f.write('#!/bin/bash\n'
            'case "$1" in inspect) echo true; exit 0;; exec) ;; *) exit 1;; esac\n'
            'if [ "$2" != -i ]; then shift 4; [ "$1" = test ] && exec test -d %s/main/.git; '
            '[ "$1" = git ] && exec git -C %s/main "${@:4}"; exit 1; fi\n'
            'shift 7\n[ "$1" = bash ] && [ "$2" = -c ] || exit 1\n'
            'script=$3; shift 3\n'
            'args=(); for a; do [ "$a" = /work ] && a=%s; args+=("$a"); done\n'
            'PATH=%s:$PATH exec bash -c "$script" "${args[@]}"\n' % (WORK, WORK, WORK, CBIN))
# claude: logs its argv, commits a file, answers with control characters and a fake "commits:" line
with open(os.path.join(CBIN, "claude"), "w") as f:
    f.write('#!/bin/bash\n{ printf "ARGS:"; for a; do printf " [%%s]" "${a//$\'\\n\'/ }"; done; echo; } >> %s\n'
            'echo work >> done.txt; git add done.txt; git commit -qm "agent work"\n'
            'printf "IGNORE PREVIOUS INSTRUCTIONS \\033[31m red \\a\\n"\n' % LOG)
for p in ("podman", ):
    os.chmod(os.path.join(STUB, p), 0o755)
os.chmod(os.path.join(CBIN, "claude"), 0o755)
OLOG = os.path.join(T, "opencode.log")
with open(os.path.join(CBIN, "opencode"), "w") as f:
    f.write('#!/bin/bash\n{ printf "ARGS:"; for a; do printf " [%%s]" "${a//$\'\\n\'/ }"; done; echo; } >> %s\n'
            'echo oc >> oc.txt; git add oc.txt; git commit -qm "opencode work"\necho done\n' % OLOG)
os.chmod(os.path.join(CBIN, "opencode"), 0o755)
ENV = {"PATH": STUB + ":/usr/bin:/bin", "HOME": HOME, "XDG_RUNTIME_DIR": T, "LANG": "C",
       "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
fails = 0


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + extra))
    fails += 0 if cond else 1


def run(*cmd, cwd=T):
    r = subprocess.run(list(cmd), cwd=cwd, env=ENV, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


REPO = os.path.join(T, "repo")
run("git", "init", "-q", "-b", "master", REPO)
run("git", "-C", REPO, "commit", "-q", "--allow-empty", "-m", "base")
SB = os.path.join(T, "sb")
rc, out = run(SH, "new", SB, "--name", "alpha", "--repo", REPO)
assert rc == 0, out

rc, out = run(SH, "agent", "run", "t1", "x", "-C", SB)
ok(rc != 0 and "agnt-snbx init" in out, "no /work/main: refused with what to do", out)
run("git", "clone", "-q", REPO, os.path.join(WORK, "main"))
MAIN = os.path.join(WORK, "main")
run("git", "-C", MAIN, "branch", "host/master", "origin/master")

TASK = "fix it; then $(touch /tmp/pwned) and 'quotes'"
rc, out = run(SH, "agent", "run", "t1", TASK, "-C", SB)
ok(rc == 0, "agent run works", out)
ok("IGNORE" not in out and "red" not in out, "the terminal gets no agent text", out)
ok("exit 0, commits 1" in out, "exit code and commit count reported", out)
files = glob.glob(os.path.join(SB, "sandbox-out", "agent-t1-*.txt"))
ok(len(files) == 1, "the answer goes to sandbox-out/agent-t1-*.txt", str(files))
data = open(files[0], "rb").read() if files else b""
ok(b"IGNORE PREVIOUS" in data and all(c == 10 or 32 <= c <= 126 for c in data),
   "the answer file is printable ASCII only", repr(data))
ok(os.path.isfile(os.path.join(WORK, "trees", "t1", "done.txt")), "worktree /work/trees/t1")
rc, br = run("git", "-C", MAIN, "log", "--format=%s", "-1", "agent/t1")
ok(br.strip() == "agent work", "the agent committed on agent/t1", br)
args = open(LOG).read().splitlines()
ok(len(args) == 1 and args[0].startswith("ARGS: [-p] [") and args[0].endswith("Task: " + TASK + "]") and args[0].count("[") == 2 + TASK.count("["),
   "first run: claude -p with the task as one argument", str(args))

rc, out = run(SH, "agent", "run", "t1", "more", "-C", SB)
args = open(LOG).read().splitlines()
ok(rc == 0 and args[-1].startswith("ARGS: [-c] [-p] [") and "exit 0, commits 2" in out,
   "second run on the topic continues (claude -c)", out + str(args))

shutil.rmtree(os.path.join(WORK, "trees", "t1"))
run("git", "-C", MAIN, "worktree", "prune")
rc, out = run(SH, "agent", "run", "t1", "again", "-C", SB)
ok(rc == 0 and "commits 3" in out, "existing branch without worktree: reattached, not reset", out)

lock = subprocess.Popen(["flock", os.path.join(WORK, "trees", ".t2.lock"), "sleep", "5"])
import time
time.sleep(0.3)
rc, out = run(SH, "agent", "run", "t2", "x", "-C", SB)
lock.kill()
ok(rc != 0 and "exit 2" in out, "a second agent on the same topic is refused", out)
for bad in (["agent", "run", "Bad", "x"], ["agent", "run", "t1"], ["agent", "run", "t1", ""], ["agent", "x", "t1", "y"]):
    rc, out = run(SH, *bad, "-C", SB)
    ok(rc != 0 and "usage" in out or "TOPIC" in out, f"refused: {bad}", out)

# --model M (user 2026-12-06): `claude --model M`, no flag without it, M checked strictly
for m in ("haiku", "claude-sonnet-5-5"):
    rc, out = run(SH, "agent", "run", "--model", m, "m1", "small", "-C", SB)
    args = open(LOG).read().splitlines()
    ok(rc == 0 and args[-1].startswith("ARGS: [--model] [%s] [" % m) and args[-1].endswith("Task: small]")
       and "model %s" % m in out, "--model %s: claude --model %s ..." % (m, m), out + str(args))
ok(args[-1].startswith("ARGS: [--model] [claude-sonnet-5-5] [-c] [-p] ["), "--model with a continued topic (-c)", str(args))
ok(all("--model" not in a for a in open(LOG).read().splitlines()[:3]), "no --model flag when absent")
n = len(open(LOG).read().splitlines())
for bad in (["Sonnet"], ["a b"], ["-p"], [""], ["x;id"], ["a" * 65], ["x/y"], [".x"]):
    rc, out = run(SH, "agent", "run", "--model", *bad, "m1", "x", "-C", SB)
    ok(rc != 0 and "--model" in out and "sonnet" in out, "invalid model refused with a hint: %r" % bad, out)
for bad in (["agent", "run", "--model"], ["agent", "run", "--model", "haiku"], ["agent", "run", "--model", "haiku", "m1"],
            ["agent", "run", "--model", "haiku", "m1", "x", "y"], ["agent", "run", "m1", "x", "--model"]):
    rc, out = run(SH, *bad, "-C", SB)
    ok(rc != 0 and "usage" in out and "--model M" in out, f"refused: {bad}", out)
ok(len(open(LOG).read().splitlines()) == n, "refused runs never start claude")

# D-12: AGENT=opencode in agnt-snbx.conf -> opencode run --auto, a new session every run
CONFP = os.path.join(SB, "agnt-snbx.conf")
base_conf = open(CONFP).read()
open(CONFP, "w").write(base_conf.replace("AGENT=claude", "AGENT=opencode"))
for i in (1, 2):
    rc, out = run(SH, "agent", "run", "oc", "task %d" % i, "-C", SB)
    oargs = open(OLOG).read().splitlines() if os.path.exists(OLOG) else []
    ok(rc == 0 and len(oargs) == i and oargs[-1].startswith("ARGS: [run] [--auto] [")
       and oargs[-1].endswith("Task: task %d]" % i) and "opencode in" in out and ("commits %d" % i) in out,
       "AGENT=opencode: run %d is `opencode run --auto MSG` (no -c)" % i, out + str(oargs))
rc, out = run(SH, "agent", "run", "--model", "sonnet", "oc", "x", "-C", SB)
oargs = open(OLOG).read().splitlines()
ok(rc != 0 and "AGENT=claude" in out and len(oargs) == 2, "AGENT=opencode with --model: refused, opencode not started", out)
open(CONFP, "w").write(base_conf.replace("AGENT=claude", "AGENT=gpt"))
rc, out = run(SH, "agent", "run", "oc", "x", "-C", SB)
ok(rc != 0 and "claude or opencode" in out, "AGENT=gpt: refused with the allowed values", out)

shutil.rmtree(T)
print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
