#!/usr/bin/python3 -I
"""Offline test of the sandbox directory (M-4), registry (M-6) and CLI lookup (M-7) in sandbox.sh.
podman and systemctl are stubs (calls logged); HOME is a temporary directory."""
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SH = os.path.join(ROOT, "sandbox.sh")
T = os.path.realpath(tempfile.mkdtemp(prefix="sbx-dir-test-"))
import atexit
atexit.register(shutil.rmtree, T, True)
HOME = os.path.join(T, "home")
STUB = os.path.join(T, "bin")
LOG = os.path.join(T, "calls.log")
REG = os.path.join(HOME, ".config", "agnt-snbx", "sandboxes")
os.makedirs(HOME)
os.makedirs(STUB)
for tool in ("podman", "systemctl"):
    with open(os.path.join(STUB, tool), "w") as f:
        f.write('#!/bin/sh\necho "%s $*" >> "%s"\n'
                'case "$*" in *is-active*agnt-snbx-auth-watch*) exit 0;; esac\n'
                'if [ "$1 $2" = "volume exists" ] && grep -qx "$3" "%s/volumes" 2>/dev/null; then exit 0; fi\nexit 1\n'
                % (tool, LOG, T))
    os.chmod(os.path.join(STUB, tool), 0o755)
ENV = {"PATH": STUB + ":/usr/bin:/bin", "HOME": HOME, "XDG_RUNTIME_DIR": T, "LANG": "C"}
fails = 0


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + extra))
    fails += 0 if cond else 1


def run(*args, cwd=T, stdin=""):
    r = subprocess.run([SH, *args], cwd=cwd, env=ENV, input=stdin, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def conf(d):
    with open(os.path.join(d, "agnt-snbx.conf")) as f:
        return f.read()


# req: M-4
A = os.path.join(T, "sb", "a")
rc, out = run("new", A, "--name", "alpha")
ok(rc == 0, "new creates a sandbox", out)
ok("NAME=alpha\n" in conf(A) and "REPO=\n" in conf(A), "agnt-snbx.conf has NAME, empty REPO")
with open(os.path.join(A, ".gitignore")) as f:
    gi = f.read()
ok("compose.vars" in gi and "sandbox-out/" in gi, ".gitignore lists compose.vars and sandbox-out/")
ok(os.path.isdir(os.path.join(A, "sandbox-out")), "sandbox-out/ created")
ok(os.readlink(os.path.join(REG, "alpha")) == A, "registry alpha -> directory")

rc, out = run("new", os.path.join(T, "sb", "b"), "--name", "alpha")
ok(rc != 0 and "already exists" in out and "agnt-snbx rm alpha" in out, "new refuses a registered name, says what to do", out)
ok(not os.path.exists(os.path.join(T, "sb", "b")), "refused new leaves no directory")
rc, out = run("new", A, "--name", "beta")
ok(rc != 0 and "not an empty directory" in out, "new refuses a non-empty directory", out)
rc, out = run("new", os.path.join(T, "x"), "--name", "Bad")
ok(rc != 0 and "bad sandbox name" in out, "new refuses a bad name", out)
rc, out = run("new", os.path.join(ROOT, "tests", "tmp-sbx"), "--name", "gamma")
ok(rc != 0 and "outside the engine" in out and not os.path.exists(os.path.join(ROOT, "tests", "tmp-sbx")),
   "new refuses a directory inside the engine repo", out)
ENGCLONE = os.path.join(T, "engine-clone")         # review of de2c114 finding 3: any engine clone
# req: M-26
os.makedirs(ENGCLONE)
with open(os.path.join(ENGCLONE, ".agnt-snbx-engine"), "w") as f:      # the marker file of the engine repo
    f.write("agnt-snbx engine repo\n")
subprocess.run(["git", "init", "-q", ENGCLONE], check=True)
subprocess.run(["git", "-C", ENGCLONE, "add", "-A"], check=True)
subprocess.run(["git", "-C", ENGCLONE, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"], check=True)
rc, out = run("new", os.path.join(ENGCLONE, "sbx"), "--name", "gamma")
ok(rc != 0 and "outside the engine" in out and not os.path.exists(os.path.join(ENGCLONE, "sbx")),
   "new refuses a directory inside an engine clone at another path (M-3, M-4)", out)
REPO = os.path.join(T, "repo")
subprocess.run(["git", "init", "-q", REPO], check=True)
rc, out = run("new", os.path.join(REPO, "sbx"), "--name", "delta", "--repo", REPO)
ok(rc != 0 and "outside REPO" in out, "new refuses a directory inside REPO", out)
rc, out = run("new", os.path.join(T, "y"), "--name", "eps", "--repo", T)
ok(rc != 0 and "not a git repo" in out, "new refuses a --repo that is not a git repo", out)
D = os.path.join(T, "sb", "d")
rc, out = run("new", D, "--name", "delta", "--repo", REPO)
ok(rc == 0 and f"REPO={REPO}\n" in conf(D), "new --repo writes REPO", out)

# req: M-4
# M-4c: a refusal after mkdir removes only what 'new' created; leftover volumes refuse.
PRE = os.path.join(REPO, "pre-existing")      # inside REPO: refused after mkdir sandbox-out
os.makedirs(PRE)
rc, out = run("new", PRE, "--name", "zeta", "--repo", REPO)
ok(rc != 0 and "outside REPO" in out and os.path.isdir(PRE) and not os.listdir(PRE),
   "refused new keeps a pre-existing empty DIR, removes sandbox-out", out)
os.rmdir(PRE)
rc, out = run("new", os.path.join(REPO, "sbx"), "--name", "zeta", "--repo", REPO)
ok(rc != 0 and not os.path.exists(os.path.join(REPO, "sbx")), "refused new removes a DIR it created", out)

# req: M-4e
# A refusal after mkdir -p also removes the missing parents of DIR it created (only those, only empty).
rc, out = run("new", os.path.join(REPO, "p1", "p2", "sbx"), "--name", "zeta", "--repo", REPO)
ok(rc != 0 and "outside REPO" in out and not os.path.exists(os.path.join(REPO, "p1")),
   "refused new removes the parents it created", out)
KEEP = os.path.join(REPO, "keep")             # pre-existing parent: stays, its new child goes
os.makedirs(KEEP)
rc, out = run("new", os.path.join(KEEP, "q1", "q2", "sbx"), "--name", "zeta", "--repo", REPO)
ok(rc != 0 and os.path.isdir(KEEP) and not os.listdir(KEEP),
   "refused new keeps a pre-existing parent, removes only the created ones", out)
rc, out = run("new", os.path.join("keep", "r1", "sbx"), "--name", "zeta", "--repo", REPO, cwd=REPO)
ok(rc != 0 and os.path.isdir(KEEP) and not os.listdir(KEEP), "same with a relative DIR", out)
rc, out = run("new", os.path.join(KEEP, "d1", "d2", "..", "sbx"), "--name", "zeta", "--repo", REPO)
ok(rc != 0 and os.path.isdir(KEEP) and not os.listdir(KEEP), "same with '..' in DIR", out)
rc, out = run("new", os.path.join(REPO, "x1", "..", "keep", "sbx"), "--name", "zeta", "--repo", REPO)
ok(rc != 0 and os.path.isdir(KEEP) and not os.listdir(KEEP) and not os.path.exists(os.path.join(REPO, "x1")),
   "'..' back into an existing directory: the side parent goes, the existing one stays", out)
FULL = os.path.join(REPO, "full")             # a parent that is not empty is never removed
os.makedirs(os.path.join(FULL, "s1"))
with open(os.path.join(FULL, "s1", "f"), "w") as f:
    f.write("x\n")
rc, out = run("new", os.path.join(FULL, "s1", "n1", "sbx"), "--name", "zeta", "--repo", REPO)
ok(rc != 0 and os.path.isfile(os.path.join(FULL, "s1", "f")) and os.listdir(os.path.join(FULL, "s1")) == ["f"],
   "refused new keeps a non-empty pre-existing parent and its files", out)
shutil.rmtree(KEEP)
shutil.rmtree(FULL)
with open(os.path.join(T, "volumes"), "w") as f:
    f.write("agnt-snbx-theta-home\n")
LV = os.path.join(T, "sb", "lv")
rc, out = run("new", LV, "--name", "theta")
ok(rc != 0 and "agnt-snbx-theta-home" in out and "podman volume rm" in out and "agnt-snbx rm theta" in out
   and not os.path.exists(LV) and not os.path.lexists(os.path.join(REG, "theta")),
   "new refuses leftover volumes of the same NAME, creates nothing", out)
os.remove(os.path.join(T, "volumes"))

# req: M-7 M-3
# Lookup: walk-up and -C. `fetch` stops at "REPO is not set" after the lookup succeeded.
os.makedirs(os.path.join(A, "deep", "er"))
rc, out = run("fetch", cwd=os.path.join(A, "deep", "er"))
ok(rc != 0 and f"not set in {A}/agnt-snbx.conf" in out, "walk-up finds agnt-snbx.conf above", out)
rc, out = run("fetch")
ok(rc != 0 and "no agnt-snbx.conf" in out and "agnt-snbx list" in out, "no sandbox above: refusal says what to do", out)
rc, out = run("fetch", "-C", A)
ok(rc != 0 and f"not set in {A}/agnt-snbx.conf" in out, "-C DIR selects the sandbox", out)
rc, out = run("fetch", "-C", REPO)
ok(rc != 0 and "has no agnt-snbx.conf" in out, "-C DIR without agnt-snbx.conf refused", out)
rc, out = run("push", "--env", "-C", A)
# req: M-26
ok(rc != 0 and "usage: push" in out and "was removed" not in out, "push --env refused, usage error without the old wording (M-26)", out)
rc, out = run("fetch", "--env", "-C", A)
ok(rc != 0 and "usage: fetch" in out and "was removed" not in out, "fetch --env refused, usage error without the old wording (M-26)", out)

# Old key and REPO around the sandbox.
with open(os.path.join(A, "agnt-snbx.conf"), "a") as f:
    f.write("GAME_REPO=/x\n")
rc, out = run("fetch", "-C", A)
ok(rc != 0 and "unknown key GAME_REPO" in out and "is now REPO" not in out,
   "GAME_REPO is an ordinary unknown key (M-26)", out)
with open(os.path.join(A, "agnt-snbx.conf")) as f:
    text = f.read().replace("GAME_REPO=/x\n", "")
with open(os.path.join(A, "agnt-snbx.conf"), "w") as f:
    f.write(text.replace("REPO=\n", f"REPO={T}\n"))
rc, out = run("fetch", "-C", A)
ok(rc != 0 and "inside REPO" in out, "up/fetch refuse a sandbox directory inside REPO", out)
with open(os.path.join(A, "agnt-snbx.conf"), "w") as f:
    f.write(text)

# req: M-6
# Registry: a copy of the directory must not take over the sandbox.
C = os.path.join(T, "copy")
shutil.copytree(A, C)
rc, out = run("fetch", "-C", C)
ok(rc != 0 and f"belongs to {A}" in out and "agnt-snbx rm alpha" in out, "copied directory refused while the old one exists", out)
shutil.rmtree(A)
rc, out = run("fetch", "-C", C, stdin="no\n")
ok(rc != 0 and "cancelled" in out and os.readlink(os.path.join(REG, "alpha")) == A, "re-point without yes cancelled", out)
rc, out = run("fetch", "-C", C, stdin="yes\n")
ok(os.readlink(os.path.join(REG, "alpha")) == C, "re-point after yes", out)

rc, out = run("list")
ok(rc == 0 and "alpha" in out and C in out and "delta" in out and "none" in out, "list shows the sandboxes", out)

# req: M-4 M-6 M-7
# S2/C4 (review 2026-12-06): agnt-snbx.conf is data; walk-up uses only registered directories.
def write_conf(d, text):
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "agnt-snbx.conf"), "w") as f:
        f.write(text)


PWN = os.path.join(T, "pwned")
U = os.path.join(T, "clone", "sbx")
for bad, what in ((f"NAME=evil\nX=$(touch {PWN})\n", "unknown key X"),
                  (f"NAME=evil\nREPO=$(touch {PWN})\n", "bad value of REPO"),
                  (f"NAME=evil\n`touch {PWN}`\n", "not KEY=value"),
                  ("NAME=evil\nNAME=evil\n", "NAME is set twice"),
                  ("NAME=evil\nPIDS_LIMIT=\"6081\"\n", "no quotes"),
                  ("NAME=evil\nPIDS_LIMIT=0\n", "bad value of PIDS_LIMIT")):
    write_conf(U, bad)
    rc, out = run("fetch", "-C", U)
    ok(rc != 0 and what in out and "agnt-snbx.conf:2:" in out and not os.path.exists(PWN),
       f"conf is data: '{what}' refused with the line number, nothing run", out)
write_conf(U, "NAME=uu\n")
os.makedirs(os.path.join(U, "sub"), exist_ok=True)
rc, out = run("fetch", cwd=os.path.join(U, "sub"))
ok(rc != 0 and "not a registered sandbox directory" in out and f"-C {U}" in out
   and not os.path.lexists(os.path.join(REG, "uu")), "walk-up to an unregistered conf refused, says -C DIR", out)
rc, out = run("-C", U, "fetch")
ok(rc != 0 and "REPO (project repo" in out and os.readlink(os.path.join(REG, "uu")) == U,
   "-C DIR before the subcommand (C9) registers explicitly", out)
rc, out = run("fetch", cwd=os.path.join(U, "sub"))
ok(rc != 0 and "REPO (project repo" in out, "walk-up to a registered directory works", out)
rc, out = run("list")
ok("uu " in out, "list shows the new registration", out)
write_conf(U, "NAME=uu\nX=1\n")
rc, out = run("list")
ok(rc == 0 and re.search(r"^uu +\S+ +/", out, re.M), "list survives a broken conf", out)
write_conf(U, "NAME=uu\nVNC_WEB_PORT=6080\n")
rc, out = run("-C", U, "fetch")
ok(rc != 0 and "unknown key VNC_WEB_PORT" in out and "no longer used" not in out,
   "VNC_WEB_PORT is an ordinary unknown key (M-26)", out)
write_conf(U, "NAME=uu\n")

AMP = os.path.join(T, "R&D")
subprocess.run(["git", "init", "-q", AMP], check=True)
rc, out = run("new", os.path.join(T, "amp"), "--name", "amp", "--repo", AMP)
ok(rc != 0 and "--repo:" in out and not os.path.exists(os.path.join(T, "amp")), "new --repo with '&' refused before creating anything", out)
before = conf(C)
rc, out = run("up", f"$(touch {PWN})", "-C", C)
ok(rc != 0 and "unknown profile" in out and conf(C) == before and not os.path.exists(os.path.join(C, "compose.vars"))
   and not os.path.exists(PWN), "up with a bad profile writes nothing (S8/C7)", out)

# req: M-4
# an old key (GATE_UI: the gate is gone, G-0b; N-16: no compatibility hint needed) is refused
with open(os.path.join(C, "agnt-snbx.conf"), "a") as f:
    f.write("GATE_UI=console\n")
rc, out = run("up", "-C", C)
ok(rc != 0 and "GATE_UI" in out and not os.path.exists(os.path.join(C, "compose.vars")),
   "old key GATE_UI refused, nothing written", out)
with open(os.path.join(C, "agnt-snbx.conf")) as f:
    text = f.read().replace("GATE_UI=console\n", "")
with open(os.path.join(C, "agnt-snbx.conf"), "w") as f:
    f.write(text)
ok(conf(C) == before, "conf restored after the GATE_UI case")
rc, out = run("fetch", "-C", "")
ok(rc != 0 and "-C needs a directory" in out, "-C '' refused (no silent walk-up)", out)

C2 = os.path.join(T, "copy2")
shutil.copytree(C, C2)
rc, out = run("rm", "-C", C2, stdin="yes\n")
ok(rc != 0 and "not the registered directory" in out and os.readlink(os.path.join(REG, "alpha")) == C,
   "rm without a name in a copied directory refused (C3)", out)
shutil.rmtree(C2)
rc, out = run("rm", "uu", stdin="yes\n")

# req: M-6
# install.sh --uninstall refuses while sandboxes are registered.
r = subprocess.run([os.path.join(ROOT, "install.sh"), "--uninstall"], env=ENV, capture_output=True, text=True)
ok(r.returncode != 0 and "still registered" in r.stderr and "agnt-snbx rm" in r.stderr,
   "install.sh --uninstall refuses while sandboxes are registered", r.stderr)

# rm: confirmation, dev before netguard, registry entry gone, directory kept.
open(LOG, "w").close()
rc, out = run("rm", "alpha", stdin="no\n")
ok(rc != 0 and os.path.islink(os.path.join(REG, "alpha")), "rm without yes keeps everything", out)
rc, out = run("rm", "-C", C, stdin="yes\n")
with open(LOG) as f:
    calls = f.read()
ok(rc == 0 and not os.path.lexists(os.path.join(REG, "alpha")) and os.path.isdir(C), "rm -C DIR: registry entry gone, directory kept", out)
# req: M-19d
# both calls must be there (find = -1 for a missing one would pass the order check alone)
i_dev, i_ng = calls.find("rm -f -i agnt-snbx-alpha-dev"), calls.find("rm -f -i agnt-snbx-alpha-netguard")
ok(0 <= i_dev < i_ng and
   "volume rm -f agnt-snbx-alpha-work\n" in calls and "volume rm -f agnt-snbx-alpha-home\n" in calls,
   "rm removes dev, then netguard, volumes", calls)
rc, out = run("rm", "task", stdin="yes\n")
ok(rc != 0 and "bad sandbox name" in out, "rm refuses a reserved name", out)

# req: M-12
# Display host units per sandbox (user 2026-12-06): down, up headless and rm stop only this
# sandbox's Weston/pulse; never the units of another sandbox or the old shared names.
OK = os.path.join(T, "okbin")
os.makedirs(OK)
for tool in ("podman", "systemctl"):
    with open(os.path.join(OK, tool), "w") as f:
        f.write('#!/bin/sh\necho "%s $*" >> "%s"\n' % (tool, LOG))
    os.chmod(os.path.join(OK, tool), 0o755)
E = os.path.join(T, "sb", "e")
run("new", E, "--name", "echo")
OWN = "stop agnt-snbx-echo-weston.service agnt-snbx-echo-pulse.service"


def calls_of(*args, path=OK, stdin=""):
    open(LOG, "w").close()
    r = subprocess.run([SH, *args], env=dict(ENV, PATH=path + ":/usr/bin:/bin"), input=stdin, capture_output=True, text=True)
    with open(LOG) as f:
        return r, f.read()


def foreign(calls):
    return [l for l in calls.splitlines() if "weston" in l and l.strip() != "systemctl --user " + OWN]


for prof in ("headless", "display"):
    c = re.sub(r"(?m)^PROFILE=.*$", "PROFILE=" + prof, conf(E))
    with open(os.path.join(E, "agnt-snbx.conf"), "w") as f:
        f.write(c)
    r, calls = calls_of("down", "-C", E)
    ok(r.returncode == 0 and "compose" in calls and OWN in calls and not foreign(calls),
       f"down in {prof}: stops only its own Weston/pulse", r.stderr + calls)
r, calls = calls_of("up", "headless", "-C", E, path=STUB)
ok(OWN in calls and not foreign(calls), "up headless stops its own Weston/pulse (leaving display)", r.stderr + calls)
with open(os.path.join(E, "compose.vars")) as f:
    v = f.read()
ok(f"DISPLAY_DIR={T}/agnt-snbx-echo-display" in v and f"AUDIO_DIR={T}/agnt-snbx-echo-audio" in v,
   "compose.vars: display and audio dirs of this sandbox", v)
# up when netguard must be recreated (its config changed): podman refuses while dev depends on it;
# up removes dev (volumes stay) and retries once (2026-12-06, noVNC removal on running sandboxes)
RETRY = os.path.join(T, "retrybin")
os.makedirs(RETRY)
with open(os.path.join(RETRY, "podman"), "w") as f:
    f.write('#!/bin/sh\necho "podman $*" >> "%s"\n'
            'case "$*" in "ps -a"*) echo 0123abcd_agnt-snbx-echo-netguard; exit 0;; *" up -d --build"*) [ -e "%s/up1" ] && exit 0; touch "%s/up1"; exit 1;; '
            '"compose"*|build*|inspect*|image*) exit 0;; esac\nexit 1\n' % (LOG, T, T))
os.chmod(os.path.join(RETRY, "podman"), 0o755)
shutil.copy(os.path.join(OK, "systemctl"), RETRY)
r, calls = calls_of("up", "headless", "-C", E, path=RETRY)
ups = [l for l in calls.splitlines() if " up -d --build" in l]
ok(len(ups) == 2 and " down --remove-orphans" in calls and calls.index(" down --remove-orphans") < calls.rindex(" up -d --build")
   and "removing them (volumes stay)" in r.stdout + r.stderr and "--volumes" not in calls and " -v" not in calls,
   "up: a failed compose up with dev present removes the containers (not volumes) and retries once", r.stdout + r.stderr + calls)
r, calls = calls_of("stop-host")
ok("'agnt-snbx-*-weston.service'" not in calls and "agnt-snbx-*-weston.service agnt-snbx-*-pulse.service" in calls,
   "stop-host stops the display units of all sandboxes", calls)
r, calls = calls_of("rm", "echo", stdin="yes\n")
ok(r.returncode == 0 and OWN in calls and not foreign(calls), "rm stops its own Weston/pulse only", r.stderr + calls)

# req: M-19d
# write_vars: compose.vars = the set keys of agnt-snbx.conf (quoted, NAME bare, empty ones left
# out) + the generated keys; rewritten on every up, no .tmp left. `ip` is a stub: fixed HOST_IPS.
IPB = os.path.join(T, "ipbin")
os.makedirs(IPB)
with open(os.path.join(IPB, "ip"), "w") as f:
    f.write("#!/bin/sh\necho '1: lo    inet 127.0.0.1/8 scope host lo'\n"
            "echo '2: eth0    inet 192.0.2.7/24 brd 192.0.2.255 scope global eth0'\n")
os.chmod(os.path.join(IPB, "ip"), 0o755)
for tool in ("podman", "systemctl"):
    shutil.copy(os.path.join(STUB, tool), IPB)
W = os.path.join(T, "sb", "w")
rc, out = run("new", W, "--name", "wvars")
ok(rc == 0, "new for the write_vars test", out)
with open(os.path.join(W, "agnt-snbx.conf"), "w") as f:
    f.write("# comment\nNAME=wvars\nREPO=\nPIDS_LIMIT=500\nALLOW_HOST=192.0.2.1:80 192.0.2.2:443\n")
with open(os.path.join(W, "compose.vars"), "w") as f:
    f.write("STALE=1\n")
r, calls = calls_of("up", "headless", "-C", W, path=IPB)
with open(os.path.join(W, "compose.vars")) as f:
    v = f.read()
lines = v.splitlines()
want = ['PROFILE="headless"', 'PIDS_LIMIT="500"', 'ALLOW_HOST="192.0.2.1:80 192.0.2.2:443"',
        "NAME=wvars", 'HOST_IPS="192.0.2.7"',
        f"DISPLAY_DIR={T}/agnt-snbx-wvars-display", f"AUDIO_DIR={T}/agnt-snbx-wvars-audio"]
ok(lines[0].startswith("# GENERATED") and all(w in lines for w in want), "write_vars: conf keys quoted, generated keys", v)
# COMPOSE_FILE: the base first; further overlays (D-13b: the login store, its compose config is
# checked in test-claude-auth.py) are not pinned here; no display overlay in headless (the mode
# overlays are gone: G-0b, tests/test-host-no-gate.py)
cf = [l[len("COMPOSE_FILE="):].split(":") for l in lines if l.startswith("COMPOSE_FILE=")]
ok(len(cf) == 1 and cf[0][0] == f"{ROOT}/compose.yaml"
   and not any(n.endswith("/compose.display.yaml") for n in cf[0]),
   "write_vars: COMPOSE_FILE = the base first, no display overlay", v)
ok(not any(l.startswith(("REPO=", "AGENT=", "DNS_SERVER=", "STALE=", 'NAME="')) for l in lines)
   and sum(l.startswith("NAME=") for l in lines) == 1,
   "write_vars: empty keys left out, NAME once and bare, old file replaced", v)
ok(not os.path.exists(os.path.join(W, "compose.vars.tmp")), "write_vars leaves no compose.vars.tmp")
c = conf(W)
ok("PROFILE=headless\n" in c, "up headless stored PROFILE in agnt-snbx.conf", c)
with open(os.path.join(W, "agnt-snbx.conf"), "w") as f:
    f.write(c.replace("PROFILE=headless\n", "PROFILE=display\n"))
calls_of("up", "-C", W, path=IPB)
with open(os.path.join(W, "compose.vars")) as f:
    v = f.read()
ok('PROFILE="display"' in v and f"{ROOT}/compose.display.yaml" in v and 'PROFILE="headless"' not in v,
   "write_vars rewrites on the next up (profile display adds its compose file)", v)

# req: M-19d
# -C with a directory path containing spaces: lookup, walk-up, compose --env-file as one argument.
SP = os.path.join(T, "with space", "my sbx")
rc, out = run("new", SP, "--name", "spc")
ok(rc == 0 and os.readlink(os.path.join(REG, "spc")) == SP and "NAME=spc\n" in conf(SP), "new DIR with spaces", out)
rc, out = run("fetch", "-C", SP)
ok(rc != 0 and f"not set in {SP}/agnt-snbx.conf" in out, "-C 'DIR with spaces' after the subcommand", out)
rc, out = run("-C", SP, "fetch")
ok(rc != 0 and f"not set in {SP}/agnt-snbx.conf" in out, "-C 'DIR with spaces' before the subcommand", out)
os.makedirs(os.path.join(SP, "a b"))
rc, out = run("fetch", cwd=os.path.join(SP, "a b"))
ok(rc != 0 and f"not set in {SP}/agnt-snbx.conf" in out, "walk-up through a path with spaces", out)
ARGV = os.path.join(T, "argvbin")          # logs every argument in [] to see word splitting
os.makedirs(ARGV)
for tool in ("podman", "systemctl"):
    with open(os.path.join(ARGV, tool), "w") as f:
        f.write('#!/bin/sh\nprintf "%s" >> "%s"\nfor a; do printf "[%%s]" "$a" >> "%s"; done\necho >> "%s"\nexit 0\n'
                % (tool, LOG, LOG, LOG))
    os.chmod(os.path.join(ARGV, tool), 0o755)
r, calls = calls_of("down", "-C", SP, path=ARGV)
ok(r.returncode == 0 and f"[--env-file][{SP}/compose.vars]" in calls, "down -C 'DIR with spaces': --env-file is one argument",
   r.stdout + r.stderr + calls)
r, calls = calls_of("up", "headless", "-C", SP, path=IPB)
ok(os.path.isfile(os.path.join(SP, "compose.vars")) and "NAME=spc\n" in open(os.path.join(SP, "compose.vars")).read(),
   "up -C 'DIR with spaces' writes compose.vars there", r.stderr)
rc, out = run("rm", "-C", SP, stdin="yes\n")
ok(rc == 0 and not os.path.lexists(os.path.join(REG, "spc")) and os.path.isdir(SP), "rm -C 'DIR with spaces'", out)

# req: M-19d
# rm removes the VS Code profile of this sandbox (VSC_DIR) and no other one.
VSC = os.path.join(HOME, ".config", "agnt-snbx-vscode", "sandboxes")
rc, out = run("new", os.path.join(T, "sb", "v"), "--name", "vsc")
ok(rc == 0, "new for the VS Code profile test", out)
for n in ("vsc", "vscother"):
    os.makedirs(os.path.join(VSC, n, "User", "globalStorage"))
    with open(os.path.join(VSC, n, "User", "settings.json"), "w") as f:
        f.write("{}\n")
rc, out = run("rm", "vsc", stdin="no\n")
ok(rc != 0 and os.path.isdir(os.path.join(VSC, "vsc")), "rm without yes keeps the VS Code profile", out)
rc, out = run("rm", "vsc", stdin="yes\n")
ok(rc == 0 and os.path.join(VSC, "vsc") in out and not os.path.exists(os.path.join(VSC, "vsc"))
   and os.path.isfile(os.path.join(VSC, "vscother", "User", "settings.json")),
   "rm removes its own VS Code profile, keeps another sandbox's", out)
rc, out = run("rm", "vsc", stdin="yes\n")
ok(rc == 0, "rm of a sandbox without a VS Code profile works (nothing to remove)", out)

shutil.rmtree(T)
print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
