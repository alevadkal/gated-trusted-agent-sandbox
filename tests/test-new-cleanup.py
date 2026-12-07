#!/usr/bin/python3 -I
"""Offline test of M-4e "Left": whenever `agnt-snbx new` stops without success after it created
something -- any refusal or error, and an interrupt by SIGINT, SIGTERM or SIGHUP -- it removes
exactly what it created (the files it wrote, sandbox-out, DIR if DIR did not exist, the parents it
created); nothing that existed before `new` is changed or removed; a successful `new` removes
nothing. Written from the requirement text only (N-15 test agent).

Failure points (F12 in the row): the conf copy fails (the engine has no agnt-snbx.conf.example),
set_conf cannot write (a read-only example makes the copied conf read-only), check_reg refuses
(the name was registered meanwhile: to a live directory, or to a gone one and the re-point prompt
is answered no / gets EOF), the registration itself fails (read-only registry), and interrupts at
three points (after mkdir, after the conf copy, at the re-point prompt). Plus the refusals that
already clean up, the refusals before anything is created, and successful runs.

Registry dir missing before `new` (F12, M-4e): ~/.config/agnt-snbx/sandboxes does not exist (with
or without ~/.config); a failed conf copy, a failed set_conf, a failed registration (read-only
~/.config) and an interrupt before the registry dir is created leave no trace of it, ~/.config
stays when it existed; a successful `new` keeps the registry dir and its parents.

Every case compares a snapshot of the whole temp tree before and after (type, mode, link target,
file content; not mtimes). `sandbox.sh` is copied into temporary engine directories (so the conf
example can be removed or made read-only); podman, systemctl, git and cp are stubs/wrappers in a
temporary PATH directory, HOME is temporary; everything is removed at exit (N-13). No podman."""
# req: M-4e M-4c M-4
import atexit
import hashlib
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
REAL_GIT = shutil.which("git")
REAL_CP = shutil.which("cp")
REAL_MKDIR = shutil.which("mkdir")
T = os.path.realpath(tempfile.mkdtemp(prefix="sbx-new-cleanup-test-"))
PROCS = []                    # process groups started by this test: killed at exit


def cleanup():
    for pid in PROCS:
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass
    for dp, dns, fns in os.walk(T):     # read-only dirs made by the test must not block rmtree
        for n in dns:
            p = os.path.join(dp, n)
            if not os.path.islink(p):
                os.chmod(p, 0o755)
    shutil.rmtree(T, True)


atexit.register(cleanup)
HOME = os.path.join(T, "home")
STUB = os.path.join(T, "bin")
CTL = os.path.join(T, "ctl")          # control files of the stubs (not snapshotted)
LOG = os.path.join(T, "calls.log")    # not snapshotted
REG = os.path.join(HOME, ".config", "agnt-snbx", "sandboxes")
W = os.path.join(T, "w")              # where the sandbox directories go
for d in (HOME, STUB, CTL, W, REG):   # the registry dir exists before every case
    os.makedirs(d)
IGNORE = {CTL, LOG}

BLOCK = '''block() {   # signal "ready", then wait for "go" (at most ~10 s)
    : > "%(ctl)s/ready"
    i=0
    while [ ! -e "%(ctl)s/go" ] && [ $i -lt 200 ]; do sleep 0.05; i=$((i + 1)); done
}
''' % {"ctl": CTL}
STUBS = {
    # podman: `volume exists` -> no (exit 1) unless ctl/vol-exists; ctl/reg-link "NAME TARGET":
    # someone registers NAME meanwhile (between new's first registry check and check_reg).
    "podman": '''#!/bin/sh
echo "podman $*" >> "%(log)s"
if [ -f "%(ctl)s/reg-link" ]; then
    read -r n t < "%(ctl)s/reg-link"
    [ -L "%(reg)s/$n" ] || ln -s "$t" "%(reg)s/$n"
fi
[ -e "%(ctl)s/vol-exists" ] && exit 0
exit 1
''',
    "systemctl": '''#!/bin/sh
echo "systemctl $*" >> "%(log)s"
exit 1
''',
    # git: real git; with ctl/block-git it first blocks (new runs git only after mkdir -p, in_engine)
    "git": '''#!/bin/sh
%(block)s
[ -e "%(ctl)s/block-git" ] && block
exec "%(git)s" "$@"
''',
    # cp: real cp; with ctl/block-cp it blocks after copying (the conf is written by then)
    "cp": '''#!/bin/sh
%(block)s
"%(cp)s" "$@"; st=$?
[ -e "%(ctl)s/block-cp" ] && block
exit $st
''',
    # mkdir: real mkdir; with ctl/block-mkdir it blocks before creating the registry directory
    # (new has recorded it by then; check_reg has not run yet)
    # with ctl/mkdir-fail it reports failure after creating the registry dir (the dirs are there)
    "mkdir": '''#!/bin/sh
%(block)s
case "$*" in *agnt-snbx/sandboxes*) [ -e "%(ctl)s/block-mkdir" ] && block ;; esac
"%(mkdir)s" "$@"; st=$?
case "$*" in *agnt-snbx/sandboxes*) [ -e "%(ctl)s/mkdir-fail" ] && st=1 ;; esac
exit $st
''',
}
for tool, text in STUBS.items():
    p = os.path.join(STUB, tool)
    with open(p, "w") as f:
        f.write(text % {"log": LOG, "ctl": CTL, "reg": REG, "block": BLOCK, "git": REAL_GIT, "cp": REAL_CP,
                        "mkdir": REAL_MKDIR})
    os.chmod(p, 0o755)


def engine(name, example):
    """A temporary engine dir with a copy of sandbox.sh; example: 'ok', 'missing' or 'readonly'."""
    d = os.path.join(T, name)
    os.makedirs(d)
    shutil.copy(os.path.join(ROOT, "sandbox.sh"), d)
    if example != "missing":
        shutil.copy(os.path.join(ROOT, "agnt-snbx.conf.example"), d)
        if example == "readonly":
            os.chmod(os.path.join(d, "agnt-snbx.conf.example"), 0o444)
    return os.path.join(d, "sandbox.sh")


ENG = engine("engine", "ok")
ENG_NOEX = engine("engine-noex", "missing")
ENG_RO = engine("engine-ro", "readonly")
ENV = {"PATH": STUB + ":/usr/bin:/bin", "HOME": HOME, "XDG_RUNTIME_DIR": T, "LANG": "C"}
fails = 0


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + extra))
    fails += 0 if cond else 1


def snapshot():
    snap = {}
    for dp, dns, fns in os.walk(T):
        dns[:] = [n for n in dns if os.path.join(dp, n) not in IGNORE]
        for n in dns + fns:
            p = os.path.join(dp, n)
            if p in IGNORE:
                continue
            st = os.lstat(p)
            mode = stat.S_IMODE(st.st_mode)
            if stat.S_ISLNK(st.st_mode):
                snap[p] = ("link", os.readlink(p))
            elif stat.S_ISDIR(st.st_mode):
                snap[p] = ("dir", mode)
            else:
                try:
                    with open(p, "rb") as f:
                        h = hashlib.sha256(f.read()).hexdigest()
                except OSError:
                    h = "unreadable"
                snap[p] = ("file", mode, h)
    return snap


def diff(before, after):
    gone = sorted(set(before) - set(after))
    new = sorted(set(after) - set(before))
    changed = sorted(p for p in set(before) & set(after) if before[p] != after[p])
    return gone, new, changed


def ctl(*names, **files):
    for n in os.listdir(CTL):
        os.remove(os.path.join(CTL, n))
    for n in names:
        open(os.path.join(CTL, n), "w").close()
    for n, text in files.items():
        with open(os.path.join(CTL, n.replace("_", "-")), "w") as f:
            f.write(text)


def run(args, sh=ENG, stdin="", cwd=W):
    r = subprocess.run([sh, "new", *args], cwd=cwd, env=ENV, input=stdin, capture_output=True,
                       text=True, timeout=60)
    return r.returncode, r.stdout + r.stderr


def check_tree(label, before, extra=None):
    """The tree must be exactly `before`, plus `extra` {path: entry} made by someone else."""
    want = dict(before)
    want.update(extra or {})
    gone, new, changed = diff(want, snapshot())
    ok(not gone and not new and not changed, label + ": exactly what existed before is left",
       f"removed={gone} left={new} changed={changed}")


def failed(label, args, sh=ENG, stdin="", msg=None, extra=None, cwd=W):
    """A `new` that must stop without success; the tree must be as before (+ extra)."""
    before = snapshot()
    rc, out = run(args, sh=sh, stdin=stdin, cwd=cwd)
    ok(rc != 0 and (msg is None or msg in out), label + ": stops without success",
       f"rc={rc} out={out!r}")
    check_tree(label, before, extra)
    return out


counter = [0]


def fresh(pre_dir=False, parents=2):
    """A new sandbox name and a DIR under W with `parents` missing parents (or an existing empty DIR)."""
    counter[0] += 1
    name = "c%d" % counter[0]
    if pre_dir:
        d = os.path.join(W, "pre%d" % counter[0])
        os.makedirs(d)
        return name, d
    parts = ["p%d_%d" % (counter[0], i) for i in range(parents)]
    return name, os.path.join(W, *parts, "sbx")


def unlink_reg(name):
    p = os.path.join(REG, name)
    if os.path.lexists(p):
        os.remove(p)


# --- 1. Refusals before anything is created: nothing changes --------------------------------------
# req: M-4e M-4c
ctl()
name, d = fresh()
os.symlink(os.path.join(W, "elsewhere"), os.path.join(REG, name))
failed("name already registered", [d, "--name", name], msg="already exists")
unlink_reg(name)
name, d = fresh(pre_dir=True)
with open(os.path.join(d, "keep"), "w") as f:
    f.write("keep\n")
failed("DIR exists and is not empty", [d, "--name", name], msg="not an empty directory")
name, d = fresh()
failed("bad name", [d, "--name", "Bad-Name"])
ctl("vol-exists")
name, d = fresh()
failed("leftover volumes of an earlier sandbox", [d, "--name", name], msg="still exists")
ctl()
name, d = fresh()
failed("--repo is not a git repo", [d, "--name", name, "--repo", os.path.join(W, "no-such-repo")],
       msg="--repo")

# --- 2. Refusals after mkdir -p (already cleaned up by the current code) ---------------------------
REPO = os.path.join(W, "repo")
subprocess.run([REAL_GIT, "init", "-q", REPO], check=True, env=ENV)
name, d = fresh()
failed("DIR inside REPO, missing parents",
       [os.path.join(REPO, "a1", "a2", "sbx"), "--name", name, "--repo", REPO], msg="outside REPO")
os.makedirs(os.path.join(REPO, "empty"))
failed("DIR inside REPO, existing empty DIR stays",
       [os.path.join(REPO, "empty"), "--name", name, "--repo", REPO], msg="outside REPO")
failed("DIR inside the engine, missing parents",
       [os.path.join(T, "engine", "e1", "sbx"), "--name", name], msg="outside the engine")
with open(os.path.join(W, "plainfile"), "w") as f:
    f.write("keep\n")
failed("mkdir fails on a regular file after creating parents",
       [os.path.join(W, "m1", "m2", "..", "..", "plainfile", "sbx"), "--name", name])

# --- 3. F12: errors after the sandbox directory was made -------------------------------------------
name, d = fresh()
failed("conf copy fails (no agnt-snbx.conf.example), missing parents", [d, "--name", name], sh=ENG_NOEX)
name, d = fresh(pre_dir=True)
failed("conf copy fails, existing empty DIR stays empty", [d, "--name", name], sh=ENG_NOEX)
name, d = fresh(parents=0)
failed("conf copy fails, DIR without missing parents", [d, "--name", name], sh=ENG_NOEX)

name, d = fresh()
failed("set_conf cannot write the conf (read-only example), missing parents", [d, "--name", name],
       sh=ENG_RO)
name, d = fresh(pre_dir=True)
failed("set_conf cannot write the conf, existing empty DIR stays empty", [d, "--name", name], sh=ENG_RO)

# check_reg: the name is registered meanwhile (the podman stub registers it during the volume check)
LIVE = os.path.join(W, "live-sandbox")
os.makedirs(LIVE)
GONE = os.path.join(W, "gone-sandbox")
for how, target, stdin, msg in (("to a live directory", LIVE, "", "belongs to"),
                                ("to a gone directory, re-point answered no", GONE, "no\n", "cancelled"),
                                ("to a gone directory, re-point prompt gets EOF", GONE, "", None)):
    for pre in (False, True):
        name, d = fresh(pre_dir=pre)
        ctl(reg_link="%s %s\n" % (name, target))
        link = os.path.join(REG, name)
        failed("check_reg refuses: name registered meanwhile %s%s" % (how, ", existing empty DIR" if pre else ""),
               [d, "--name", name], stdin=stdin, msg=msg, extra={link: ("link", target)})
        ok(os.path.islink(link) and os.readlink(link) == target,
           "  ... the registration made by someone else is kept as it was")
        ctl()
        unlink_reg(name)

# the registration itself fails: the registry directory is read-only
os.chmod(REG, 0o555)
name, d = fresh()
failed("registration fails (read-only registry), missing parents", [d, "--name", name])
name, d = fresh(pre_dir=True)
failed("registration fails, existing empty DIR stays empty", [d, "--name", name])
os.chmod(REG, 0o755)

# --- 4. Interrupts: SIGINT (Ctrl-C: the process group), SIGTERM (kill PID), SIGHUP (the group) ------
SIGS = (("SIGINT", signal.SIGINT, True), ("SIGTERM", signal.SIGTERM, False), ("SIGHUP", signal.SIGHUP, True))


def interrupted(label, point, signame, sig, group, pre=False):
    name, d = fresh(pre_dir=pre)
    extra = {}
    if point == "prompt":
        ctl(reg_link="%s %s\n" % (name, GONE))
        extra = {os.path.join(REG, name): ("link", GONE)}
    else:
        ctl("block-" + point)
    label = "%s at %s%s: %s" % (signame, label, ", existing empty DIR" if pre else "", d)
    before = snapshot()
    p = subprocess.Popen([ENG, "new", d, "--name", name], cwd=W, env=ENV, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    PROCS.append(p.pid)
    out = []
    reader = threading.Thread(target=lambda: out.append(p.stdout.read()), daemon=True)
    reader.start()
    reached = False
    deadline = time.time() + 20
    while time.time() < deadline and p.poll() is None:
        if point == "prompt":
            # the prompt itself is printed only on a terminal: wait for the conf and .gitignore
            # (written before check_reg), then give bash time to get into `read`
            reached = all(os.path.exists(os.path.join(os.path.realpath(d), f))
                          for f in ("agnt-snbx.conf", ".gitignore"))
        else:
            reached = os.path.exists(os.path.join(CTL, "ready"))
        if reached:
            break
        time.sleep(0.02)
    time.sleep(0.3)
    ok(reached and p.poll() is None, label + ": the interrupt point is reached",
       "rc=%s" % p.poll())
    if p.poll() is None:
        if group:
            os.killpg(p.pid, sig)
        else:
            os.kill(p.pid, sig)
    open(os.path.join(CTL, "go"), "w").close()      # a blocking stub returns now
    try:
        rc = p.wait(timeout=20)
    except subprocess.TimeoutExpired:
        rc = "timeout"
    try:
        os.killpg(p.pid, signal.SIGKILL)            # nothing of this run may outlive the case
    except OSError:
        pass
    p.stdin.close()
    reader.join(5)
    time.sleep(0.1)
    ok(rc != 0, label + ": stops without success", "rc=%s out=%r" % (rc, out))
    check_tree(label, before, extra)
    ctl()
    unlink_reg(name)


for signame, sig, group in SIGS:
    interrupted("mkdir done, in_engine running git", "git", signame, sig, group)
    interrupted("conf copied (cp)", "cp", signame, sig, group)
    interrupted("the re-point prompt (all files written)", "prompt", signame, sig, group)
interrupted("conf copied (cp)", "cp", "SIGINT", signal.SIGINT, True, pre=True)
interrupted("the re-point prompt (all files written)", "prompt", "SIGTERM", signal.SIGTERM, False, pre=True)

# --- 5. Success removes nothing ---------------------------------------------------------------------
# req: M-4e M-4


def succeeded(label, args, made, stdin="", link_to=None):
    before = snapshot()
    rc, out = run(args, stdin=stdin)
    after = snapshot()
    gone, new, changed = diff(before, after)
    ok(rc == 0, label + ": succeeds", out)
    missing = [m for m in made if m not in after]
    ok(not missing, label + ": everything it created is there", "missing=%s" % missing)
    ok(not gone, label + ": nothing removed", "removed=%s" % gone)
    if link_to:
        ok(os.path.realpath(os.path.join(REG, args[2])) == link_to, label + ": registered", out)


name, d = fresh()
succeeded("new with missing parents", [d, "--name", name],
          [os.path.dirname(os.path.dirname(d)), os.path.dirname(d), d,
           d + "/sandbox-out", d + "/agnt-snbx.conf", d + "/.gitignore", os.path.join(REG, name)], link_to=d)
name, d = fresh(pre_dir=True)
succeeded("new in an existing empty DIR", [d, "--name", name],
          [d, d + "/sandbox-out", d + "/agnt-snbx.conf", d + "/.gitignore", os.path.join(REG, name)], link_to=d)
name, d = fresh()
ctl(reg_link="%s %s\n" % (name, GONE))
succeeded("new after a re-point answered yes", [d, "--name", name],
          [d, d + "/sandbox-out", d + "/agnt-snbx.conf", d + "/.gitignore"], stdin="yes\n", link_to=d)
ctl()

# --- 6. F12: the registry dir (and its missing parents) did not exist before 'new' -----------------
# req: M-4e M-6
# Before each case ~/.config/agnt-snbx is removed (the registry dir does not exist); ~/.config
# exists in some cases and must stay after a stop. The mkdir stub makes the interrupt point
# "after new recorded the registry dir, before it is created".
CONFIG = os.path.join(HOME, ".config")


def no_registry(keep_config):
    if os.path.isdir(CONFIG):
        os.chmod(CONFIG, 0o755)     # a read-only ~/.config of an earlier case
    shutil.rmtree(CONFIG, True)
    if keep_config:
        os.makedirs(CONFIG)


for keep in (False, True):
    tag = ", ~/.config exists" if keep else ", no ~/.config"
    no_registry(keep)
    name, d = fresh()
    failed("registry missing, conf copy fails" + tag, [d, "--name", name], sh=ENG_NOEX)
    ok(not os.path.lexists(os.path.join(CONFIG, "agnt-snbx")) and os.path.isdir(CONFIG) == keep,
       "registry missing, conf copy fails" + tag + ": ~/.config/agnt-snbx gone, ~/.config as before")
    no_registry(keep)
    name, d = fresh()
    failed("registry missing, set_conf fails (read-only example)" + tag, [d, "--name", name], sh=ENG_RO)
    no_registry(keep)     # the registry dir is created, then the registration step reports failure
    name, d = fresh()
    ctl("mkdir-fail")
    failed("registry missing, registry dir created then registration fails" + tag, [d, "--name", name])
    ctl()
    if keep:    # mkdir -p of the registry dir fails: its parent is read-only
        no_registry(keep)
        name, d = fresh()
        os.chmod(CONFIG, 0o555)
        failed("registry missing, registration fails (read-only ~/.config)", [d, "--name", name])
        os.chmod(CONFIG, 0o755)
    for signame, sig, group in SIGS:
        no_registry(keep)
        interrupted("registry dir recorded, before mkdir" + tag, "mkdir", signame, sig, group)

no_registry(False)
name, d = fresh()
succeeded("registry missing, new succeeds, no ~/.config",
          [d, "--name", name],
          [CONFIG, os.path.join(CONFIG, "agnt-snbx"), REG, d, d + "/sandbox-out",
           d + "/agnt-snbx.conf", d + "/.gitignore", os.path.join(REG, name)], link_to=d)
no_registry(True)
name, d = fresh()
succeeded("registry missing, new succeeds, ~/.config exists",
          [d, "--name", name],
          [os.path.join(CONFIG, "agnt-snbx"), REG, d, d + "/sandbox-out",
           d + "/agnt-snbx.conf", d + "/.gitignore", os.path.join(REG, name)], link_to=d)
ctl()

sys.exit(1 if fails else 0)
