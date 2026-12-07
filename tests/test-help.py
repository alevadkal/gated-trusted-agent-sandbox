#!/usr/bin/python3 -I
"""Offline test of `agnt-snbx help` (M-23): help, --help and -h print the usage to stdout, exit 0,
in a directory without agnt-snbx.conf; no subcommand and an unknown one print it to stderr, exit 2.
podman and systemctl are stubs (calls logged); HOME is a temporary directory."""
import atexit
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SH = os.path.join(ROOT, "sandbox.sh")
T = os.path.realpath(tempfile.mkdtemp(prefix="sbx-help-test-"))
atexit.register(shutil.rmtree, T, True)
HOME = os.path.join(T, "home")
STUB = os.path.join(T, "bin")
LOG = os.path.join(T, "calls.log")
WORK = os.path.join(T, "work")          # the current directory: no agnt-snbx.conf here or above
OTHER = os.path.join(T, "other")        # a directory for -C, also without agnt-snbx.conf
for d in (HOME, STUB, WORK, OTHER):
    os.makedirs(d)
for tool in ("podman", "systemctl"):
    with open(os.path.join(STUB, tool), "w") as f:
        f.write('#!/bin/sh\necho "%s $*" >> "%s"\nexit 1\n' % (tool, LOG))
    os.chmod(os.path.join(STUB, tool), 0o755)
ENV = {"PATH": STUB + ":/usr/bin:/bin", "HOME": HOME, "XDG_RUNTIME_DIR": T, "LANG": "C"}
fails = 0


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + extra))
    fails += 0 if cond else 1


def run(*args):
    r = subprocess.run([SH, *args], cwd=WORK, env=ENV, capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


def calls():
    try:
        with open(LOG) as f:
            return f.read()
    except FileNotFoundError:
        return ""


def tree(d):
    return sorted(os.path.relpath(os.path.join(p, n), d) for p, ds, fs in os.walk(d) for n in ds + fs)


# The reference text: what an unknown subcommand prints in a directory without agnt-snbx.conf.
# req: M-23
rc, out, err = run("no-such-subcommand")
USAGE = err
ok(rc == 2 and out == "" and err.startswith("usage: agnt-snbx"),
   "an unknown subcommand outside a sandbox: usage on stderr, exit 2", f"rc {rc}, stdout {out!r}, stderr {err!r}")
rc, out, err = run()
ok(rc == 2 and out == "" and err.startswith("usage: agnt-snbx"),
   "no subcommand: usage on stderr, exit 2", f"rc {rc}, stdout {out!r}, stderr {err!r}")
NOSUB = err
ok(USAGE == NOSUB, "an unknown subcommand and no subcommand print the same usage text",
   f"unknown: {USAGE!r}\n       none: {NOSUB!r}")
REF = USAGE if USAGE.startswith("usage: agnt-snbx") else NOSUB
ok(any(w.strip("|{}[](),") == "help" for w in REF.split()), "the usage text names help", REF)

before = tree(T)
for form in (("help",), ("--help",), ("-h",),
             ("help", "-C", OTHER), ("-C", OTHER, "help"),
             ("--help", "-C", OTHER), ("-C", OTHER, "-h")):
    rc, out, err = run(*form)
    ok(rc == 0 and out == REF and err == "",
       "agnt-snbx %s: the usage on stdout, empty stderr, exit 0" % " ".join(form).replace(OTHER, "DIR"),
       f"rc {rc}, stdout {out!r}, stderr {err!r}")
ok(calls() == "", "help runs neither podman nor systemctl", calls())
ok(tree(T) == before, "help creates no files (HOME, current directory, -C DIR)",
   str(sorted(set(tree(T)) ^ set(before))))

shutil.rmtree(T)
print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
