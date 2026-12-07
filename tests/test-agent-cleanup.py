#!/usr/bin/python3 -I
"""Offline test of D-7b (`agent run` leaves no processes behind) in sandbox.sh. A podman stub runs
every `podman exec` locally in its own session (like a container process, it does not get the
host terminal's Ctrl-C), with a clean environment (only what `-e` passes), /work -> a temporary
directory. A fake `claude` leaves a background child, a child in its own session (setsid) and a
child that ignores TERM, then exits: none of them may be left after `agent run`. A process of a
parallel run on another topic, a process without a marker (like `shell`) and a process with
another run's marker survive. Written before the code (N-15)."""
# req: D-7b
import atexit
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SH = os.path.join(ROOT, "sandbox.sh")
T = os.path.realpath(tempfile.mkdtemp(prefix="agent-cleanup-test-"))
TOKEN = "d7b-" + secrets.token_hex(8)   # in the environment of every process this test starts
HOME, STUB, CBIN, WORK, PIDS = (os.path.join(T, x) for x in ("home", "bin", "cbin", "work", "pids"))
for d in (HOME, STUB, CBIN, WORK, PIDS):
    os.makedirs(d)


def environ(pid):
    try:
        with open("/proc/%d/environ" % pid, "rb") as f:
            return f.read().split(b"\0")
    except OSError:
        return None


def sweep():
    """Kill every process left by this test (its token is in their environment)."""
    tok = ("D7B_TEST_TOKEN=" + TOKEN).encode()
    for p in os.listdir("/proc"):
        if p.isdigit() and int(p) != os.getpid() and tok in (environ(int(p)) or []):
            try:
                os.kill(int(p), signal.SIGKILL)
            except OSError:
                pass


atexit.register(shutil.rmtree, T, True)
atexit.register(sweep)

# podman stub: inspect -> running; exec [-i] [-t] [-d] [-u U] [-w DIR] [-e K[=V]] CONTAINER CMD...
# runs CMD here in a new session (the container side) and waits for it (the client); a container-like
# environment; /work -> WORK in arguments and -w.
with open(os.path.join(STUB, "podman"), "w") as f:
    f.write(r'''#!/usr/bin/python3 -I
import os, sys
WORK, CBIN, HOME, TOKEN = %r, %r, %r, %r
a = sys.argv[1:]
if a[:1] == ["inspect"]:
    print("true"); sys.exit(0)
if a[:1] != ["exec"]:
    sys.exit(1)
a = a[1:]
env = {"PATH": CBIN + ":/usr/bin:/bin", "HOME": HOME, "LANG": "C", "D7B_TEST_TOKEN": TOKEN,
       "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
cwd, detach = "/work", False
def path(p):
    return WORK + p[5:] if p == "/work" or p.startswith("/work/") else p
def setenv(kv):
    k, _, v = kv.partition("=")
    if "=" in kv:
        env[k] = v
    elif k in os.environ:
        env[k] = os.environ[k]
while a and a[0].startswith("-"):
    o = a.pop(0)
    if o in ("-i", "--interactive", "-t", "--tty"):
        continue
    if o in ("-d", "--detach"):
        detach = True
    elif o in ("-u", "--user"):
        a.pop(0)
    elif o in ("-w", "--workdir"):
        cwd = a.pop(0)
    elif o in ("-e", "--env"):
        setenv(a.pop(0))
    elif o.startswith("--env="):
        setenv(o[6:])
    elif o.startswith("-e") and len(o) > 2:
        setenv(o[2:])
    elif o.startswith(("--user=", "--workdir=")):
        if o.startswith("--workdir="):
            cwd = o[10:]
    else:
        sys.stderr.write("podman stub: unknown exec option %%s\n" %% o); sys.exit(125)
if len(a) < 2:
    sys.exit(125)
cmd = [path(x) for x in a[1:]]
os.chdir(path(cwd))
import signal
signal.signal(signal.SIGINT, signal.SIG_DFL)
child = os.fork()
if child == 0:   # the container side: its own session, Ctrl-C on the host does not reach it
    os.setsid()
    try:
        os.execvpe(cmd[0], cmd, env)
    except OSError as e:
        sys.stderr.write("podman stub: %%s\n" %% e); os._exit(127)
if detach:
    sys.exit(0)
st = os.waitpid(child, 0)[1]   # the client: dies on Ctrl-C, the exec session goes on
sys.exit(os.WEXITSTATUS(st) if os.WIFEXITED(st) else 128 + os.WTERMSIG(st))
''' % (WORK, CBIN, HOME, TOKEN))
os.chmod(os.path.join(STUB, "podman"), 0o755)

# fake claude: the task (last argument, after "Task: ") picks what it does; it records its marker
# and the pids of its children in PIDS/<topic>-<name> (written by the process itself: $$)
with open(os.path.join(CBIN, "claude"), "w") as f:
    f.write(r'''#!/bin/bash
P=%s
msg=${!#}; task=${msg##*Task: }; topic=${PWD##*/}
echo "$topic ${AGNT_SNBX_RUN-<none>}" >> "$P/markers"
echo $$ > "$P/$topic-agent"
bg() {  # bg NAME [setsid] [noterm]: a child that writes its own pid, then sleeps long
    local name=$1 pre= trapc=
    [ "${2-}" = setsid ] && pre=setsid
    [ "${3-}" = noterm ] && trapc='trap "" TERM;'
    $pre bash -c "$trapc"' echo $$ > "$0"; exec sleep 3000' "$P/$topic-$name" </dev/null >/dev/null 2>&1 &
}
waitpids() {
    for n; do for _ in $(seq 100); do [ -s "$P/$topic-$n" ] && break; sleep 0.05; done; done
    for n; do kill -0 "$(cat "$P/$topic-$n")" 2>/dev/null && echo alive >> "$P/$topic-$n.ok"; done
}
case $task in
leave) bg bg; bg sid setsid; bg noterm '' noterm; waitpids bg sid noterm; echo "left three"; exit 0 ;;
fail) bg bg; waitpids bg; echo "failed"; exit 3 ;;
hold) bg bg; waitpids bg
    for _ in $(seq 600); do [ -e "$P/release" ] && break; sleep 0.1; done; exit 0 ;;
hang) bg bg; waitpids bg; sleep 300; exit 0 ;;
*) echo "nothing left"; exit 0 ;;
esac
''' % PIDS)
os.chmod(os.path.join(CBIN, "claude"), 0o755)

ENV = {"PATH": STUB + ":/usr/bin:/bin", "HOME": HOME, "XDG_RUNTIME_DIR": T, "LANG": "C",
       "D7B_TEST_TOKEN": TOKEN,
       "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
fails = 0


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + extra))
    fails += 0 if cond else 1


def run(*cmd, cwd=T):
    r = subprocess.run(list(cmd), cwd=cwd, env=ENV, capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr


def pid_of(topic, name):
    try:
        return int(open(os.path.join(PIDS, "%s-%s" % (topic, name))).read())
    except (OSError, ValueError):
        return None


def alive(pid):
    """A live (not zombie) process of this test with that pid."""
    if pid is None or ("D7B_TEST_TOKEN=" + TOKEN).encode() not in (environ(pid) or []):
        return False
    try:
        return open("/proc/%d/stat" % pid).read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def gone(pids, wait=2.0):
    """The processes are gone (a short wait only for the kernel/init to reap a killed one)."""
    end = time.time() + wait
    while any(alive(p) for p in pids) and time.time() < end:
        time.sleep(0.05)
    return not any(alive(p) for p in pids)


def was_alive(topic, *names):
    return all(os.path.exists(os.path.join(PIDS, "%s-%s.ok" % (topic, n))) for n in names)


def count_line(out, n):
    """A line of ours that says n leftover processes were stopped (exact wording is free)."""
    return any(re.search(r"\b%d\b" % n, ln) and re.search(r"process|leftover", ln, re.I)
               for ln in out.splitlines())


REPO = os.path.join(T, "repo")
run("git", "init", "-q", "-b", "master", REPO)
run("git", "-C", REPO, "commit", "-q", "--allow-empty", "-m", "base")
SB = os.path.join(T, "sb")
rc, out = run(SH, "new", SB, "--name", "alpha", "--repo", REPO)
assert rc == 0, out
MAIN = os.path.join(WORK, "main")
run("git", "clone", "-q", REPO, MAIN)
run("git", "-C", MAIN, "branch", "host/master", "origin/master")

# a process outside any run (like `shell` or the entrypoint) and one with another run's marker
outside = subprocess.Popen(["sleep", "3000"], env=dict(ENV), start_new_session=True)
decoy = subprocess.Popen(["sleep", "3000"], env=dict(ENV, AGNT_SNBX_RUN="t1-decoy"), start_new_session=True)

# a parallel run on another topic: its agent keeps running (and has a child) while t1 runs
par = subprocess.Popen([SH, "agent", "run", "par", "hold", "-C", SB], env=ENV, cwd=T,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
end = time.time() + 30
while not was_alive("par", "bg") and time.time() < end and par.poll() is None:
    time.sleep(0.05)
ok(was_alive("par", "bg"), "setup: the parallel run's agent started a child", str(os.listdir(PIDS)))

# t1: the agent leaves a background child, a setsid child and a TERM-ignoring child, then exits
t0 = time.time()
rc, out = run(SH, "agent", "run", "t1", "leave", "-C", SB)
took = time.time() - t0
ok(rc == 0 and "exit 0" in out, "agent run t1 works", out)
ok(was_alive("t1", "bg", "sid", "noterm"), "setup: all three children ran when the agent exited",
   str(sorted(os.listdir(PIDS))))
for name in ("bg", "sid", "noterm"):
    ok(gone([pid_of("t1", name)], wait=0.5), "t1: no %s child left after agent run" % name,
       "pid %s still running" % pid_of("t1", name))
ok(gone([pid_of("t1", "agent")], wait=0.5), "t1: the agent itself is gone")
ok(count_line(out, 3), "the output says 3 leftover processes were stopped", out)

# others are not touched
ok(alive(pid_of("par", "bg")), "a child of the parallel run on another topic survives")
ok(alive(pid_of("par", "agent")), "the parallel run's agent survives")
ok(alive(outside.pid), "a process without a run marker (shell, entrypoint) survives")
ok(alive(decoy.pid), "a process with another run's marker (same topic prefix) survives")

# the parallel run ends: its own child is stopped then
open(os.path.join(PIDS, "release"), "w").close()
try:
    pout = par.communicate(timeout=60)[0]
except subprocess.TimeoutExpired:
    par.kill()
    pout = par.communicate()[0]
ok(par.returncode == 0, "parallel run par works", pout)
ok(gone([pid_of("par", "bg")], wait=0.5), "par: its child is gone after its agent run", pout)
ok(count_line(pout, 1), "the output of par says 1 leftover process was stopped", pout)

# a failing agent: its child is stopped too
rc, out = run(SH, "agent", "run", "f1", "fail", "-C", SB)
ok(was_alive("f1", "bg"), "setup: the failing agent started a child")
ok(gone([pid_of("f1", "bg")], wait=0.5), "f1: a failed agent leaves no child", out)

# nothing left: 0 is not printed
rc, out = run(SH, "agent", "run", "c1", "clean", "-C", SB)
ok(rc == 0 and "exit 0" in out, "agent run c1 works", out)
ok(not any(re.search(r"process|leftover", ln, re.I) for ln in out.splitlines()),
   "no leftovers: no line about stopped processes", out)

# every process of a run carries AGNT_SNBX_RUN=<topic>-<random>, a new value per run
marks = [ln.split() for ln in open(os.path.join(PIDS, "markers")).read().splitlines()]
ok(all(len(m) == 2 and re.fullmatch(re.escape(m[0]) + r"-[A-Za-z0-9]+", m[1]) for m in marks)
   and len({m[1] for m in marks}) == len(marks), "each run's agent has its own AGNT_SNBX_RUN=<topic>-<random>",
   str(marks))

# interrupted (Ctrl-C to agent run): the agent and its child are stopped as well
hang = subprocess.Popen([SH, "agent", "run", "i1", "hang", "-C", SB], env=ENV, cwd=T,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
end = time.time() + 30
while not was_alive("i1", "bg") and time.time() < end and hang.poll() is None:
    time.sleep(0.05)
ok(was_alive("i1", "bg"), "setup: the hanging agent started a child")
os.killpg(hang.pid, signal.SIGINT)
returned = True
try:
    hout = hang.communicate(timeout=30)[0]
except subprocess.TimeoutExpired:
    returned = False
    hang.kill()
    hout = hang.communicate()[0]
ok(returned and hang.returncode != 0 and gone([pid_of("i1", "agent"), pid_of("i1", "bg")], wait=0.5),
   "interrupted agent run returns within 30 s (%s, rc %s), neither the agent nor its child is left"
   % ("returned" if returned else "timed out", hang.returncode), hout)

ok(took < 60, "t1 took %.1f s (TERM, then KILL after 5 s)" % took)
ok(alive(outside.pid) and alive(decoy.pid), "processes outside the runs still survive at the end")
sweep()
print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
