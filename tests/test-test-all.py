#!/usr/bin/python3 -I
"""Offline test of tools/test-all (N-17), written from the row text (N-15), not from the code.

tools/test-all is copied into a throwaway git repo (the "fake repo") that holds a few fake tests:
tests/test-a.py, tests/test-b.py (container tests), tests/host/test-h.py (a host test),
tests/helper.py, tests/host/helper.py, tests/manual/test-m.py (none of these three is a test that
test-all runs) and tools/check-text.py. Every fake test appends one JSON line to a log in this
test's temp dir (argv, cwd, isolated flag, whether it runs "in the container") and exits with the
code a control file gives it.

`podman` is a stub in PATH: it records its arguments, answers `image exists`/`image inspect` from
a list of images that "exist", and emulates `podman run`: it runs the command after the image name
on this machine, with the mount destinations of -v/--volume/--mount replaced by their sources in
the arguments, the -w dir, the -e values and the stdin of -i, a fresh environment (only the -e
values, PATH without the stub, HOME and TMPDIR in this test's temp dir) and the marker
STUB_IN_CONTAINER=1. It can fail (exit code and message from env) and can be absent from PATH.
Real podman is never run. The emulation cannot enforce :ro; the test checks the argument instead
and that the fake repo is unchanged after the run (the copy inside the container)."""
# req: N-17
import atexit
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.realpath(os.path.join(HERE, ".."))
TOOL = os.path.join(ROOT, "tools", "test-all")
DEFAULT_IMAGE = "agnt-snbx-base:latest"
T = os.path.realpath(tempfile.mkdtemp(prefix="n17-test-"))
atexit.register(shutil.rmtree, T, True)

fails = 0


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + str(extra)[:3000]))
    fails += 0 if cond else 1


ok(os.path.isfile(TOOL), "tools/test-all exists", TOOL)

# ---------------------------------------------------------------- PATH without any real podman
SYSBIN = os.path.join(T, "sysbin")            # every executable of PATH except podman
os.makedirs(SYSBIN)
for d in os.environ.get("PATH", "/usr/bin:/bin").split(os.pathsep):
    if not os.path.isdir(d):
        continue
    for n in os.listdir(d):
        p = os.path.join(d, n)
        if n == "podman" or os.path.lexists(os.path.join(SYSBIN, n)):
            continue
        if os.path.isfile(p) and os.access(p, os.X_OK):
            os.symlink(p, os.path.join(SYSBIN, n))
STUB = os.path.join(T, "stub")
os.makedirs(STUB)
CALLS = os.path.join(T, "podman-calls.jsonl")
TESTLOG = os.path.join(T, "tests.jsonl")
CTRL = os.path.join(T, "ctrl.json")            # {"tests/test-b.py": 1, ...}: exit codes of fake tests
CTR = os.path.join(T, "ctr")                   # HOME and TMPDIR of the emulated container

with open(os.path.join(STUB, "podman"), "w") as f:
    f.write(f'''#!/usr/bin/python3 -I
import json, os, re, subprocess, sys, tempfile
a = sys.argv[1:]
with open({CALLS!r}, "a") as f:
    f.write(json.dumps({{"argv": a}}) + "\\n")
images = [i for i in os.environ.get("STUB_IMAGES", "").split(",") if i]
if a[:2] in (["image", "exists"], ["image", "inspect"]) or a[:1] == ["inspect"]:
    names = [x for x in a[2 if a[0] == "image" else 1:] if not x.startswith("-")]
    if names and all(n in images for n in names):
        if a[1:2] == ["inspect"] or a[:1] == ["inspect"]:
            print(json.dumps([{{"Id": "0" * 64, "RepoTags": names}}]))
        sys.exit(0)
    print("Error: " + (names[0] if names else "") + ": image not known", file=sys.stderr)
    sys.exit(1 if a[1:2] == ["exists"] else 125)
if a[:1] == ["images"]:
    for i in images:
        print(i)
    sys.exit(0)
if a[:1] != ["run"]:
    sys.exit(0)
if os.environ.get("STUB_RUN_FAIL"):
    print("Error: stub podman run failure", file=sys.stderr)
    sys.exit(int(os.environ["STUB_RUN_FAIL"]))
VAL = {{"-v", "--volume", "--mount", "-w", "--workdir", "-e", "--env", "-u", "--user", "--network", "--net",
       "--name", "--userns", "--entrypoint", "--security-opt", "--tmpfs", "--pull", "--cap-drop", "--cap-add",
       "-h", "--hostname", "--label", "-l", "--log-driver", "--env-file", "--timeout", "--stop-timeout",
       "-m", "--memory", "--cpus", "--pids-limit", "--ulimit", "--group-add", "--uidmap", "--gidmap",
       "--annotation", "--device", "--ipc", "--pid", "--uts", "--cgroupns", "--platform", "--arch", "--os",
       "--tz", "--umask", "--shm-size", "--init-path", "--hooks-dir", "--secret", "--mount-opt", "--passwd-entry",
       "--group-entry", "--requires", "--pod", "--cidfile", "--conmon-pidfile", "--log-opt", "--restart",
       "--health-cmd", "--stop-signal", "--subuidname", "--subgidname", "--variant", "--add-host", "--dns"}}
i, opts = 1, []
while i < len(a) and a[i].startswith("-") and a[i] != "--":
    o = a[i]
    if "=" not in o and o in VAL:
        opts.append((o, a[i + 1])); i += 2
    else:
        k, _, v = o.partition("="); opts.append((k, v)); i += 1
if i < len(a) and a[i] == "--":
    i += 1
image, cmd = a[i], a[i + 1:]
if image not in images:
    print("Error: " + image + ": image not known", file=sys.stderr)
    sys.exit(125)
mounts, env, wd, inter = [], {{}}, None, False
for k, v in opts:
    if k in ("-v", "--volume"):
        p = v.split(":")
        if len(p) >= 2:
            mounts.append((p[1], p[0]))
    elif k == "--mount":
        kv = dict((x.split("=", 1) + [""])[:2] for x in v.split(","))
        dst = kv.get("destination") or kv.get("dst") or kv.get("target")
        src = kv.get("source") or kv.get("src")
        if dst and src:
            mounts.append((dst, src))
    elif k in ("-e", "--env"):
        n, eq, val = v.partition("=")
        env[n] = val if eq else os.environ.get(n, "")
    elif k in ("-w", "--workdir"):
        wd = v
    elif k in ("-i", "--interactive"):
        inter = v in ("", "true")
mounts.sort(key=lambda m: -len(m[0]))
def sub(s):
    for dst, src in mounts:
        s = re.sub(re.escape(dst.rstrip("/")) + r"(?=/|$|[^\\w.-])", lambda m: src.rstrip("/"), s)
    return s
os.makedirs({CTR!r} + "/home", exist_ok=True)
os.makedirs({CTR!r} + "/tmp", exist_ok=True)
e = {{"PATH": {SYSBIN!r}, "HOME": {CTR!r} + "/home", "TMPDIR": {CTR!r} + "/tmp", "USER": "dev",
     "LANG": "C.UTF-8"}}
e.update({{k: sub(v) for k, v in env.items()}})
e["STUB_IN_CONTAINER"] = "1"
cwd = sub(wd) if wd else {CTR!r} + "/home"
data = sub(sys.stdin.read()) if inter else ""
r = subprocess.run([sub(x) for x in cmd], cwd=cwd, env=e, input=data, text=True)
sys.exit(r.returncode)
''')
os.chmod(os.path.join(STUB, "podman"), 0o755)

# ---------------------------------------------------------------- the fake repo
REPO = os.path.join(T, "repo")
FAKE = f'''#!/usr/bin/python3 -I
import json, os, sys
NAME = {{name!r}}
with open({TESTLOG!r}, "a") as f:
    f.write(json.dumps({{{{"name": NAME, "argv": sys.argv, "cwd": os.getcwd(), "isolated": sys.flags.isolated,
                        "container": os.environ.get("STUB_IN_CONTAINER") == "1",
                        "has_files": all(os.path.isfile(p) for p in ("tests/test-a.py", "tools/check-text.py"))}}}}) + "\\n")
if os.environ.get("STUB_IN_CONTAINER") == "1":                # the copy, never the checkout
    try:
        with open("scratch-" + os.path.basename(NAME), "w") as f:
            f.write("x")
    except OSError:
        pass
with open({CTRL!r}) as f:
    sys.exit(json.load(f).get(NAME, 0))
'''
FAKES = ["tests/test-a.py", "tests/test-b.py", "tests/host/test-h.py", "tests/helper.py",
         "tests/host/helper.py", "tests/manual/test-m.py", "tools/check-text.py"]
for n in FAKES:
    p = os.path.join(REPO, n)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(FAKE.format(name=n))
    os.chmod(p, 0o755)
os.makedirs(os.path.join(REPO, "tools"), exist_ok=True)
if os.path.isfile(TOOL):
    shutil.copy2(TOOL, os.path.join(REPO, "tools", "test-all"))
else:                                          # not written yet: every check below fails, none crashes
    with open(os.path.join(REPO, "tools", "test-all"), "w") as f:
        f.write("#!/bin/sh\nexit 127\n")
    os.chmod(os.path.join(REPO, "tools", "test-all"), 0o755)
GITENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
              GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "fake"]):
    subprocess.run(["git", "-C", REPO, *args], check=True, capture_output=True, env=GITENV)
REPO_TOOL = os.path.join(REPO, "tools", "test-all")
CONTAINER_TESTS = ["tests/test-a.py", "tests/test-b.py"]
NOT_RUN = ["tests/helper.py", "tests/host/helper.py", "tests/manual/test-m.py"]


def snapshot(d):
    out = {}
    for base, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if not (base == d and x == ".git")]
        for n in files + dirs:
            p = os.path.join(base, n)
            st = os.lstat(p)
            data = b""
            if stat.S_ISREG(st.st_mode):
                with open(p, "rb") as f:
                    data = f.read()
            out[os.path.relpath(p, d)] = (stat.S_IFMT(st.st_mode), stat.S_IMODE(st.st_mode), data)
    return out


SNAP = snapshot(REPO)


def run(ctrl=None, images=(DEFAULT_IMAGE,), podman=True, extra_env=None):
    """Run the fake repo's tools/test-all; return (rc, stdout, stderr, podman calls, test log)."""
    for p in (CALLS, TESTLOG):
        if os.path.exists(p):
            os.remove(p)
    shutil.rmtree(CTR, ignore_errors=True)
    with open(CTRL, "w") as f:
        json.dump(ctrl or {}, f)
    host_tmp = os.path.join(T, "hosttmp")
    shutil.rmtree(host_tmp, ignore_errors=True)
    os.makedirs(host_tmp)
    env = {"PATH": (STUB + os.pathsep if podman else "") + SYSBIN, "HOME": os.path.join(T, "hosthome"),
           "TMPDIR": host_tmp, "LANG": "C.UTF-8", "STUB_IMAGES": ",".join(images)}
    env.update(extra_env or {})
    os.makedirs(env["HOME"], exist_ok=True)
    try:
        r = subprocess.run([REPO_TOOL], cwd=REPO, env=env, capture_output=True, text=True, timeout=120,
                           stdin=subprocess.DEVNULL)
        rc, so, se = r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired as e:
        rc, so, se = "timeout", str(e.stdout), str(e.stderr)
    calls, log = [], []
    if os.path.exists(CALLS):
        with open(CALLS) as f:
            calls = [json.loads(l)["argv"] for l in f if l.strip()]
    if os.path.exists(TESTLOG):
        with open(TESTLOG) as f:
            log = [json.loads(l) for l in f if l.strip()]
    return rc, so, se, calls, log


def runs_of(calls):
    return [c for c in calls if c[:1] == ["run"]]


def opt_values(argv, *names):
    """Values of the given options in a podman argv (both `--opt val` and `--opt=val`)."""
    out = []
    for i, x in enumerate(argv):
        for n in names:
            if x == n and i + 1 < len(argv):
                out.append(argv[i + 1])
            elif x.startswith(n + "="):
                out.append(x[len(n) + 1:])
    return out


def ran(log, name):
    return [e for e in log if e["name"] == name]


def lines(s):
    return [l.rstrip() for l in s.splitlines()]


def last_line(s):
    ls = [l for l in lines(s) if l.strip()]
    return ls[-1] if ls else ""


def check_text_line(out, word):
    """The line of tools/check-text.py --all: NAME is `tools/check-text.py --all` (or the bare path)."""
    return any(l in (f"{word} tools/check-text.py --all", f"{word} tools/check-text.py") for l in lines(out))


# ---------------------------------------------------------------- the script itself
ok(os.access(TOOL, os.X_OK), "tools/test-all is executable")
first = b""
if os.path.isfile(TOOL):
    with open(TOOL, "rb") as f:
        first = f.readline()
ok(first.startswith(b"#!") and b"bash" in first, "tools/test-all is a bash script", first)

# ---------------------------------------------------------------- all pass
rc, so, se, calls, log = run()
ALL = so + se
ok(rc == 0, "all tests pass: exit 0", f"rc={rc}\n{ALL}")
rs = runs_of(calls)
ok(len(rs) == 1, "one container: exactly one `podman run`", calls)
r = rs[0] if rs else []
ok("--rm" in r or "--rm=true" in r, "podman run --rm", r)
ok("none" in opt_values(r, "--network", "--net"), "podman run --network=none", r)
ok("--network=host" not in r and "host" not in opt_values(r, "--network", "--net"), "no host network", r)
# the image: fixed
ok(DEFAULT_IMAGE in r, f"image {DEFAULT_IMAGE}", r)
# the repo root mounted read-only
vols = [v for v in opt_values(r, "-v", "--volume")]
mnts = [v for v in opt_values(r, "--mount")]
repo_ro, repo_rw = False, []
for v in vols:
    p = v.split(":")
    if len(p) >= 2 and os.path.realpath(p[0]) == REPO:
        if len(p) >= 3 and "ro" in p[2].split(","):
            repo_ro = True
        else:
            repo_rw.append(v)
    elif len(p) >= 2 and os.path.realpath(p[0]).startswith(REPO + os.sep):
        if not (len(p) >= 3 and "ro" in p[2].split(",")):
            repo_rw.append(v)
for v in mnts:
    kv = dict((x.split("=", 1) + [""])[:2] for x in v.split(","))
    src = kv.get("source") or kv.get("src") or ""
    if src and (os.path.realpath(src) == REPO or os.path.realpath(src).startswith(REPO + os.sep)):
        ro = "ro" in kv or "readonly" in kv or kv.get("ro") == "true" or kv.get("readonly") == "true"
        if ro and os.path.realpath(src) == REPO:
            repo_ro = True
        elif not ro:
            repo_rw.append(v)
ok(repo_ro, "the repo root is mounted read-only (:ro)", r)
ok(not repo_rw, "no writable mount of the repo or a part of it", repo_rw)
# not root
users = opt_values(r, "-u", "--user")
ok(not any(u.split(":")[0] in ("root", "0") for u in users), "the container does not run as root", users)
ok("--privileged" not in r and "--privileged=true" not in r, "no --privileged", r)
# container tests: once each, in the container, from the copy's root, as python3 -I tests/test-NAME.py
for n in CONTAINER_TESTS:
    e = ran(log, n)
    ok(len(e) == 1, f"{n} runs once", log)
    if e:
        e = e[0]
        ok(e["container"], f"{n} runs in the container (podman run), not on the host", e)
        ok(e["isolated"] == 1, f"{n} runs as python3 -I", e)
        ok(e["argv"][0] == n, f"{n} is started by its path from the root (tests/test-NAME.py)", e["argv"])
        ok(os.path.realpath(e["cwd"]) != REPO and not os.path.realpath(e["cwd"]).startswith(REPO + os.sep)
           and e["has_files"], f"{n} runs from the root of a copy of the repo, not of the checkout", e)
ct = ran(log, "tools/check-text.py")
ok(len(ct) == 1 and ct[0]["container"] and "--all" in ct[0]["argv"][1:],
   "tools/check-text.py --all runs once, in the container", ct)
# host tests: once, on the host, as python3 -I
h = ran(log, "tests/host/test-h.py")
ok(len(h) == 1, "tests/host/test-h.py runs once", log)
ok(h and not h[0]["container"], "tests/host/test-*.py run on the host, not in the container", h)
ok(h and h[0]["isolated"] == 1, "tests/host/test-*.py run as python3 -I", h)
for n in NOT_RUN:
    ok(not ran(log, n), f"not a test that test-all runs: {n}", ran(log, n))
# nothing written to the checkout
ok(snapshot(REPO) == SNAP, "nothing is written to the host checkout (the copy is in the container)",
   sorted(set(snapshot(REPO)) ^ set(SNAP)))
# output
for n in CONTAINER_TESTS + ["tests/host/test-h.py"]:
    ok(f"PASS {n}" in lines(so), f"line `PASS {n}`", so)
ok(check_text_line(so, "PASS"), "line `PASS tools/check-text.py --all`", so)
ok(not any(l.startswith("FAIL ") for l in lines(so)), "no FAIL line when all pass", so)
ok(last_line(so) == "tests: 4 passed, 0 failed", "last line `tests: 4 passed, 0 failed`", so)

# ---------------------------------------------------------------- hardening (host 2026-12-09)
# req: N-17
caps = opt_values(r, "--cap-drop")
ok("all" in caps, "podman run --cap-drop=all", r)
ok("--cap-add" not in r and not opt_values(r, "--cap-add"), "no --cap-add", r)
sec = opt_values(r, "--security-opt")
ok("no-new-privileges" in sec or "no-new-privileges:true" in sec, "podman run --security-opt=no-new-privileges", r)
# no TEST_IMAGE override: the image is fixed, the variable is ignored
rc, so, se, calls, log = run(images=(DEFAULT_IMAGE, "my-test-img:7"), extra_env={"TEST_IMAGE": "my-test-img:7"})
r2 = (runs_of(calls) or [[]])[0]
ok(rc == 0 and DEFAULT_IMAGE in r2 and "my-test-img:7" not in r2,
   "TEST_IMAGE is ignored: the fixed image is used", f"rc={rc} {r2}\n{se}")
ok(not any("my-test-img" in " ".join(c) for c in calls), "TEST_IMAGE is not passed to podman at all", calls)
rc, so, se, calls, log = run(images=(DEFAULT_IMAGE,), extra_env={"TEST_IMAGE": "--privileged"})
r2 = (runs_of(calls) or [[]])[0]
ok(rc == 0 and "--privileged" not in r2, "TEST_IMAGE=--privileged does not become a podman option", f"rc={rc} {r2}\n{se}")
rc, so, se, calls, log = run(images=("my-test-img:7",), extra_env={"TEST_IMAGE": "my-test-img:7"})
ok(rc == 2 and DEFAULT_IMAGE in se, "only a TEST_IMAGE exists: the fixed image is missing, exit 2, named",
   f"rc={rc}\n{so}{se}")
ok(not any(e["name"] in CONTAINER_TESTS + ["tools/check-text.py"] for e in log),
   "fixed image missing: no fallback to the host", log)

# ---------------------------------------------------------------- failures: exit 1, FAIL lines, the summary
rc, so, se, calls, log = run(ctrl={"tests/test-b.py": 1})
ok(rc == 1, "a failing container test: exit 1", f"rc={rc}\n{so}{se}")
ok("FAIL tests/test-b.py" in lines(so) and "PASS tests/test-a.py" in lines(so), "lines FAIL/PASS per test", so)
ok(last_line(so) == "tests: 3 passed, 1 failed", "summary `tests: 3 passed, 1 failed`", so)
ok(len(ran(log, "tests/host/test-h.py")) == 1, "the host tests still run after a container test failed", log)

rc, so, se, calls, log = run(ctrl={"tests/host/test-h.py": 3})
ok(rc == 1, "a failing host test: exit 1", f"rc={rc}\n{so}{se}")
ok("FAIL tests/host/test-h.py" in lines(so) and last_line(so) == "tests: 3 passed, 1 failed",
   "host test: FAIL line, counted in the summary", so)

rc, so, se, calls, log = run(ctrl={"tools/check-text.py": 1})
ok(rc == 1 and check_text_line(so, "FAIL") and last_line(so) == "tests: 3 passed, 1 failed",
   "tools/check-text.py --all failing: FAIL line, exit 1", f"rc={rc}\n{so}{se}")

rc, so, se, calls, log = run(ctrl={"tests/test-a.py": 1, "tests/test-b.py": 2, "tests/host/test-h.py": 1})
ok(rc == 1 and last_line(so) == "tests: 1 passed, 3 failed", "several failures: exit 1 (not the count)",
   f"rc={rc}\n{so}{se}")

# ---------------------------------------------------------------- no podman, no image, podman failing
rc, so, se, calls, log = run(podman=False)
ok(rc == 2, "no podman in PATH: exit 2", f"rc={rc}\n{so}{se}")
ok("podman" in se, "no podman: stderr names podman", se)
ok(not any(e["name"] in CONTAINER_TESTS + ["tools/check-text.py"] for e in log),
   "no podman: no fallback, the container tests are not run on the host", log)

rc, so, se, calls, log = run(images=())
ok(rc == 2, "image missing: exit 2", f"rc={rc}\n{so}{se}")
ok(DEFAULT_IMAGE in se, "image missing: stderr names the image", se)
ok(not any(e["name"] in CONTAINER_TESTS + ["tools/check-text.py"] for e in log),
   "image missing: no fallback, the container tests are not run on the host", log)

rc, so, se, calls, log = run(extra_env={"STUB_RUN_FAIL": "125"})
ok(rc not in (0, "timeout"), "podman run failing: not exit 0", f"rc={rc}\n{so}{se}")
ok(not any(e["name"] in CONTAINER_TESTS + ["tools/check-text.py"] for e in log),
   "podman run failing: no fallback to the host", log)
ok(last_line(so) != "tests: 4 passed, 0 failed" and not any(l.startswith("PASS tests/test-") for l in lines(so)),
   "podman run failing: no container test is reported PASS", so)

ok(snapshot(REPO) == SNAP, "the checkout is unchanged after all runs", sorted(set(snapshot(REPO)) ^ set(SNAP)))

# ---------------------------------------------------------------- the real tests/host/
ok(os.path.isfile(os.path.join(ROOT, "tests", "host", "test-claude-auth.py"))
   and not os.path.exists(os.path.join(ROOT, "tests", "test-claude-auth.py")),
   "test-claude-auth.py moved whole to tests/host/")

print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
