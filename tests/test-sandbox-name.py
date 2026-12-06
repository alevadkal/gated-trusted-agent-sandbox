#!/usr/bin/python3 -I
"""Offline test of sandbox name validation (M-5) in sandbox.sh and in the gate daemon."""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SH = os.path.join(ROOT, "sandbox.sh")
GATE = os.path.join(ROOT, "host", "sudo-gate", "agnt-snbx-sudo-gate")
with open(SH, encoding="ascii") as f:
    DEFS = "".join(l for l in f if l.startswith(("NAME_RE=", "RESERVED=", "valid_name()")))
fails = 0


def ok(cond, what):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what)
    fails += 0 if cond else 1


def sh_valid(name):
    return subprocess.run(["bash", "-c", DEFS + 'valid_name "$1"', "t", name]).returncode == 0


def gate_valid(name):
    with tempfile.TemporaryDirectory(prefix="name-test-") as rt:
        env = {"PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": rt, "AGNT_SNBX_NAME": name}
        r = subprocess.run([GATE, "list"], env=env, capture_output=True, text=True)
    return "bad or missing AGNT_SNBX_NAME" not in r.stderr


ok(DEFS.count("\n") == 3, "sandbox.sh defines NAME_RE, RESERVED, valid_name")
GOOD = ["ourgame", "a", "x1", "abcdefghijklmnop"]
BAD = ["", "Ourgame", "1abc", "our-game", "our_game", "abcdefghijklmnopq", "a b", "a;b", "a/b",
       "task", "env", "base", "netguard", "dev", "ourgame\n"]
for n in GOOD:
    ok(sh_valid(n) and gate_valid(n), f"valid name {n!r} accepted (sandbox.sh and gate)")
for n in BAD:
    ok(not sh_valid(n) and not gate_valid(n), f"bad name {n!r} rejected (sandbox.sh and gate)")

print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
