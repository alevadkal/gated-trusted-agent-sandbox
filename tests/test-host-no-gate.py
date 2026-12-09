#!/usr/bin/python3 -I
"""Offline test of G-0b (host side without the gate, G-0) and G-0d (no root command): the gate
daemon, its units, the console `agnt-snbx gate`, compose.strict.yaml/compose.normal.yaml/
container/gate-off, the MODE key, the gate dirs and their mounts and the gate/mode parts of `check`
are gone; `agnt-snbx root` and `agnt-snbx task root` are refused like unknown subcommands with any
arguments (no podman exec at all), the usage texts and the docs offer no root command, sandbox.sh
runs no `podman exec -u 0` with caller arguments (the fixed check-root.sh stays); the host-agent
hook installed by install.sh has no root rule (the general H-5 rule still asks for agnt-snbx);
freeze/thaw (G-13) are kept without the gate daemon.
podman, systemctl, systemd-run and ip are stubs (podman keeps container state in a directory and
logs every argv as JSON); HOME and XDG_RUNTIME_DIR are temporary directories; install.sh runs only
against the temporary HOME. Nothing outside the temp dir is touched (N-13)."""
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
T = os.path.realpath(tempfile.mkdtemp(prefix="g0b-test-"))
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


def gate_dirs():
    return sorted(x for x in os.listdir(RUN) if "sudo-gate" in x or "gate" in x.split("-"))


# ---- (1) Gone from the engine: the gate daemon, the mode overlays, gate-off -----------------------
for rel in ("host/sudo-gate/agnt-snbx-sudo-gate", "host/sudo-gate", "compose.strict.yaml",
            "compose.normal.yaml", "container/gate-off"):
    ok(not os.path.lexists(os.path.join(ROOT, rel)), f"engine: {rel} is gone")
tracked = subprocess.run(["git", "-C", ROOT, "ls-files"], capture_output=True, text=True).stdout.split()
ok(not [f for f in tracked if f.startswith("host/sudo-gate/") or f in ("compose.strict.yaml", "compose.normal.yaml", "container/gate-off")],
   "engine: no tracked gate daemon, mode overlay or gate-off file")
for f in sorted(x for x in os.listdir(ROOT) if x.startswith("compose") and x.endswith(".yaml")):
    with open(os.path.join(ROOT, f)) as fh:
        text = fh.read()
    ok(not re.search(r"sudo-gate|GATE_DIR|gate-off", text), f"{f}: no gate dir mount, GATE_DIR or gate-off",
       [l for l in text.splitlines() if re.search(r"sudo-gate|GATE_DIR|gate-off", l)])
with open(os.path.join(ROOT, "agnt-snbx.conf.example")) as f:
    ex = f.read()
ok(not re.search(r"(?m)^\s*#?\s*MODE=", ex), "agnt-snbx.conf.example has no MODE key", ex)
with open(os.path.join(ROOT, "container", "check-sandbox.sh")) as f:
    _cs = f.read()
ok("CHECK_MODE" not in _cs, "check (container script): no mode part (CHECK_MODE)")
# req: M-26
ok("sudo-gate" not in _cs, "check (container script): no check that /run/sudo-gate/ is not mounted (M-26)")

# ---- a sandbox to work with -----------------------------------------------------------------------
SB = os.path.join(T, "sb")
rc, out, _, _ = run("new", SB, "--name", "gz")
ok(rc == 0, "new creates the test sandbox", out)
CONF = os.path.join(SB, "agnt-snbx.conf")
with open(CONF) as f:
    conf0 = f.read()
ok(not re.search(r"(?m)^MODE=", conf0), "new writes no MODE key into agnt-snbx.conf", conf0)
# CLAUDE_AUTH=none: no shared login store under the temporary HOME is needed for this test
with open(CONF, "w") as f:
    f.write("".join(l + "\n" for l in conf0.splitlines() if not l.startswith(("MODE=", "CLAUDE_AUTH="))) + "CLAUDE_AUTH=none\n")
with open(CONF) as f:
    BASE_CONF = f.read()
DEV, NG, TASK = "agnt-snbx-gz-dev", "agnt-snbx-gz-netguard", "agnt-snbx-task"

# ---- (2) MODE is an unknown key (G-0 (b), N-16: no compatibility) ---------------------------------
for val in ("normal", "strict"):
    with open(CONF, "w") as f:
        f.write(BASE_CONF + f"MODE={val}\n")
    vars_p = os.path.join(SB, "compose.vars")
    if os.path.exists(vars_p):
        os.remove(vars_p)
    rc, out, calls, _ = run("up", cwd=SB)
    ok(rc != 0 and "unknown key MODE" in out and not os.path.exists(vars_p),
       f"MODE={val} in agnt-snbx.conf: refused as an unknown key, nothing written", out)
with open(CONF, "w") as f:
    f.write(BASE_CONF)

# ---- (3) up: no gate unit, no gate dir, no gate mount or mode overlay -----------------------------
setstate(DEV, "running")
setstate(NG, "running")
rc, out, calls, units = run("up", cwd=SB)
ok(rc == 0, "up (stubs) succeeds without a gate daemon", out)
ok("sudo-gate" not in "\n".join(l for l in units.splitlines() if l.startswith("systemd-run") or " start " in l),
   "up starts no gate unit", units)
ok(gate_dirs() == [], "up creates no gate dir in $XDG_RUNTIME_DIR", gate_dirs())
vp = os.path.join(SB, "compose.vars")
v = open(vp).read() if os.path.exists(vp) else ""
ok(v and not re.search(r"(?m)^(GATE_DIR|MODE)=", v), "compose.vars has no GATE_DIR and no MODE", v)
cf = [l.split("=", 1)[1] for l in v.splitlines() if l.startswith("COMPOSE_FILE=")]
files = cf[0].split(":") if cf else []
ok(files and not any(os.path.basename(x) in ("compose.strict.yaml", "compose.normal.yaml") for x in files),
   "COMPOSE_FILE has no mode overlay", v)
bad = []
for x in files:
    if os.path.isfile(x):
        with open(x) as fh:
            if re.search(r"sudo-gate|GATE_DIR|gate-off", fh.read()):
                bad.append(x)
ok(files and not bad, "no compose file of the sandbox mounts a gate dir or gate-off", bad)
cs = [c for c in calls if "compose" in c]
ok(not any("strict" in x or "normal.yaml" in x for c in cs for x in c), "compose is called with no mode overlay",
   [c for c in cs if any("yaml" in x for x in c)])

# ---- (4) check: no gate or mode part --------------------------------------------------------------
rc, out, calls, units = run("check", cwd=SB)
gate_lines = [l for l in out.splitlines() if re.search(r"(?i)\bgate\b|sudo-gate|\bMODE\b", l)]
ok(not gate_lines, "check prints no gate or mode lines", gate_lines)
envs = [x for c in execs(calls) for x in c if x.startswith(("CHECK_MODE=", "GATE_DIR="))]
ok(not envs, "check passes no CHECK_MODE/GATE_DIR into the container", envs)
ok("sudo-gate" not in units, "check asks systemd about no gate unit", units)

# ---- (5) the console `agnt-snbx gate ...` is gone ----------------------------------------------------
for args, cwd in ((("gate", "list"), SB), (("gate", "watch", "--all"), T), (("gate",), SB)):
    rc, out, calls, units = run(*args, cwd=cwd, timeout=15)
    ok(rc > 0 and not re.search(r"sudo-gate|gate daemon", out), f"`agnt-snbx {' '.join(args)}` is refused (no gate console)", out)
rc, out, _, _ = run(cwd=T)
ok(rc != 0 and not re.search(r"(?m)^\s*gate\b", out) and "gate [" not in out, "usage lists no gate subcommand", out)
ok("freeze" in out and "thaw" in out, "usage still lists freeze and thaw (G-13 kept)", out)

# ---- (6) G-0d: no root command: `root` and `task root` are refused with any arguments ----------
PWN = os.path.join(T, "pwned")
CMD = ["printf", "%s|", "a b", "$(touch " + PWN + ")", ";", "*", "'q'", "\\x", ""]
ARGSETS = [(), ("--",), ("--", "id"), ("--", "id", "-u"), ("--", "bash"), ("--", "sh", "-c", "id"),
           ("--", *CMD), ("--", "ls", "-C", "/nonexistent-dir", "--", "-C"), ("id",), ("bash",),
           ("-h",), ("--help",), ("-u", "0", "--", "id")]
# (description, argv before ARGS, cwd)
PREFIXES = [("root", ("root",), SB), ("-C DIR root", ("-C", SB, "root"), T),
            ("root -C DIR", ("root", "-C", SB), T), ("task root", ("task", "root"), T),
            ("task root (in a sandbox dir)", ("task", "root"), SB), ("-C DIR task root", ("-C", SB, "task", "root"), T)]
WORD = re.compile(r"(?<![\w-])root(?![\w-])")


def refused(prefix, cwd, unknown_rc):
    """Every ARGSET after PREFIX: non-zero exit, no podman exec at all, nothing run on the host."""
    bad = []
    for args in ARGSETS:
        exec_rc(0)
        rc, out, calls, _ = run(*prefix, *args, cwd=cwd)
        why = []
        if rc == 0:
            why.append("exit 0")
        if execs(calls):
            why.append("podman exec")
        if os.path.exists(PWN):
            why.append("expanded on the host")
            os.remove(PWN)
        if re.search(r"root -- CMD", out):
            why.append("offers root -- CMD")
        if args == () and rc != unknown_rc:
            why.append(f"rc {rc}, an unknown subcommand gives {unknown_rc}")
        if why:
            bad.append((args, why, out[-300:], execs(calls)))
    return bad


# the exit code of an unknown subcommand, to compare with (G-0d: refused as unknown subcommands)
RC_UNKNOWN = run("no-such-sub", cwd=SB)[0]
RC_TASK_UNKNOWN = run("task", "no-such-sub", cwd=T)[0]
setstate(TASK, "running")
for state in ("running", "paused"):
    setstate(DEV, state)
    setstate(TASK, state)
    for what, prefix, cwd in PREFIXES:
        unk = RC_TASK_UNKNOWN if "task" in prefix else RC_UNKNOWN
        bad = refused(prefix, cwd, unk)
        ok(not bad, f"`agnt-snbx {what} ...` refused with any arguments, no podman exec (container {state})", bad)  # req: G-0d
setstate(DEV, "running")
setstate(TASK, "running")
# usage texts no longer offer root (sandbox and task)
rc, out, _, _ = run(cwd=T)
ok(not [l for l in out.splitlines() if WORD.search(l)], "usage lists no root subcommand", out)  # req: G-0d
rc, out, _, _ = run("task", "no-such-sub", cwd=T)
ok(rc != 0 and not WORD.search(out), "task usage lists no root subcommand", out)  # req: G-0d

# ---- (7) G-0d: sandbox.sh runs nothing chosen by the caller as root in a container ---------------
# Kept: the fixed root part of check (container/check-root.sh on stdin). Every other podman exec
# runs as dev.
with open(SH) as f:
    src_lines = f.read().splitlines()
FIXED_ROOT = re.compile(r'podman exec -i -u 0 "\$(?:DEV|TASK)" bash -s < "\$ROOT/container/check-root\.sh"(?: \|\| rc=1)?\s*$')
USER_OPT = re.compile(r"(?:^|\s)(?:-u|--user)(?:[ =]|(?=[0-9]))\s*(\S+)")
bad_exec, seen_root = [], 0
for n, line in enumerate(src_lines, 1):
    if line.lstrip().startswith("#"):
        continue
    for m in re.finditer(r"podman\s+(?:container\s+)?exec\b", line):
        tail = line[m.start():]
        u = USER_OPT.search(tail[m.end() - m.start():])
        user = u.group(1).strip("\"'") if u else None
        if user == "dev":
            continue
        if user in ("0", "0:0", "root") and FIXED_ROOT.search(line):
            seen_root += 1
            continue
        bad_exec.append((n, line.strip()))
ok(not bad_exec, "sandbox.sh: every podman exec runs as dev, except the fixed check-root.sh (no -u 0 with caller arguments)", bad_exec)  # req: G-0d
ok(seen_root >= 1, "sandbox.sh: the fixed root part of check is still there (kept by G-0d)", seen_root)  # req: G-0d
ok(not [l for l in src_lines if re.match(r"\s*root\)", l)], "sandbox.sh: no `root)` subcommand branch",
   [l for l in src_lines if re.match(r"\s*root\)", l)])  # req: G-0d

# ---- (7b) G-0d: the docs do not offer a root command (history in docs/requirements excepted) -------
OFFER = re.compile(r"(?:agnt-snbx|sandbox\.sh)(?:\s+-C\s+\S+)?\s+(?:task\s+)?root\b"
                   r"|(?<![\w-])root\s+--(?:\s|$)|\btask\s+root\b|\broot:\*")
DOCS = ["README.md", "container/agents/AGENTS.md", "docs/architecture.md"]
for rel in DOCS:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        hits = [f"{i}: {l.strip()[:200]}" for i, l in enumerate(f.read().splitlines(), 1) if OFFER.search(l)]
    ok(not hits, f"{rel} offers no root command (root -- CMD, task root)", hits)  # req: G-0d
r = subprocess.run([os.path.join(ROOT, "host", "task", "sandbox-task"), "help"], env=ENV, capture_output=True,
                   text=True, timeout=30)
hits = [l for l in (r.stdout + r.stderr).splitlines() if OFFER.search(l)]
ok(r.stdout.strip() and not hits, "`sandbox-task help` offers no root command", hits or r.stdout + r.stderr)  # req: G-0d

# ---- (8) freeze/thaw kept (G-13) without the gate daemon -----------------------------------------
setstate(DEV, "running")
before = snapshot()
rc, out, calls, units = run("freeze", cwd=SB)
ok(rc == 0 and getstate(DEV) == "paused" and [DEV] in [c[1:] for c in calls if c[:1] == ["pause"]],
   "freeze pauses dev (podman pause)", (out, calls))
flag = sorted(snapshot() - before)
ok(flag, "freeze sets a host flag (a new file on the host)", flag)
ok(gate_dirs() == [] and "systemd-run" not in units, "freeze needs no gate dir and starts no unit", (gate_dirs(), units))
rc, out, calls, _ = run("up", cwd=SB)
ok("frozen" in out.lower(), "up reports the frozen sandbox", out)
ok(not [c for c in calls if "unpause" in c] and getstate(DEV) == "paused", "up does not lift the pause", calls)
ok(flag and all(os.path.lexists(p) for p in flag), "up keeps the freeze flag", flag)
rc, out, calls, _ = run("check", cwd=SB)
ok("frozen" in out.lower(), "check reports the frozen sandbox", out)
ok(not [c for c in calls if "unpause" in c] and getstate(DEV) == "paused", "check does not lift the pause", calls)
rc, out, calls, _ = run("root", "--", "id", cwd=SB)
ok(rc != 0 and not execs(calls), "root refused while frozen", (out, calls))  # req: G-0d
setstate(DEV, "running")       # unpaused behind the engine's back: the host flag still says frozen
rc, out, calls, _ = run("check", cwd=SB)
ok("frozen" in out.lower(), "check reports frozen by the host flag, also when dev was unpaused meanwhile", out)
rc, out, calls, _ = run("up", cwd=SB)
ok("frozen" in out.lower() and flag and all(os.path.lexists(p) for p in flag), "up reports frozen by the host flag, flag kept", out)
setstate(DEV, "paused")
rc, out, calls, _ = run("thaw", cwd=SB)
ok(rc == 0 and getstate(DEV) == "running" and [DEV] in [c[1:] for c in calls if c[:1] == ["unpause"]],
   "thaw unpauses dev", (out, calls))
ok(flag and not any(os.path.lexists(p) for p in flag), "thaw clears the freeze flag", [p for p in flag if os.path.lexists(p)])
rc, out, calls, _ = run("up", cwd=SB)
ok(rc == 0 and "frozen" not in out.lower(), "up after thaw: not frozen", out)
rc, out, calls, _ = run("check", cwd=SB)
ok("frozen" not in out.lower(), "check after thaw: not frozen", out)
ok(gate_dirs() == [], "no gate dir in $XDG_RUNTIME_DIR after freeze/thaw/up/check", gate_dirs())

# ---- (9) install.sh: the hook has no root rule (G-0d), the general H-5 rule stays -------------
REPO = os.path.join(T, "engine")
lst = subprocess.run(["git", "-C", ROOT, "ls-files", "-z"], capture_output=True, check=True).stdout
subprocess.run(["rsync", "-a", "--from0", "--ignore-missing-args", "--files-from=-", ROOT + "/", REPO + "/"],
               input=lst, check=True)
for c in (["git", "init", "-q", REPO], ["git", "-C", REPO, "add", "-A"], ["git", "-C", REPO, "commit", "-q", "-m", "e"]):
    subprocess.run(c, env=ENV, check=True, capture_output=True)
r = subprocess.run([os.path.join(REPO, "install.sh")], cwd=T, env=ENV, capture_output=True, text=True, timeout=120)
ok(r.returncode == 0, "install.sh into the temporary HOME", r.stdout + r.stderr)
SET = os.path.join(HOME, ".claude", "settings.json")
cfg = {}
if os.path.exists(SET):
    with open(SET) as f:
        cfg = json.load(f)
hooks = [h["command"] for e in cfg.get("hooks", {}).get("PreToolUse", []) if e.get("matcher") == "Bash"
         for h in e.get("hooks", [])]
allow = cfg.get("permissions", {}).get("allow", [])
ok(not [a for a in allow if "agnt-snbx" in a or "sandbox.sh" in a], "install adds no allow rule for agnt-snbx", allow)
ok(len(hooks) == 1 and os.access(hooks[0], os.X_OK), "install registers one Bash hook", hooks)
HOOK = hooks[0] if hooks else os.path.join(ROOT, "host", "task", "task-hook")
os.makedirs(os.path.join(T, "proj", "src"), exist_ok=True)


def decide(cmd, mode, cwd):
    data = {"tool_name": "Bash", "tool_input": {"command": cmd}, "permission_mode": mode, "cwd": cwd,
            "hook_event_name": "PreToolUse"}
    r = subprocess.run([HOOK], input=json.dumps(data), env=ENV, capture_output=True, text=True, timeout=30)
    try:
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]
    except (ValueError, KeyError, TypeError):
        return None


MODES = ("default", "acceptEdits", "auto", "dontAsk", "bypassPermissions", "plan")
CWDS = (SB, os.path.join(T, "proj", "src"))
# H-5 stays: a command naming agnt-snbx or sandbox.sh (here with a root word) still gets "ask"
H5 = [
    "agnt-snbx root -- id",
    "agnt-snbx root -- zypper -n in gdb",
    "agnt-snbx -C " + SB + " root -- id",
    "agnt-snbx task root -- id",
    "~/.local/bin/agnt-snbx root -- id",
    HOME + "/.local/bin/agnt-snbx root -- id",
    "./sandbox.sh root -- id",
    "cd " + SB + " && agnt-snbx root -- id",
    "env agnt-snbx root -- id",
    "bash -c 'agnt-snbx root -- id'",
]
for cmd in H5:
    got = {(m, c): decide(cmd, m, c) for m in MODES for c in CWDS}
    ok(all(d == "ask" for d in got.values()), f"hook asks (H-5) for: {cmd}", got)  # req: G-0d
# no root rule: the word root decides nothing; each command gets the same decision as with an
# unknown word in its place, in every mode and cwd ({w}: root or the unknown word)
TEMPLATES = [
    "agnt-snbx {w} -- id",
    "agnt-snbx task {w} -- id",
    "agnt-snbx  {w}  --  id",
    "\"agnt-snbx\" {w} -- id",
    "agnt-snbx '{w}' -- id",
    "agnt-snbx {w} -C " + SB + " -- id",
    "agnt\\-snbx {w} -- id",
    "agnt-snb''x {w} -- id",
    "agnt-snbx fetch; agnt-snbx {w} -- id",
    "agnt-snbx agent run {w} x",
    "agnt-snbx agent run t1 {w}",
    "agnt-snbx agent run t1 x -C " + SB + " && agnt-snbx task {w} -- id",
]
for t in TEMPLATES:
    got = {(m, c): decide(t.format(w="root"), m, c) for m in MODES for c in CWDS}
    ref = {(m, c): decide(t.format(w="nosuchsub"), m, c) for m in MODES for c in CWDS}
    diff = {k: (got[k], ref[k]) for k in got if got[k] != ref[k]}
    ok(not diff, f"hook: no root rule, `root` decides like an unknown word in: {t}", diff)  # req: G-0d
# a command naming sandbox-out may be denied outright (D-7), never allowed
for cmd in ("agnt-snbx root -- cat /work/sandbox-out/x", "agnt-snbx task root -- ls sandbox-out"):
    got = {m: decide(cmd, m, SB) for m in MODES}
    ok(all(d in ("ask", "deny") for d in got.values()), f"hook asks or denies (never allows) for: {cmd}", got)

shutil.rmtree(T, True)
print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
