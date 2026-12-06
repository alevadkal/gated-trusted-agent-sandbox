#!/usr/bin/python3 -I
"""Offline test of `pull-files --task` (X-6) in sandbox.sh: podman (inspect only) and rsync are
stubs; rsync logs its arguments. Checks the path charset, the exclusion list host/task/pull-exclude
(refused without --all, allowed with it) and the rsync options (no links, no setuid, no group/other
write, no exec bit on files)."""
# req: X-6
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SH = os.path.join(ROOT, "sandbox.sh")
T = os.path.realpath(tempfile.mkdtemp(prefix="pull-files-test-"))
import atexit
atexit.register(shutil.rmtree, T, True)
HOME, STUB, WD = (os.path.join(T, x) for x in ("home", "bin", "wd"))
LOG = os.path.join(T, "rsync.log")
for d in (HOME, STUB, WD):
    os.makedirs(d)
with open(os.path.join(STUB, "podman"), "w") as f:       # running(): podman inspect -> true
    f.write('#!/bin/sh\n[ "$1" = inspect ] && { echo true; exit 0; }\nexit 1\n')
with open(os.path.join(STUB, "rsync"), "w") as f:        # one argument per line, "--" between calls
    f.write('#!/bin/sh\nfor a; do printf "%%s\\n" "$a"; done >> "%s"\necho -- >> "%s"\n' % (LOG, LOG))
for tool in ("podman", "rsync"):
    os.chmod(os.path.join(STUB, tool), 0o755)
ENV = {"PATH": STUB + ":/usr/bin:/bin", "HOME": HOME, "XDG_RUNTIME_DIR": T, "LANG": "C"}
fails = 0


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + extra))
    fails += 0 if cond else 1


def pull(*args):
    """Returns (rc, output, rsync arguments of this call or None if rsync did not run)."""
    if os.path.exists(LOG):
        os.remove(LOG)
    r = subprocess.run([SH, "pull-files", "--task", *args], cwd=WD, env=ENV, capture_output=True, text=True)
    rs = None
    if os.path.exists(LOG):
        with open(LOG) as f:
            rs = f.read().split("\n")[:-2]
    return r.returncode, r.stdout + r.stderr, rs


# req: X-6 -- path charset
for bad in ("a b", "a;b", "a$b", "a`b", "a*b", "a\nb", "a'b", chr(0xe4)):
    rc, out, rs = pull(bad)
    ok(rc != 0 and "invalid characters" in out and rs is None, "bad charset refused: %r" % bad, out)
rc, out, rs = pull("../x")
ok(rc != 0 and "without .." in out and rs is None, "path with .. refused", out)
rc, out, rs = pull("/etc")
ok(rc != 0 and "relative" in out and rs is None, "absolute path refused", out)
rc, out, rs = pull()
ok(rc != 0 and "usage" in out and rs is None, "no path: usage", out)

# req: X-6 -- exclusion list
for p in ("proj/.git/config", ".git", "a/CLAUDE.md", "x/.claude/settings.json", "d/HEAD", "agnt-snbx.conf"):
    rc, out, rs = pull(p)
    ok(rc != 0 and "excluded by default" in out and "--all" in out and rs is None,
       "excluded path refused without --all: " + p, out)
    rc, out, rs = pull("--all", p)
    ok(rc == 0 and rs is not None, "excluded path allowed with --all: " + p, out)
rc, out, rs = pull("--all", "proj/CLAUDE.md")
ok(rs is not None and not any(a.startswith("--exclude=") for a in rs), "--all: no --exclude options", str(rs))
rc, out, rs = pull("proj/.git/")
ok(rc != 0 and "excluded" in out, "trailing slash does not bypass the exclusion", out)

# req: X-6 -- rsync command line
rc, out, rs = pull("build/out.txt")
ok(rc == 0 and rs is not None, "plain path is pulled", out)
rs = rs or []
ok("--chmod=ug-s,go-w,Fa-x" in rs, "rsync drops setuid/setgid, group/other write and file exec bits", str(rs))
ok("--no-links" in rs and "-rtp" in rs, "rsync: no symlinks, recursive, times, perms", str(rs))
ok(any(a.startswith("--rsh=podman exec") for a in rs), "rsync goes through podman exec", str(rs))
ok("--exclude=.git" in rs and "--exclude=CLAUDE.md" in rs, "default run passes the exclusion list to rsync", str(rs))
ok(rs[-2:] == ["agnt-snbx-task:/work/build/out.txt", WD + "/sandbox-out/"],
   "source is TARGET:/work/<path>, destination is ./sandbox-out/", str(rs))
ok(os.path.isdir(os.path.join(WD, "sandbox-out")), "sandbox-out/ created")
rc, out, rs = pull("dir/")
ok(rs and rs[-2] == "agnt-snbx-task:/work/dir", "trailing slash stripped from the source", str(rs))

# req: X-6 -- sandbox-out as a symlink is refused
shutil.rmtree(os.path.join(WD, "sandbox-out"))
os.symlink(T, os.path.join(WD, "sandbox-out"))
rc, out, rs = pull("a")
ok(rc != 0 and "symlink" in out and rs is None, "sandbox-out symlink refused", out)

shutil.rmtree(T)
print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
