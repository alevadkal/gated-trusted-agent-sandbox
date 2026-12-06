#!/usr/bin/python3 -I
"""Offline test of check_log in tests/manual/*.sh (M-19c): FAIL lines that
container/check-sandbox.sh prints in color escapes must be counted."""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
MANUAL = os.path.join(ROOT, "tests", "manual")
fails = 0


def ok(cond, what):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what)
    fails += 0 if cond else 1


def check_log_def(path):
    """The check_log function text: from 'check_log() {' to the first '}' line."""
    out, on = [], False
    with open(path, encoding="ascii") as f:
        for line in f:
            on = on or line.startswith("check_log() {")
            if on:
                out.append(line)
                if line.rstrip() == "}":
                    break
    return "".join(out)


HARNESS = r'''
pass=0 fail=0
ok()  { echo "  PASS $*"; pass=$((pass + 1)); }
bad() { echo "  FAIL $*"; fail=$((fail + 1)); }
LOG=$(mktemp -d)
trap 'rm -rf "$LOG"' EXIT
'''
# (what, command, expected fail count) -- the colors are as in container/check-sandbox.sh
CASES = [
    ("colored FAIL, rc 0", r"printf '  \e[32mOK\e[0m   a\n  \e[31mFAIL\e[0m b\n'", 1),
    ("plain FAIL, rc 0", r"printf '  FAIL b\n'", 1),
    ("colored OK only, rc 0", r"printf '  \e[32mOK\e[0m   a\n'", 0),
    ("no FAIL, rc 1", r"printf '  \e[32mOK\e[0m   a\n'; false", 1),
]

for script in sorted(os.listdir(MANUAL)):
    path = os.path.join(MANUAL, script)
    if not script.endswith(".sh"):
        continue
    d = check_log_def(path)
    if not d:
        continue
    ok(d.count("\n") >= 3, f"{script}: check_log found")
    for what, cmd, want in CASES:
        prog = HARNESS + d + f"t() {{ {cmd}; }}\ncheck_log case t >/dev/null\necho $fail\n"
        with tempfile.TemporaryDirectory() as tmp:
            r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, cwd=tmp)
        got = r.stdout.strip().splitlines()[-1:] or ["?"]
        ok(got == [str(want)], f"{script}: {what} -> {want} FAIL (got {got[0]})")

print("RESULT: " + ("all passed" if fails == 0 else f"{fails} failed"))
sys.exit(1 if fails else 0)
