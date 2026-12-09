#!/usr/bin/python3 -I
"""Offline test of the cleanup after a refused `agnt-snbx new` (M-4e, with M-4 and M-4c), written from the
requirement text (N-15): a refused `new DIR` removes exactly what it created -- DIR if it did not exist,
its sandbox-out, and the missing parents of DIR it created, each only if empty -- and never anything that
existed before. Every case compares a snapshot of the whole temp tree before and after the refused run.
Refusals used: DIR inside REPO, DIR inside an engine clone, mkdir failing on a regular file in the path.
podman and systemctl are stubs; HOME and everything else is in a temporary directory removed at exit."""
import atexit
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SH = os.path.join(ROOT, "sandbox.sh")
T = os.path.realpath(tempfile.mkdtemp(prefix="sbx-new-undo-test-"))
atexit.register(shutil.rmtree, T, True)
HOME = os.path.join(T, "home")
STUB = os.path.join(T, "bin")
LOG = os.path.join(T, "calls.log")
REG = os.path.join(HOME, ".config", "agnt-snbx", "sandboxes")
W = os.path.join(T, "w")            # the area the cases work in (snapshotted)
os.makedirs(HOME)
os.makedirs(STUB)
os.makedirs(W)
for tool in ("podman", "systemctl"):  # podman volume exists -> no (exit 1): no leftover volumes
    with open(os.path.join(STUB, tool), "w") as f:
        f.write('#!/bin/sh\necho "%s $*" >> "%s"\nexit 1\n' % (tool, LOG))
    os.chmod(os.path.join(STUB, tool), 0o755)
ENV = {"PATH": STUB + ":/usr/bin:/bin", "HOME": HOME, "XDG_RUNTIME_DIR": T, "LANG": "C"}
fails = 0


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + extra))
    fails += 0 if cond else 1


def run(*args, cwd=W):
    r = subprocess.run([SH, *args], cwd=cwd, env=ENV, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def git_init(d):
    subprocess.run(["git", "init", "-q", d], check=True)


def snapshot(top=T):
    """Every path under top (no following of links): type, link target, file content hash."""
    snap = {}
    for dp, dns, fns in os.walk(top):
        for n in dns + fns:
            p = os.path.join(dp, n)
            if p == LOG:
                continue
            if os.path.islink(p):
                snap[p] = ("link", os.readlink(p))
            elif os.path.isdir(p):
                snap[p] = ("dir",)
            else:
                with open(p, "rb") as f:
                    snap[p] = ("file", hashlib.sha256(f.read()).hexdigest())
    return snap


def diff(before, after):
    gone = sorted(set(before) - set(after))
    new = sorted(set(after) - set(before))
    changed = sorted(p for p in set(before) & set(after) if before[p] != after[p])
    return gone, new, changed


def refused(label, args, cwd=W, msg=None, top=T):
    """Run a `new` that must be refused; the tree under top must be exactly as before."""
    before = snapshot(top)
    rc, out = run("new", *args, cwd=cwd)
    after = snapshot(top)
    gone, new, changed = diff(before, after)
    ok(rc != 0 and (msg is None or msg in out), label + ": refused", f"rc={rc} out={out!r}")
    ok(not gone and not new and not changed, label + ": tree exactly as before",
       f"removed={gone} left={new} changed={changed} out={out!r}")
    ok(not os.path.lexists(os.path.join(REG, "zeta")), label + ": no registry entry")


def mkfile(p, text="keep\n"):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


REPO = os.path.join(W, "repo")
git_init(REPO)
mkfile(os.path.join(REPO, "README"))
R = ("--name", "zeta", "--repo", REPO)
INREPO = "outside REPO"

# req: M-4e M-4c
# Plain cases: DIR new / DIR existing and empty / missing parents.
refused("new DIR inside REPO, no missing parents", [os.path.join(REPO, "sbx"), *R], msg=INREPO)
refused("new DIR with three missing parents", [os.path.join(REPO, "a", "b", "c", "sbx"), *R], msg=INREPO)
os.makedirs(os.path.join(REPO, "empty"))
refused("DIR exists and is empty: it stays, sandbox-out goes", [os.path.join(REPO, "empty"), *R], msg=INREPO)
refused("pre-existing EMPTY parent stays (existed before, even though empty)",
        [os.path.join(REPO, "empty", "n1", "sbx"), *R], msg=INREPO)
refused("DIR with trailing slash and doubled slashes",
        [os.path.join(REPO, "d1") + "//d2///sbx/", *R], msg=INREPO)
refused("DIR named with a space and a leading dash",
        [os.path.join(REPO, "sp ace", "-x", "sbx"), *R], msg=INREPO)

# A parent that is (or appears) non-empty: its contents and itself stay.
mkfile(os.path.join(REPO, "full", "s1", "f"))
mkfile(os.path.join(REPO, "full", ".hidden"))
refused("pre-existing non-empty parent with a file", [os.path.join(REPO, "full", "s1", "n1", "sbx"), *R], msg=INREPO)
refused("pre-existing parent holding only a dot file", [os.path.join(REPO, "full", "n2", "sbx"), *R], msg=INREPO)
os.makedirs(os.path.join(REPO, "onlydir", "sub"))
refused("pre-existing parent holding only an empty subdirectory",
        [os.path.join(REPO, "onlydir", "n3", "sbx"), *R], msg=INREPO)

# Relative DIR, from several working directories.
refused("relative DIR", ["r1/r2/sbx", *R], cwd=REPO, msg=INREPO)
refused("relative DIR with ./", ["./r4/./r5/sbx", *R], cwd=REPO, msg=INREPO)
refused("relative DIR '.' = cwd, existing and empty", [".", *R], cwd=os.path.join(REPO, "empty"), msg=INREPO)
refused("relative DIR starting with ..", ["../r3/sbx", *R], cwd=os.path.join(REPO, "empty"), msg=INREPO)
refused("relative DIR of one component in an existing empty cwd", ["sbx", *R],
        cwd=os.path.join(REPO, "empty"), msg=INREPO)

# '..' in DIR.
refused("'..' inside created parents: a/x/../sbx creates a, a/x, a/sbx",
        [os.path.join(REPO, "a", "x", "..", "sbx"), *R], msg=INREPO)
refused("'..' back into an existing empty directory",
        [os.path.join(REPO, "x1", "..", "empty", "sbx"), *R], msg=INREPO)
refused("'..' back into an existing non-empty directory",
        [os.path.join(REPO, "x1", "x2", "..", "..", "full", "sbx"), *R], msg=INREPO)
refused("'..' out of an existing directory into a new one",
        [os.path.join(REPO, "full", "s1", "..", "..", "n4", "sbx"), *R], msg=INREPO)
refused("'..' that ends at DIR = an existing empty directory",
        [os.path.join(REPO, "x3", "x4", "..", "..", "empty"), *R], msg=INREPO)
refused("'..' as the last component of DIR",
        [os.path.join(REPO, "x5", "x6", ".."), *R], msg=INREPO)

# Symlinked parents. The links (and their targets) existed before: they must stay.
os.symlink(os.path.join(REPO, "empty"), os.path.join(W, "lnk-in"))         # outside REPO -> into REPO
refused("parent is a symlink from outside into REPO",
        [os.path.join(W, "lnk-in", "n5", "sbx"), *R], msg=INREPO)
refused("DIR itself is a symlink to an existing empty directory in REPO",
        [os.path.join(W, "lnk-in"), *R], msg=INREPO)
os.symlink("empty", os.path.join(REPO, "lnk-rel"))                           # relative link inside REPO
refused("parent is a relative symlink inside REPO",
        [os.path.join(REPO, "lnk-rel", "n6", "n7", "sbx"), *R], msg=INREPO)
os.makedirs(os.path.join(REPO, "deep", "er"))
os.symlink(os.path.join(REPO, "deep", "er"), os.path.join(W, "lnk-deep"))
# The kernel resolves lnk-deep/.. to REPO/deep (not W): the new dirs land under REPO/deep;
# W/n8 must never appear, REPO/deep/n8 must be removed again.
refused("'..' after a symlink resolves physically",
        [os.path.join(W, "lnk-deep", "..", "n8", "sbx"), *R], msg=INREPO)
os.symlink(os.path.join(REPO, "nowhere"), os.path.join(W, "lnk-dangling"))
refused("dangling symlink as a parent (mkdir fails or lands in REPO)",
        [os.path.join(W, "lnk-dangling", "sbx"), *R])
LOOP = os.path.join(W, "lnk-loop")
os.symlink(LOOP, LOOP)
refused("symlink loop as a parent", [os.path.join(LOOP, "sbx"), *R])

# mkdir -p itself fails half way: what it created so far goes, the blocking file stays.
mkfile(os.path.join(W, "plainfile"))
refused("mkdir fails on a regular file after creating parents",
        [os.path.join(W, "m1", "m2", "..", "..", "plainfile", "sbx"), "--name", "zeta"])
refused("DIR's parent is a regular file", [os.path.join(W, "plainfile", "sbx"), "--name", "zeta"])

# Refused inside an engine clone (M-3 detection), not inside REPO.
ENG = os.path.join(W, "engine-clone")
mkfile(os.path.join(ENG, ".agnt-snbx-engine"), "agnt-snbx engine repo marker\n")   # M-26 marker
mkfile(os.path.join(ENG, "host", "keep"))                  # a non-empty subdir for the cases below
git_init(ENG)
subprocess.run(["git", "-C", ENG, "add", "-A"], check=True)
subprocess.run(["git", "-C", ENG, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"], check=True)
refused("inside an engine clone with missing parents",
        [os.path.join(ENG, "e1", "e2", "sbx"), "--name", "zeta"], msg="outside the engine")
refused("inside an engine clone, relative with '..'",
        ["e1/../e3/sbx", "--name", "zeta"], cwd=os.path.join(ENG, "host"), msg="outside the engine")
refused("inside an engine clone, DIR = existing directory with content is refused before mkdir",
        [os.path.join(ENG, "host"), "--name", "zeta"], msg="not an empty directory")

# Sanity: the same kind of path outside REPO is accepted, so the refusals above are about the path
# being inside REPO / the engine, not about the path shape. The created tree stays on success.
# req: M-4
OUT = os.path.join(W, "ok", "p1", "..", "p2", "sbx")
rc, out = run("new", OUT, *R)
ok(rc == 0 and os.path.isfile(os.path.join(W, "ok", "p2", "sbx", "agnt-snbx.conf"))
   and os.path.isdir(os.path.join(W, "ok", "p2", "sbx", "sandbox-out")),
   "accepted new with '..' outside REPO creates the sandbox", out)

sys.exit(1 if fails else 0)
