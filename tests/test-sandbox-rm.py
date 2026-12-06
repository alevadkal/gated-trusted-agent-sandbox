#!/usr/bin/python3 -I
"""Offline test of `agnt-snbx rm` (M-6b): a container or volume that could not be removed keeps the
registry entry, rm says what failed and how to retry and exits non-zero; missing objects are fine.
podman is a stub over a state directory (one file per existing object); HOME is a temporary directory."""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SH = os.path.join(ROOT, "sandbox.sh")
T = os.path.realpath(tempfile.mkdtemp(prefix="sbx-rm-test-"))
import atexit
atexit.register(shutil.rmtree, T, True)
HOME = os.path.join(T, "home")
STUB = os.path.join(T, "bin")
ST = os.path.join(T, "state")       # ST/NAME: the object exists; ST/fail-NAME: its removal fails
LOG = os.path.join(T, "calls.log")
REG = os.path.join(HOME, ".config", "agnt-snbx", "sandboxes")
for d in (HOME, STUB, ST):
    os.makedirs(d)
# Like real podman: rm -f -i ignores a missing container, volume rm -f fails on a missing volume,
# `exists` exits 0/1; ST/broken makes `exists` exit 125 (podman itself fails).
PODMAN = r'''#!/bin/bash
echo "podman $*" >> "%(log)s"
S="%(st)s"
case "$1 $2" in
    "rm -f")
        [[ -e "$S/fail-$4" ]] && { echo "Error: cannot remove $4" >&2; exit 1; }
        rm -f "$S/$4"; exit 0 ;;
    "volume rm")
        shift 3   # strict like real podman: stops at the first bad name, later names are untouched
        for v in "$@"; do
            if [[ -e "$S/fail-$v" ]]; then echo "Error: volume $v in use" >&2; exit 1
            elif [[ -e "$S/$v" ]]; then rm -f "$S/$v"
            else echo "Error: no such volume $v" >&2; exit 1; fi
        done
        exit 0 ;;
    "container exists"|"volume exists")
        [[ -e "$S/broken" ]] && exit 125
        [[ -e "$S/$3" ]] && exit 0; exit 1 ;;
esac
exit 0
''' % {"log": LOG, "st": ST}
with open(os.path.join(STUB, "podman"), "w") as f:
    f.write(PODMAN)
with open(os.path.join(STUB, "systemctl"), "w") as f:
    f.write('#!/bin/sh\nexit 0\n')
for tool in ("podman", "systemctl"):
    os.chmod(os.path.join(STUB, tool), 0o755)
ENV = {"PATH": STUB + ":/usr/bin:/bin", "HOME": HOME, "XDG_RUNTIME_DIR": T, "LANG": "C"}
OBJS = ("agnt-snbx-rr-dev", "agnt-snbx-rr-netguard", "agnt-snbx-rr-work", "agnt-snbx-rr-home")
fails = 0


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + extra))
    fails += 0 if cond else 1


def run(*args, stdin="yes\n"):
    open(LOG, "w").close()
    r = subprocess.run([SH, *args], cwd=T, env=ENV, input=stdin, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def state(exist=OBJS, fail=()):
    for n in os.listdir(ST):
        os.remove(os.path.join(ST, n))
    for n in exist:
        open(os.path.join(ST, n), "w").close()
    for n in fail:
        open(os.path.join(ST, "fail-" + n), "w").close()


def registered():
    return os.path.islink(os.path.join(REG, "rr"))


# req: M-6
D = os.path.join(T, "sb")
rc, out = run("new", D, "--name", "rr", stdin="")
ok(rc == 0 and registered(), "new registers sandbox rr", out)

for failing in ("agnt-snbx-rr-dev", "agnt-snbx-rr-netguard", "agnt-snbx-rr-home"):
    kind = "volume" if failing.endswith("home") else "container"
    state(fail=(failing,))
    rc, out = run("rm", "rr")
    ok(rc != 0 and registered() and f"could not remove: {kind} {failing}" in out
       and "run again: agnt-snbx rm rr" in out and "removed;" not in out,
       f"rm: {kind} {failing} not removed -> registry entry kept, says what failed and how to retry", out)
    ok(sorted(os.listdir(ST)) == [failing, "fail-" + failing],
       f"rm with {failing} failing still removes the rest", str(os.listdir(ST)))

state(fail=("agnt-snbx-rr-dev", "agnt-snbx-rr-work"))
rc, out = run("rm", "rr")
ok(rc != 0 and registered() and "container agnt-snbx-rr-dev" in out and "volume agnt-snbx-rr-work" in out
   and "volume agnt-snbx-rr-home" not in out, "rm lists every object that failed, not the removed ones", out)

state(exist=(), fail=())
open(os.path.join(ST, "broken"), "w").close()
with open(os.path.join(STUB, "podman")) as f:
    orig = f.read()
with open(os.path.join(STUB, "podman"), "w") as f:     # every rm fails, exists says "error" (125)
    f.write(orig.replace('"rm -f")\n', '"rm -f")\n        exit 1\n'))
rc, out = run("rm", "rr")
ok(rc != 0 and registered() and "container agnt-snbx-rr-dev" in out,
   "rm: podman failing (exists exit 125) is a failure, not 'missing'", out)
with open(os.path.join(STUB, "podman"), "w") as f:
    f.write(orig)

state(exist=("agnt-snbx-rr-dev", "agnt-snbx-rr-home"))   # netguard and work volume already gone
rc, out = run("rm", "rr")
ok(rc == 0 and not registered() and "removed;" in out and not os.listdir(ST),
   "rm: missing objects are not failures, registry entry removed", out)

state()
rc, out = run("new", os.path.join(T, "sb2"), "--name", "rr", stdin="")
rc, out = run("rm", "rr")
ok(rc == 0 and not registered() and not os.listdir(ST), "rm after a clean removal: everything gone", out)

shutil.rmtree(T)
print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
