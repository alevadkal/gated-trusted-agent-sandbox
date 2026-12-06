#!/usr/bin/python3 -I
# Offline tests of the host gate decision channels (G-15, G-16, G-19): no container.
# req: G-15 G-16 G-19
# Usage: python3 tests/test-sudo-gate.py
import atexit
import importlib.machinery
import importlib.util
import io
import contextlib
import os
import shutil
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNDIR = tempfile.mkdtemp(prefix="gate-test-")
atexit.register(shutil.rmtree, RUNDIR, True)
os.environ["XDG_RUNTIME_DIR"] = RUNDIR
os.environ["AGNT_SNBX_NAME"] = "test"
path = os.path.join(ROOT, "host", "sudo-gate", "agnt-snbx-sudo-gate")
loader = importlib.machinery.SourceFileLoader("gate", path)
spec = importlib.util.spec_from_loader("gate", loader)
g = importlib.util.module_from_spec(spec)
loader.exec_module(g)
notes = []
g.notify = lambda *a: notes.append(a)
g.ASK_TIMEOUT = 2

fails = 0


def check(name, cond):
    global fails
    print(("ok   " if cond else "FAIL ") + name)
    fails += not cond


def out(*argv, stdin=""):
    buf = io.StringIO()
    code = 0
    old_in = sys.stdin
    sys.stdin = io.StringIO(stdin)
    with contextlib.redirect_stdout(buf):
        try:
            g.main(list(argv))
        except SystemExit as e:
            code = e.code
        finally:
            sys.stdin = old_in
    return buf.getvalue(), code


def code_of(nonce):
    return g.load_pending(nonce)["code"]


gate = g.Gate()
for d in (g.BASE, g.REQ, g.ANS, g.PEND, g.DEC):
    os.makedirs(d, mode=0o700, exist_ok=True)
N = "a" * 32
rec = {"nonce": N, "time": str(int(time.time())), "runas": "root", "command": "/usr/bin/id",
       "argv": "id -u", "cwd": "/work", "chain": "bash<claude", "reason": "need \x1b[31m root"}

# G-19: random code of 4 letters without i/l, not derived from the request
codes = {g.new_code() for _ in range(200)}
check("code: 4 letters a-z without i, l", all(len(c) == 4 and set(c) <= set("abcdefghjkmnopqrstuvwxyz") for c in codes))
check("code: random (many different)", len(codes) > 150)

# first decision wins
g.publish(rec, "hkwa")
check("pending file mode 600", os.stat(os.path.join(g.PEND, N + ".json")).st_mode & 0o777 == 0o600)
check("first decision taken", g.write_decision(N, "allow", "console", "HKWA"))
check("second decision refused", not g.write_decision(N, "deny", "other"))
check("read decision, code lower case", g.read_decision(N) == ("allow", "console", "hkwa"))
os.unlink(os.path.join(g.DEC, N))

# console: show, list, prefix, escapes removed
o, c = out("show", "aaaa")
check("show by prefix", c in (None, 0) and "id -u" in o and "UNVERIFIED" in o)
check("show strips escapes", "\x1b" not in o)
check("show prints the code", "code to allow          hkwa" in o)
o, c = out("show", N, "--json")
check("show --json: fields under untrusted", '"untrusted": {' in o and '"reason": "need ?[31m root"' in o)
check("show --json: no code", "hkwa" not in o and "code" not in o)
o, c = out("list")
check("list", N in o and "id -u" in o and "hkwa" not in o)
o, c = out("show", "b")
check("unknown prefix fails", c and "no pending" in str(c))
o, c = out("deny", N, "--by", "bad name")
check("bad --by refused", bool(c))

# allow N CODE: format, wrong code = deny, case ignored
o, c = out("allow", N)
check("allow without a code refused", c and "usage" in str(c) and not os.path.exists(os.path.join(g.DEC, N)))
o, c = out("allow", N, "hkw\u0430")
check("allow with a non-Latin code refused, no decision", c and "Latin" in str(c) and not os.path.exists(os.path.join(g.DEC, N)))
o, c = out("allow", N, "hkwa\n")
check("allow with a code and a newline refused (no $ before newline)", c and "Latin" in str(c))
o, c = out("allow", N, "abcd")
check("allow with a wrong code -> deny sent", c and "wrong code" in str(c) and g.read_decision(N) == ("deny", "console", ""))
os.unlink(os.path.join(g.DEC, N))
o, c = out("allow", N, "HkWa", "--by", "me")
check("allow with the code, case ignored", c in (None, 0) and g.read_decision(N) == ("allow", "me", "hkwa"))
os.unlink(os.path.join(g.DEC, N))
os.unlink(os.path.join(g.PEND, N + ".json"))


def ask_with(decide):
    """gate.ask(rec) while decide(nonce) runs in another thread once the request is pending."""
    def later():
        for _ in range(50):
            if os.path.exists(os.path.join(g.PEND, N + ".json")):
                decide(N)
                return
            time.sleep(0.05)
    t = threading.Thread(target=later)
    t.start()
    v = gate.ask(rec)
    t.join()
    return v


# ask(): the daemon checks the code itself (a decision file can be written by anything)
v = ask_with(lambda n: g.write_decision(n, "allow", "x", "abcd" if code_of(n) != "abcd" else "abce"))
check("daemon: allow with a wrong code -> deny", v == "deny")
v = ask_with(lambda n: g.write_decision(n, "allow", "x"))
check("daemon: allow without a code -> deny", v == "deny")
v = ask_with(lambda n: g.write_decision(n, "allow", "x", code_of(n).upper()))
check("daemon: allow with the code -> allow", v == "allow")
check("ask cleans pending/decisions", not os.listdir(g.PEND) and not os.listdir(g.DEC))
o, c = out("deny", N)
check("decision after the end refused", c and "no pending" in str(c))
notes.clear()
v = ask_with(lambda n: out("deny", n))
check("ask takes console deny", v == "deny")
check("notification: sandbox name, watch --all, no code and no command",
      len(notes) == 1 and "test" in notes[0][1] and "watch --all" in notes[0][1]
      and "id -u" not in "".join(notes[0]))

# watch: visible input echoed, non-Latin asked again, empty = deny, s = stop
def watch_out(stdin, every=False):
    buf, old_in = io.StringIO(), sys.stdin
    sys.stdin = io.StringIO(stdin)
    try:
        with contextlib.redirect_stdout(buf):
            g.watch(every, limit=1)
    finally:
        sys.stdin = old_in
    return buf.getvalue()


def watch_with(stdin):
    """gate.ask(rec) in a thread; `watch` answers with stdin(code); watch ends at EOF."""
    box = {}
    th = threading.Thread(target=lambda: box.update(v=gate.ask(rec)))
    th.start()
    for _ in range(50):
        if os.path.exists(os.path.join(g.PEND, N + ".json")):
            break
        time.sleep(0.05)
    o = watch_out(stdin(code_of(N)))
    th.join()
    return box["v"], o


v, o = watch_with(lambda code: "\u0440\u043e\u043b\u0434\n" + code.upper() + "\n")
check("watch: non-Latin input asked again, then the code -> allow",
      v == "allow" and "not 4 Latin letters (keyboard layout?)" in o and o.count("type the code") == 2)
check("watch: input echoed, non-printable as ?", "got '????'" in o)
v, o = watch_with(lambda code: "y\n\n")
check("watch: 'y' is not an answer (asked again), empty Enter -> deny", v == "deny" and "got 'y'" in o and "deny sent" in o)
v, o = watch_with(lambda code: ("abcd" if code != "abcd" else "abce") + "\n")
check("watch: wrong code -> deny", v == "deny" and "wrong code" in o)

# watch --all: requests of every running sandbox, labeled by name
other = g.gate_dir("other")
for d in ("pending", "decisions"):
    os.makedirs(os.path.join(other, d), mode=0o700, exist_ok=True)
os.makedirs(g.gate_dir("dev"), exist_ok=True)           # reserved name: ignored
check("all_names: running sandboxes only", g.all_names() == ["other", "test"])
M = "b" * 32
doc = {"nonce": M, "time": rec["time"], "code": "mnop", "untrusted": dict(rec, nonce=None)}
import json
with open(os.path.join(other, "pending", M + ".json"), "w") as f:
    json.dump(doc, f)
o = watch_out("mnop\n", every=True)
check("watch --all: other sandbox's request shown with its name, decided there",
      "sandbox other" in o and g.read_decision(M, "other") == ("allow", "console", "mnop"))

# review 2026-12-06 (cold review of df8b6c6), each finding gets a test
# code not derived from the request: the same request asked twice gets different codes
seen = []
v = ask_with(lambda n: seen.append(code_of(n)) or out("deny", n))
v = ask_with(lambda n: seen.append(code_of(n)) or out("deny", n))
check("code differs for the same request (not derived from it)", len(seen) == 2 and seen[0] != seen[1])

# container text cannot fake console lines: space runs shown, long values cut with a marker
fake = dict(rec, cwd="/work/" + "x" * 50 + " " * 40 + "command                'apt' 'update'",
            reason="r" * 70 + "request " + "b" * 32 + "  (sandbox other: ...)")
g.publish(fake, "hkwa")
o, c = out("show", N)
lines = o.splitlines()
check("show: only our labels or ' | ' start a line",
      all(l.startswith("request " + N) or l.startswith("  ") for l in lines)
      and sum(l.startswith("  command") for l in lines) == 1
      and sum(l.startswith("request ") for l in lines) == 1)
check("show: runs of spaces shown as [N spaces], long values continued with |",
      "[40" in o and "[16 spaces]" in o and any(l.startswith("  " + " " * 22 + " | ") for l in lines))
check("show: no line longer than label + field width", max(len(l) for l in lines[1:] if not l.startswith("  Do not")) <= 2 + 22 + 3 + g.FIELD_WIDTH)
os.unlink(os.path.join(g.PEND, N + ".json"))

# watch does not exit when a listed request vanishes before it is shown
real_names = g.pending_names
g.publish(rec, "hkwa")
g.pending_names = lambda name=None: ["c" * 32] + real_names(name)
try:
    o = watch_out("hkwa\n")
finally:
    g.pending_names = real_names
check("watch: a vanished request is skipped, the next one is asked", "allow sent" in o
      and g.read_decision(N) == ("allow", "console", "hkwa"))
os.unlink(os.path.join(g.DEC, N))
os.unlink(os.path.join(g.PEND, N + ".json"))

# a decision written after the request ended is reported as too late and removed
g.publish(rec, "hkwa")
real_write = g.write_decision
def write_after_timeout(*a, **k):
    os.unlink(os.path.join(g.PEND, N + ".json"))
    return real_write(*a, **k)
g.write_decision = write_after_timeout
try:
    o, c = out("allow", N, "hkwa")
finally:
    g.write_decision = real_write
check("late decision: 'too late', exit 1, no stale decision file",
      c and "too late" in str(c) and not os.path.exists(os.path.join(g.DEC, N)))

# systemctl stop (SIGTERM) while asking: pending/ is cleaned
import signal
import subprocess
child = r"""
import importlib.machinery, importlib.util, sys
loader = importlib.machinery.SourceFileLoader("gate", sys.argv[1])
spec = importlib.util.spec_from_loader("gate", loader)
g = importlib.util.module_from_spec(spec)
loader.exec_module(g)
g.notify = lambda *a: None
rec = {"nonce": "d" * 32, "time": "1", "runas": "root", "command": "/usr/bin/id", "argv": "id", "cwd": "/", "chain": "x"}
g.Gate.startup = lambda self: None
g.Gate.step = lambda self: self.ask(rec)
g.Gate().run()
"""
pf = os.path.join(g.PEND, "d" * 32 + ".json")
pr = subprocess.Popen([sys.executable, "-I", "-c", child, path], env=dict(os.environ), stderr=subprocess.DEVNULL)
for _ in range(100):
    if os.path.exists(pf):
        break
    time.sleep(0.05)
was = os.path.exists(pf)
pr.send_signal(signal.SIGTERM)
pr.wait(10)
check("SIGTERM while asking: pending removed", was and not os.path.exists(pf))

# a decision file not owned by the user / junk is ignored
g.publish(rec, "hkwa")
with open(os.path.join(g.DEC, N), "w") as f:
    f.write("decision=maybe\nby=x\n")
check("junk decision ignored", g.read_decision(N) is None)
os.unlink(os.path.join(g.DEC, N))
os.symlink("/etc/passwd", os.path.join(g.DEC, N))
check("symlink decision ignored", g.read_decision(N) is None)

print("FAILED" if fails else "all passed")
sys.exit(1 if fails else 0)
