#!/usr/bin/python3 -I
"""Offline test of G-0b, part `agnt-snbx task freeze` / `task thaw` (user decision 2026-12-07: the
pause is the same everywhere): they act on the task container exactly as freeze/thaw on a sandbox
(flag ~/.local/state/agnt-snbx/frozen/task; `task up` refuses and names `task thaw`, `task check`
says frozen, only `task thaw` clears the flag; sandbox thaw and task thaw do
not touch each other's flag). Same fakes as tests/test-host-no-gate.py: podman, systemctl,
systemd-run and ip are stubs, HOME and XDG_RUNTIME_DIR are temporary; nothing outside the temp dir
is touched (N-13). G-0d (no root command): `root` and `task root` are refused in every freeze state
(frozen, unpaused behind the back, thawed), with no podman exec."""
# req: G-0b G-0d
import atexit
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SH = os.path.join(ROOT, "sandbox.sh")
T = os.path.realpath(tempfile.mkdtemp(prefix="tfreeze-test-"))
atexit.register(shutil.rmtree, T, True)
HOME, STUB, ST, RUN = (os.path.join(T, x) for x in ("home", "bin", "state", "run"))
LOG = os.path.join(T, "podman.jsonl")       # one JSON argv per podman call
SLOG = os.path.join(T, "units.log")         # systemctl / systemd-run calls
for d in (HOME, STUB, ST, RUN):
    os.makedirs(d)

# podman stub. ST/<container>: "running" or "paused" (absent: no such container). ST/exec-rc: the
# exit code of `exec`. A paused container refuses exec like real podman (exit 125).
PODMAN = r'''#!/usr/bin/python3 -I
import json, os, re, sys
ST, LOG = %(st)r, %(log)r
a = sys.argv[1:]
with open(LOG, "a") as f:
    f.write(json.dumps(a) + "\n")
def state(n):
    try:
        with open(os.path.join(ST, n)) as f:
            return f.read().strip()
    except OSError:
        return None
def setstate(n, s):
    with open(os.path.join(ST, n), "w") as f:
        f.write(s)
def names(args):
    return [x for x in args if x.startswith("agnt-snbx-")]
if a and a[0] == "container" and len(a) > 1:
    a = a[1:]
cmd = a[0] if a else ""
if cmd == "inspect":
    fmt, rest, i = None, [], 1
    while i < len(a):
        if a[i] in ("-f", "--format") and i + 1 < len(a):
            fmt = a[i + 1]; i += 2; continue
        if a[i].startswith("--format="):
            fmt = a[i][9:]; i += 1; continue
        rest.append(a[i]); i += 1
    outs = []
    for n in names(rest) or rest:
        s = state(n)
        if s is None:
            sys.stderr.write("Error: no such object: %%s\n" %% n); sys.exit(125)
        paused = s == "paused"
        st = {"Status": s, "Running": True, "Paused": paused}
        ng = re.sub(r"-dev$", "-netguard", n)
        info = {"Id": "id-" + n, "Name": n, "State": st,
                "HostConfig": {"NetworkMode": "container:id-" + ng}}
        if fmt is None:
            outs.append(info); continue
        o = fmt
        o = o.replace("{{.State.Paused}}", "true" if paused else "false")
        o = o.replace("{{.State.Running}}", "true")
        o = o.replace("{{.State.Status}}", s)
        o = o.replace("{{.Id}}", info["Id"])
        o = o.replace("{{.HostConfig.NetworkMode}}", info["HostConfig"]["NetworkMode"])
        o = o.replace("{{json .State}}", json.dumps(st))
        o = re.sub(r"\{\{[^}]*\}\}", "", o)
        print(o)
    if fmt is None:
        print(json.dumps(outs))
    sys.exit(0)
if cmd == "exists":
    sys.exit(0 if state(a[1]) else 1)
if a[:2] == ["volume", "exists"]:
    sys.exit(1)
if cmd == "pause":
    n = names(a)[0]
    if state(n) != "running":
        sys.stderr.write("Error: %%s is not running\n" %% n); sys.exit(125)
    setstate(n, "paused"); sys.exit(0)
if cmd == "unpause":
    n = names(a)[0]
    if state(n) != "paused":
        sys.stderr.write("Error: %%s is not paused\n" %% n); sys.exit(125)
    setstate(n, "running"); sys.exit(0)
if cmd == "exec":
    for n in names(a):
        if state(n) == "paused":
            sys.stderr.write("Error: container is paused\n"); sys.exit(125)
        break
    try:
        with open(os.path.join(ST, "exec-rc")) as f:
            sys.exit(int(f.read()))
    except OSError:
        sys.exit(0)
sys.exit(0)
''' % {"st": ST, "log": LOG}
UNITS = '#!/bin/sh\necho "$(basename "$0") $*" >> "%s"\ncase "$*" in *is-active*agnt-snbx-auth-watch*) exit 0;; esac\ncase "$1 $2" in "--user is-active") exit 3;; esac\nexit 0\n' % SLOG
IP = "#!/bin/sh\necho '2: eth0    inet 192.0.2.7/24 brd 192.0.2.255 scope global eth0'\n"
for tool, text in (("podman", PODMAN), ("systemctl", UNITS), ("systemd-run", UNITS), ("ip", IP)):
    with open(os.path.join(STUB, tool), "w") as f:
        f.write(text)
    os.chmod(os.path.join(STUB, tool), 0o755)
ENV = {"PATH": STUB + ":/usr/bin:/bin", "HOME": HOME, "XDG_RUNTIME_DIR": RUN, "LANG": "C",
       "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
fails = 0


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + str(extra)[-3000:]))
    fails += 0 if cond else 1


def run(*args, cwd=T, stdin="", timeout=60):
    """sandbox.sh ARGS; returns rc, output, podman calls (argv lists), unit calls (text)."""
    for p in (LOG, SLOG):
        open(p, "w").close()
    p = subprocess.Popen([SH, *args], cwd=cwd, env=ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        out, _ = p.communicate(stdin, timeout=timeout)
        rc = p.returncode
    except subprocess.TimeoutExpired:      # e.g. a console loop: killed with its children
        os.killpg(p.pid, signal.SIGKILL)
        out, _ = p.communicate()
        rc, out = -1, out + f"\n[test: killed after {timeout} s]"     # never counts as a refusal
    with open(LOG) as f:
        calls = [json.loads(l) for l in f if l.strip()]
    with open(SLOG) as f:
        units = f.read()
    return rc, out, calls, units


def setstate(name, s):
    p = os.path.join(ST, name)
    if s is None:
        if os.path.exists(p):
            os.remove(p)
    else:
        with open(p, "w") as f:
            f.write(s)


def getstate(name):
    try:
        with open(os.path.join(ST, name)) as f:
            return f.read().strip()
    except OSError:
        return None


def exec_rc(n):
    with open(os.path.join(ST, "exec-rc"), "w") as f:
        f.write(str(n))


def user0(opts):
    """podman exec options select user 0 (-u 0, --user 0, --user=0, -u=0, -u0; 0, 0:0 or root)."""
    ids = ("0", "0:0", "root")
    for i, o in enumerate(opts):
        if o in ("-u", "--user") and i + 1 < len(opts) and opts[i + 1] in ids:
            return True
        if any(o == p + v for p in ("--user=", "-u=", "-u") for v in ids):
            return True
    return False


def root_execs(calls, ctr):
    """podman exec calls into CTR as user 0: list of (options before CTR, argv after CTR)."""
    out = []
    for c in calls:
        if c[:1] == ["container"]:
            c = c[1:]
        if c[:1] == ["exec"] and ctr in c:
            i = c.index(ctr)
            if user0(c[1:i]):
                out.append((c[1:i], c[i + 1:]))
    return out


def execs(calls):
    return [c for c in calls if c[:1] == ["exec"] or c[:2] == ["container", "exec"]]


def snapshot():
    """Every file (not directory) under T except the stubs' own files (state, logs, bin)."""
    skip = {ST, STUB, LOG, SLOG}
    paths = set()
    for d, dirs, files in os.walk(T):
        dirs[:] = [x for x in dirs if os.path.join(d, x) not in skip]
        for x in files + [y for y in dirs if os.path.islink(os.path.join(d, y))]:
            p = os.path.join(d, x)
            if p not in skip:
                paths.add(p)
    return paths



SB = os.path.join(T, "sb")
rc, out, _, _ = run("new", SB, "--name", "gz")
ok(rc == 0, "new creates the test sandbox", out)
CONF = os.path.join(SB, "agnt-snbx.conf")
with open(CONF) as f:
    conf0 = f.read()
with open(CONF, "w") as f:
    f.write("".join(l + "\n" for l in conf0.splitlines() if not l.startswith(("MODE=", "CLAUDE_AUTH="))) + "CLAUDE_AUTH=none\n")
DEV, TASK = "agnt-snbx-gz-dev", "agnt-snbx-task"
FD = os.path.join(HOME, ".local", "state", "agnt-snbx", "frozen")
TFLAG, DFLAG = os.path.join(FD, "task"), os.path.join(FD, "gz")


def ls():
    return sorted(os.listdir(FD)) if os.path.isdir(FD) else "no flag dir"


def calls_of(calls, verb):
    """podman calls `verb ARGS` (also `container verb`), as the list of ARGS."""
    return [c[c.index(verb) + 1:] for c in calls if verb in c[:2]]


def pauses(calls, verb, ctr):
    return [a for a in calls_of(calls, verb) if ctr in a]


def lifecycle(calls):
    """calls that would start or build something (compose up, build, run, start, create)."""
    return [c for c in calls if any(w in c for w in ("up", "build", "run", "start", "create"))
            and "unpause" not in c and "pause" not in c]


def known(out):
    """the output is not the 'unknown task subcommand' usage of an engine without task freeze/thaw."""
    return "freeze" in out and "thaw" in out


def reset():
    for p in (TFLAG, DFLAG):
        if os.path.lexists(p):
            os.remove(p)
    setstate(DEV, "running")
    setstate(TASK, "running")
    exec_rc(0)


# ---- (1) task freeze ------------------------------------------------------------------------------
reset()
rc, out, calls, units = run("task", "freeze", cwd=T)
ok(rc == 0, "task freeze: exit 0", out)  # req: G-0b
ok(len(pauses(calls, "pause", TASK)) == 1 and getstate(TASK) == "paused",
   "task freeze pauses the task container (podman pause agnt-snbx-task)", (out, calls))  # req: G-0b
ok(os.path.lexists(TFLAG), "task freeze sets the flag ~/.local/state/agnt-snbx/frozen/task", ls())  # req: G-0b
ok(getstate(DEV) == "running" and not pauses(calls, "pause", DEV) and not os.path.lexists(DFLAG),
   "task freeze does not pause or flag the sandbox dev container", (calls, getstate(DEV)))  # req: G-0b
ok("frozen" in out.lower() and "task thaw" in out, "task freeze says frozen and how to lift it (task thaw)", out)  # req: G-0b
ok("systemd-run" not in units and not [c for c in calls if "exec" in c[:2]], "task freeze starts no unit and runs nothing in the container", (units, calls))  # req: G-0b
# freeze again: already paused, flag stays, no second pause, exit 0
rc, out, calls, _ = run("task", "freeze", cwd=T)
ok(rc == 0 and not pauses(calls, "pause", TASK) and os.path.lexists(TFLAG) and getstate(TASK) == "paused",
   "task freeze twice: still paused, flag kept, no second podman pause, exit 0", (rc, out, calls))  # req: G-0b
# works from any directory (the task container is engine-wide, not tied to a sandbox directory)
reset()
rc, out, calls, _ = run("task", "freeze", cwd=SB)
ok(rc == 0 and getstate(TASK) == "paused" and os.path.lexists(TFLAG), "task freeze inside a sandbox directory acts on the task container, not on dev", (out, calls))  # req: G-0b
ok(getstate(DEV) == "running" and not os.path.lexists(DFLAG), "task freeze inside a sandbox directory leaves dev and its flag alone", (getstate(DEV), calls))  # req: G-0b

# ---- (2) while frozen: task up, task check, task root (refused always, G-0d), task shell ---------------------------------
reset()
run("task", "freeze", cwd=T)
rc, out, calls, _ = run("task", "up", cwd=T)
ok(rc != 0, "task up refuses while frozen (non-zero exit)", (rc, out))  # req: G-0b
ok("frozen" in out.lower() and "task thaw" in out, "task up names `task thaw` and says frozen", out)  # req: G-0b
ok(not lifecycle(calls) and not calls_of(calls, "unpause") and getstate(TASK) == "paused",
   "task up while frozen: nothing built or started, no unpause", calls)  # req: G-0b
ok(os.path.lexists(TFLAG), "task up keeps the flag", ls())  # req: G-0b
rc, out, calls, _ = run("task", "check", cwd=T)
ok("frozen" in out.lower() and rc != 0, "task check says frozen and fails", (rc, out))  # req: G-0b
ok(not execs(calls) and not calls_of(calls, "unpause") and getstate(TASK) == "paused",
   "task check while frozen runs nothing in the container and does not unpause", calls)  # req: G-0b
os.makedirs(FD, exist_ok=True)      # by hand: the root check must not depend on the new commands
open(TFLAG, "a").close()
rc, out, calls, _ = run("task", "root", "--", "id", cwd=T)
ok(rc != 0 and not execs(calls), "task root refused while the flag is set, no podman exec", (out, calls))  # req: G-0d
setstate(TASK, "running")      # unpaused behind the engine's back: the flag still says frozen
rc, out, calls, _ = run("task", "check", cwd=T)
ok("frozen" in out.lower() and not execs(calls), "task check says frozen by the flag also when the container was unpaused meanwhile", (out, calls))  # req: G-0b
rc, out, calls, _ = run("task", "up", cwd=T)
ok(rc != 0 and "frozen" in out.lower() and not lifecycle(calls) and os.path.lexists(TFLAG),
   "task up refuses by the flag also when the container was unpaused meanwhile, flag kept", (rc, out, calls))  # req: G-0b
rc, out, calls, _ = run("task", "root", "--", "id", cwd=T)
ok(rc != 0 and not execs(calls), "task root refused also when the container was unpaused meanwhile, no podman exec", (out, calls))  # req: G-0d
# a sandbox's own freeze state is independent: dev of gz is not frozen, up/check of the sandbox work
rc, out, calls, _ = run("check", cwd=SB)
ok("frozen" not in out.lower(), "check of a sandbox says nothing about frozen while only the task flag is set", out)  # req: G-0b
rc, out, calls, _ = run("root", "--", "id", cwd=SB)
ok(rc != 0 and not execs(calls) and not root_execs(calls, DEV), "root in a sandbox (not frozen) is refused, no podman exec (G-0d: no root command)", (out, calls))  # req: G-0d
rc, out, calls, _ = run("up", cwd=SB)
ok("frozen" not in out.lower(), "up of a sandbox is not refused while only the task flag is set", out)  # req: G-0b

# ---- (3) task thaw ------------------------------------------------------------------------------
reset()
run("task", "freeze", cwd=T)
was_set = os.path.lexists(TFLAG)
rc, out, calls, _ = run("task", "thaw", cwd=T)
ok(rc == 0, "task thaw: exit 0", out)  # req: G-0b
ok(len(pauses(calls, "unpause", TASK)) == 1 and getstate(TASK) == "running",
   "task thaw unpauses the task container (podman unpause agnt-snbx-task)", (out, calls))  # req: G-0b
ok(was_set and not os.path.lexists(TFLAG), "task thaw removes the flag frozen/task (set by task freeze before)", (was_set, ls()))  # req: G-0b
ok("thawed" in out.lower() or "unpaused" in out.lower(), "task thaw says what it did", out)  # req: G-0b
rc, out, calls, _ = run("task", "check", cwd=T)
ok("frozen" not in out.lower(), "task check after task thaw: not frozen", out)  # req: G-0b
rc, out, calls, _ = run("task", "root", "--", "id", cwd=T)
ok(rc != 0 and not execs(calls) and not root_execs(calls, TASK), "task root is refused also after task thaw, no podman exec (G-0d: no root command)", (out, calls))  # req: G-0d
rc, out, calls, _ = run("task", "up", cwd=T)
ok("frozen" not in out.lower(), "task up after task thaw: not refused as frozen", out)  # req: G-0b
# thaw when not frozen and not paused: exit 0, nothing unpaused, no flag appears
reset()
rc, out, calls, _ = run("task", "thaw", cwd=T)
ok(rc == 0 and not calls_of(calls, "unpause") and not os.path.lexists(TFLAG) and getstate(TASK) == "running",
   "task thaw when not frozen: exit 0, no unpause, no flag", (rc, out, calls))  # req: G-0b
# thaw when the flag is set but the container was unpaused behind the back: flag cleared, no unpause
reset()
run("task", "freeze", cwd=T)
setstate(TASK, "running")
was_set = os.path.lexists(TFLAG)
rc, out, calls, _ = run("task", "thaw", cwd=T)
ok(was_set and rc == 0 and not os.path.lexists(TFLAG) and not calls_of(calls, "unpause"),
   "task thaw with the flag but a running container: flag cleared, no podman unpause", (rc, out, calls))  # req: G-0b
# thaw when the container does not exist: the flag is still cleared (mirrors sandbox thaw)
reset()
run("task", "freeze", cwd=T)
setstate(TASK, None)
was_set = os.path.lexists(TFLAG)
rc, out, calls, _ = run("task", "thaw", cwd=T)
ok(was_set and not os.path.lexists(TFLAG) and not calls_of(calls, "unpause"),
   "task thaw without a task container: flag cleared, nothing unpaused", (rc, out, calls))  # req: G-0b

# ---- (4) the two flags are independent ------------------------------------------------------------
reset()
run("freeze", cwd=SB)
run("task", "freeze", cwd=T)
ok(os.path.lexists(DFLAG) and os.path.lexists(TFLAG) and getstate(DEV) == "paused" and getstate(TASK) == "paused",
   "freeze and task freeze together: both flags, both containers paused", (ls(), getstate(DEV), getstate(TASK)))  # req: G-0b
rc, out, calls, _ = run("thaw", cwd=SB)
ok(not os.path.lexists(DFLAG) and getstate(DEV) == "running", "plain thaw clears the sandbox flag and unpauses dev", (out, calls))
ok(os.path.lexists(TFLAG) and getstate(TASK) == "paused" and not pauses(calls, "unpause", TASK),
   "plain thaw of a sandbox does not clear frozen/task and does not unpause the task container", (ls(), calls))  # req: G-0b
rc, out, calls, _ = run("task", "check", cwd=T)
ok("frozen" in out.lower(), "task check still says frozen after the sandbox thaw", out)  # req: G-0b
rc, out, calls, _ = run("freeze", cwd=SB)
both = os.path.lexists(TFLAG) and os.path.lexists(DFLAG)
rc, out, calls, _ = run("task", "thaw", cwd=T)
ok(both and os.path.lexists(DFLAG) and not os.path.lexists(TFLAG) and getstate(TASK) == "running", "task thaw clears frozen/task", (ls(), out))  # req: G-0b
ok(os.path.lexists(DFLAG) and getstate(DEV) == "paused" and not pauses(calls, "unpause", DEV),
   "task thaw does not clear the sandbox flag and does not unpause dev", (ls(), calls))  # req: G-0b
rc, out, calls, _ = run("up", cwd=SB)
ok("frozen" in out.lower(), "up of the still frozen sandbox is refused after task thaw", out)
run("thaw", cwd=SB)
# a sandbox named like the flag cannot exist (task is reserved): no sandbox flag can collide
rc, out, _, _ = run("new", os.path.join(T, "sbt"), "--name", "task")
ok(rc != 0, "`new --name task` is refused (the name task is reserved for the task container's flag)", out)

# ---- (5) usage ------------------------------------------------------------------------------------
rc, out, calls, _ = run("task", "bogus", cwd=T)
ok(rc != 0 and re.search(r"freeze", out) and re.search(r"thaw", out), "task usage lists freeze and thaw", out)  # req: G-0b
rc, out, calls, _ = run("task", "freeze", "extra", cwd=T)
ok(known(out) and rc != 0 and not calls_of(calls, "pause") and not os.path.lexists(TFLAG), "task freeze with an extra word: refused, nothing paused, no flag", (rc, out, calls))  # req: G-0b
rc, out, calls, _ = run("task", "thaw", "extra", cwd=T)
ok(known(out) and rc != 0 and not calls_of(calls, "unpause"), "task thaw with an extra word: refused, nothing unpaused", (rc, out, calls))  # req: G-0b

# ---- (6) task freeze without a running task container ----------------------------------------------
reset()
setstate(TASK, None)
rc, out, calls, _ = run("task", "freeze", cwd=T)
ok(rc != 0 and "usage" not in out.lower() and getstate(TASK) is None, "task freeze without a task container: fails (nothing to pause)", (rc, out))  # req: G-0b
# the sandbox sets the flag first and then fails on podman inspect; the same here is allowed, but a
# later thaw must clear whatever was set
os.makedirs(FD, exist_ok=True)
open(TFLAG, "a").close()      # by hand: whether the failed freeze left it is up to the code
rc, out, calls, _ = run("task", "thaw", cwd=T)
ok(rc == 0 and not os.path.lexists(TFLAG), "task thaw clears a leftover flag when the container is gone", (rc, out, ls()))  # req: G-0b

shutil.rmtree(T, True)
print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
