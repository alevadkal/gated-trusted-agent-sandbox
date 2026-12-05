#!/usr/bin/python3 -I
# Offline tests of the host gate decision channels (G-15..G-17): no container, no window.
# Usage: python3 tests/test-sudo-gate.py
import importlib.machinery
import importlib.util
import io
import contextlib
import os
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp(prefix="gate-test-")
os.environ["GATE_UI"] = "console"
os.environ["AGNT_SNBX_NAME"] = "test"
path = os.path.join(ROOT, "host", "sudo-gate", "agnt-snbx-sudo-gate")
loader = importlib.machinery.SourceFileLoader("gate", path)
spec = importlib.util.spec_from_loader("gate", loader)
g = importlib.util.module_from_spec(spec)
loader.exec_module(g)
g.notify = lambda *a: None
g.DIALOG_TIMEOUT = 2

fails = 0


def check(name, cond):
    global fails
    print(("ok   " if cond else "FAIL ") + name)
    fails += not cond


def out(*argv):
    buf = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(buf):
        try:
            g.main(list(argv))
        except SystemExit as e:
            code = e.code
    return buf.getvalue(), code


gate = g.Gate()
for d in (g.BASE, g.REQ, g.ANS, g.PEND, g.DEC):
    os.makedirs(d, mode=0o700, exist_ok=True)
N = "a" * 32
rec = {"nonce": N, "time": str(int(time.time())), "runas": "root", "command": "/usr/bin/id",
       "argv": "id -u", "cwd": "/work", "chain": "bash<claude", "reason": "need \x1b[31m root"}

# first decision wins
g.publish(rec)
check("first decision taken", g.write_decision(N, "allow", "console"))
check("second decision refused", not g.write_decision(N, "deny", "window"))
check("read decision", g.read_decision(N) == ("allow", "console"))
os.unlink(os.path.join(g.DEC, N))

# console: show, list, prefix, escapes removed
o, c = out("show", "aaaa")
check("show by prefix", c in (None, 0) and "id -u" in o and "UNVERIFIED" in o)
check("show strips escapes", "\x1b" not in o)
o, c = out("show", N, "--json")
check("show --json: fields under untrusted", '"untrusted": {' in o and '"reason": "need ?[31m root"' in o)
o, c = out("list")
check("list", N in o and "id -u" in o)
o, c = out("show", "b")
check("unknown prefix fails", c and "no pending" in str(c))
o, c = out("allow", N, "--by", "bad name")
check("bad --by refused", bool(c))

# ask(): console decision arrives while waiting
os.unlink(os.path.join(g.PEND, N + ".json"))
t = threading.Timer(0.5, lambda: out("deny", N))
t.start()
v = gate.ask(rec)
check("ask takes console decision", v == "deny")
check("ask cleans pending/decisions", not os.listdir(g.PEND) and not os.listdir(g.DEC))
o, c = out("allow", N)
check("decision after the end refused", c and "no pending" in str(c))

# ask(): no decision -> timeout deny
v = gate.ask(rec)
check("timeout -> deny", v == "deny")

# a decision file not owned by the user / junk is ignored
g.publish(rec)
with open(os.path.join(g.DEC, N), "w") as f:
    f.write("decision=maybe\nby=x\n")
check("junk decision ignored", g.read_decision(N) is None)
os.unlink(os.path.join(g.DEC, N))
os.symlink("/etc/passwd", os.path.join(g.DEC, N))
check("symlink decision ignored", g.read_decision(N) is None)

print("FAILED" if fails else "all passed")
sys.exit(1 if fails else 0)
