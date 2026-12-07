#!/usr/bin/python3 -I
"""Offline test of the shared Claude login store (D-13b), written from the row text (N-15):
(1) `up` and `task up` create ~/.local/share/agnt-snbx/claude-auth/ and store/ (mode 700, owned
by the user) and refuse a symlink, a non-directory or a foreign-owned path without following,
changing or removing it; (2) the compose config of each container: the dev container (CLAUDE_AUTH
shared, the default, and none) and the task container get claude-auth/ read-write at
/var/lib/agnt-snbx/claude-auth and CLAUDE_SECURESTORAGE_CONFIG_DIR=.../store, netguard never;
(3) `check` (dev and task) fails when the env differs or the mount is missing, read-only or from
another host directory, and passes otherwise; with CLAUDE_AUTH=none it requires both absent.
(4) the install.sh deny entry is in test-install.py.
Added for the rewritten row (F6, F8, F11): (2) only a sandbox with AGENT=claude gets the store in its
dev container; AGENT=opencode gets neither mount nor env (any CLAUDE_AUTH) and its check requires
both absent; the task container keeps it next to such a sandbox. (1) F8: store/ is swapped for a
symlink to another directory of the user between the code's steps (hook: wrappers of the external
commands that name claude-auth); that directory keeps its mode, owner and contents. (3) F11: the
mount is the host claude-auth/ by device and inode: the host dir being a file system root (path "/"
in the mount table) passes, the root of another file system fails.

HOME is a temporary directory (never the real ~/.local/share/agnt-snbx); podman, systemctl,
systemd-run and ip are stubs. The compose files named by the stubbed `podman compose` call are
read with a small YAML subset reader (no compose binary offline). The container side of `check`
runs the script sandbox.sh sends to `podman exec`, in a user+mount namespace (unshare -rm) where
/var/lib is a private tmpfs and the store is bind-mounted as each case needs; the commands of the
other check sections that probe the network, sudo or the GPU are stubs. A foreign-owned path is a
root-owned system directory bind-mounted in such a namespace (it shows as nobody there)."""
# req: D-13b
import atexit
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SH = os.path.join(ROOT, "sandbox.sh")
T = os.path.realpath(tempfile.mkdtemp(prefix="d13b-test-"))
atexit.register(shutil.rmtree, T, True)
HOME = os.path.join(T, "home")
RUN = os.path.join(T, "run")                 # XDG_RUNTIME_DIR
STUB = os.path.join(T, "bin")
CSTUB = os.path.join(T, "cbin")              # stubs for the container-side check script
LOG = os.path.join(T, "calls.jsonl")
EXECS = os.path.join(T, "execs")
TMP = os.path.join(T, "tmp")
for d in (HOME, RUN, STUB, CSTUB, EXECS, TMP):
    os.makedirs(d)
SHARE = os.path.join(HOME, ".local", "share", "agnt-snbx")
AUTH = os.path.join(SHARE, "claude-auth")    # the row's ~/.local/share/agnt-snbx/claude-auth/
STORE = os.path.join(AUTH, "store")
AT = "/var/lib/agnt-snbx/claude-auth"
ENVVAR = "CLAUDE_SECURESTORAGE_CONFIG_DIR"
WANT_ENV = AT + "/store"

with open(os.path.join(STUB, "podman"), "w") as f:
    f.write(f'''#!/usr/bin/python3 -I
import json, os, sys
a = sys.argv[1:]
rec = {{"argv": a}}
if a[:1] == ["exec"] and a[-2:] == ["bash", "-s"]:
    p = os.path.join({EXECS!r}, "%d.sh" % len(os.listdir({EXECS!r})))
    with open(p, "w") as f:
        f.write(sys.stdin.read())
    rec["stdin"] = p
with open({LOG!r}, "a") as f:
    f.write(json.dumps(rec) + "\\n")
sys.exit(1 if a[:2] in (["container", "exists"], ["volume", "exists"]) else 0)
''')
with open(os.path.join(STUB, "systemctl"), "w") as f:
    f.write('#!/bin/sh\ncase "$*" in *is-active*) exit 1;; esac\nexit 0\n')
with open(os.path.join(STUB, "systemd-run"), "w") as f:
    f.write("#!/bin/sh\nexit 0\n")
with open(os.path.join(STUB, "ip"), "w") as f:
    f.write("#!/bin/sh\necho '2: eth0    inet 192.0.2.7/24 brd 192.0.2.255 scope global eth0'\n")
for n in os.listdir(STUB):
    os.chmod(os.path.join(STUB, n), 0o755)
# container side: everything that would probe the network, sudo, the GPU or the agent tools fails at once
for n in ("timeout", "curl", "sudo", "perf", "vulkaninfo", "getent", "gpg-connect-agent", "agnt-snbx-capture",
          "pactl", "pacat", "opencode", "rpm", "capsh", "git", "python3", "weston", "Xvfb"):
    with open(os.path.join(CSTUB, n), "w") as f:
        f.write("#!/bin/sh\nexit 1\n")
    os.chmod(os.path.join(CSTUB, n), 0o755)

ENV = {"PATH": STUB + ":/usr/bin:/bin", "HOME": HOME, "XDG_RUNTIME_DIR": RUN, "LANG": "C", "TMPDIR": TMP,
       "GIT_CONFIG_GLOBAL": "/dev/null"}
fails = 0


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + str(extra)[-3000:]))
    fails += 0 if cond else 1


def calls():
    if not os.path.exists(LOG):
        return []
    with open(LOG) as f:
        return [json.loads(l) for l in f if l.strip()]


def sh(*args, umask=None, wrap=()):
    """Run sandbox.sh with the stubs; returns (rc, output, podman calls of this run)."""
    open(LOG, "w").close()
    pre = (lambda: os.umask(umask)) if umask is not None else None
    r = subprocess.run([*wrap, SH, *args], env=ENV, capture_output=True, text=True, preexec_fn=pre, timeout=120)
    return r.returncode, r.stdout + r.stderr, calls()


def compose_up_calls(cs):
    return [c["argv"] for c in cs if c["argv"][:1] == ["compose"] and "up" in c["argv"]]


def reset_store():
    if os.path.lexists(SHARE):
        if os.path.islink(SHARE) or not os.path.isdir(SHARE):
            os.remove(SHARE)
        else:
            for dp, dns, fns in os.walk(SHARE):
                for n in dns:
                    p = os.path.join(dp, n)
                    if not os.path.islink(p):
                        os.chmod(p, 0o700)
            shutil.rmtree(SHARE)
    if os.path.isdir(os.path.join(HOME, ".local", "share")):
        shutil.rmtree(os.path.join(HOME, ".local", "share"))


def set_conf(sbx, key, value):
    """value None: remove the line."""
    p = os.path.join(sbx, "agnt-snbx.conf")
    with open(p) as f:
        lines = [l for l in f.read().splitlines() if not l.startswith(key + "=")]
    if value is not None:
        lines.append(f"{key}={value}")
    with open(p, "w") as f:
        f.write("\n".join(lines) + "\n")


# --- a small YAML subset reader (block maps/sequences, flow [..]/{..}, quoted scalars) -------------
def strip_comment(line):
    q = None
    for i, ch in enumerate(line):
        if q:
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


KEY = re.compile(r'^("[^"]*"|\'[^\']*\'|[^\s"\'\[{][^:]*?):(?:\s+(.*))?$')


def scalar(s):
    s = s.strip()
    if s[:1] in "[{":
        v, rest = flow(s, 0)
        return v
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    return {"true": True, "false": False}.get(s, s)


def flow(s, i):
    """Parse a flow collection or scalar at s[i]; returns (value, next index)."""
    while s[i] == " ":
        i += 1
    if s[i] in "[{":
        close = "]" if s[i] == "[" else "}"
        out = [] if s[i] == "[" else {}
        i += 1
        while True:
            while s[i] in " ,":
                i += 1
            if s[i] == close:
                return out, i + 1
            if isinstance(out, list):
                v, i = flow(s, i)
                out.append(v)
            else:
                k, i = flow_scalar(s, i, ":")
                i += 1
                v, i = flow(s, i)
                out[k] = v
    return flow_scalar(s, i, ",]}")


def flow_scalar(s, i, stops):
    while s[i] == " ":
        i += 1
    if s[i] in "\"'":
        j = s.index(s[i], i + 1)
        return s[i + 1:j], j + 1
    j = i
    while j < len(s) and s[j] not in stops:
        j += 1
    return scalar(s[i:j]), j


def load_yaml(path):
    items = []
    with open(path) as f:
        for raw in f:
            line = strip_comment(raw.rstrip("\n")).rstrip()
            if line.strip():
                items.append([len(line) - len(line.lstrip(" ")), line.strip()])

    def block(i, ind):
        if items[i][1].startswith("- ") or items[i][1] == "-":
            out = []
            while i < len(items) and items[i][0] == ind and (items[i][1].startswith("- ") or items[i][1] == "-"):
                rest = items[i][1][1:].strip()
                if not rest:
                    v, i = block(i + 1, items[i + 1][0])
                elif KEY.match(rest):
                    items[i] = [ind + 2, rest]          # "- key: v" starts a map at ind + 2
                    v, i = block(i, ind + 2)
                else:
                    v, i = scalar(rest), i + 1
                out.append(v)
            return out, i
        out = {}
        while i < len(items) and items[i][0] == ind:
            m = KEY.match(items[i][1])
            assert m, f"{path}: cannot read {items[i][1]!r}"
            k, v = scalar(m.group(1)), m.group(2)
            i += 1
            if v:
                out[k] = scalar(v)
            elif i < len(items) and (items[i][0] > ind or (items[i][0] == ind and items[i][1].startswith("-"))):
                out[k], i = block(i, items[i][0])
            else:
                out[k] = None
        return out, i
    return block(0, items[0][0])[0] if items else {}


def read_vars(path):
    out = {}
    with open(path) as f:
        for l in f:
            l = l.strip()
            if l and not l.startswith("#") and "=" in l:
                k, v = l.split("=", 1)
                out[k] = v[1:-1] if len(v) >= 2 and v[0] == v[-1] == '"' else v
    return out


def interp(s, env):
    if not isinstance(s, str):
        return s

    def one(m):
        name, op, arg = m.group(1), m.group(2) or "", m.group(3) or ""
        v = env.get(name)
        if op == ":?" and not v:
            raise ValueError(f"${{{name}}} required: {arg}")
        if op == ":-" and not v:
            return arg
        return v or ""
    return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(:[?-])?([^}]*)\}", one, s)


def effective(files, env):
    """{service: {"environment": {k: v}, "volumes": [dict]}} after the compose overlay merge
    (environment by key, volumes by target; later files win)."""
    svcs = {}
    for p in files:
        doc = load_yaml(p) or {}
        for name, s in (doc.get("services") or {}).items():
            e = svcs.setdefault(name, {"environment": {}, "volumes": {}})
            envs = (s or {}).get("environment") or {}
            if isinstance(envs, list):
                envs = dict((x.split("=", 1) + [None])[:2] for x in envs)
            for k, v in envs.items():
                e["environment"][k] = interp(v, env)
            for v in (s or {}).get("volumes") or []:
                if isinstance(v, str):                 # short syntax SRC:TARGET[:MODE]
                    parts = interp(v, env).split(":")
                    vol = {"type": "bind" if parts[0].startswith(("/", ".", "~")) else "volume",
                           "source": parts[0], "target": parts[1] if len(parts) > 1 else parts[0],
                           "read_only": len(parts) > 2 and "ro" in parts[2].split(",")}
                else:
                    vol = {k: interp(x, env) for k, x in v.items()}
                e["volumes"][vol["target"]] = vol
    return {n: {"environment": s["environment"], "volumes": list(s["volumes"].values())} for n, s in svcs.items()}


def compose_of(argv):
    """The -f files and --env-file of a logged `podman compose` call."""
    files, envf = [], None
    for i, a in enumerate(argv):
        if a == "-f":
            files.append(argv[i + 1])
        elif a == "--env-file":
            envf = argv[i + 1]
    return files, envf


def from_auth(v):
    """The volume's source is the host claude-auth/ or below it."""
    src = str(v.get("source", ""))
    return src.startswith("/") and (os.path.realpath(src) + "/").startswith(os.path.realpath(AUTH) + "/")


def store_mounts(svc):
    return [v for v in svc["volumes"] if v.get("target") == AT]


def touches_store(svc):
    """Any trace of the store in a service: a mount at/under the target, a source in claude-auth, the env."""
    vols = [v for v in svc["volumes"] if str(v.get("target", "")).startswith("/var/lib/agnt-snbx")
            or from_auth(v)]
    return vols, ENVVAR in svc["environment"]


def check_shared(svc, what):
    m = store_mounts(svc)
    ok(len(m) == 1, f"{what}: one mount at {AT}", svc["volumes"])
    if m:
        v = m[0]
        src = str(v.get("source", ""))
        ok(v.get("type") == "bind" and os.path.realpath(src) == os.path.realpath(AUTH) and src.rstrip("/").endswith("/claude-auth"),
           f"{what}: the mount is a bind of the host claude-auth/ (the parent, not store/)", v)
        ok(v.get("read_only") in (None, False, "false") and "ro" not in str(v.get("mode", "")).split(","),
           f"{what}: the mount is read-write", v)
    others = [v for v in svc["volumes"] if v not in m and from_auth(v)]
    ok(not others, f"{what}: no other mount from claude-auth/ (store/ is not mounted on its own)", others)
    ok(svc["environment"].get(ENVVAR) == WANT_ENV, f"{what}: {ENVVAR}={WANT_ENV}", svc["environment"])
    cc = svc["environment"].get("CLAUDE_CONFIG_DIR")
    ok(cc is None or not str(cc).startswith("/var/lib/agnt-snbx"),
       f"{what}: CLAUDE_CONFIG_DIR stays private (not in the shared mount)", cc)


def check_none(svc, what):
    vols, env = touches_store(svc)
    ok(not vols and not env, f"{what}: no store mount and no {ENVVAR}", (vols, svc["environment"]))


# ====================================================================================================
# req: D-13b
# (1) creation: up creates claude-auth/ and store/ (mode 700, owned by the user), umask 000 too
A = os.path.join(T, "sb", "alpha")
rc, out, _ = sh("new", A, "--name", "alpha")
ok(rc == 0, "new alpha", out)


def mode(p):
    return stat.S_IMODE(os.lstat(p).st_mode)


def created_ok(what):
    ok(all(os.path.isdir(p) and not os.path.islink(p) and mode(p) == 0o700 and os.lstat(p).st_uid == os.getuid()
           for p in (AUTH, STORE)),
       f"{what}: claude-auth/ and store/ exist, real directories, mode 700, owned by the user",
       [(p, os.path.lexists(p) and oct(mode(p))) for p in (AUTH, STORE)])


for cmd, args in (("up", ("up", "-C", A)), ("task up", ("task", "up"))):
    reset_store()
    rc, out, cs = sh(*args, umask=0)
    created_ok(f"{cmd} on a fresh home (umask 000)")
    ok(compose_up_calls(cs), f"{cmd}: goes on to compose up after creating the store", out)

    reset_store()
    os.makedirs(AUTH, mode=0o755)
    os.chmod(AUTH, 0o755)
    rc, out, cs = sh(*args)
    created_ok(f"{cmd}: claude-auth/ exists (mode 755), store/ missing")

    reset_store()
    os.makedirs(STORE)
    os.chmod(STORE, 0o777)
    os.chmod(AUTH, 0o777)
    cred = os.path.join(STORE, ".credentials.json")
    with open(cred, "w") as f:
        f.write('{"x": 1}\n')
    os.chmod(cred, 0o600)
    os.mkdir(os.path.join(AUTH, "store.lock"))
    rc, out, cs = sh(*args)
    created_ok(f"{cmd}: both exist (mode 777)")
    ok(open(cred).read() == '{"x": 1}\n' and mode(cred) == 0o600 and os.path.isdir(os.path.join(AUTH, "store.lock")),
       f"{cmd}: an existing login and lock are kept as they are", out)

# one store for all sandboxes: a second sandbox's up uses the same directory (checked in (2) too)
B = os.path.join(T, "sb", "beta")
rc, out, _ = sh("new", B, "--name", "beta")
ok(rc == 0, "new beta", out)


# (1) refusals: symlink (to a dir, dangling), not a directory, foreign owner; for claude-auth/ and
# store/; up and task up refuse to start and leave the path as it was
def snapshot(p):
    """What must not change: the path itself and, for a symlink, its target."""
    st = os.lstat(p)
    s = {"mode": st.st_mode, "uid": st.st_uid, "ino": st.st_ino}
    if stat.S_ISLNK(st.st_mode):
        s["link"] = os.readlink(p)
        t = os.path.join(os.path.dirname(p), s["link"])
        if os.path.lexists(t):
            s["target"] = snapshot(t)
        else:
            s["target"] = None
    elif stat.S_ISDIR(st.st_mode):
        s["list"] = sorted(os.listdir(p))
    else:
        with open(p, "rb") as f:
            s["data"] = f.read()
    return s


def make_bad(kind, path):
    """Create the bad path; returns paths whose snapshot must stay the same."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.dirname(path) == AUTH:
        os.chmod(AUTH, 0o700)
    if kind == "symlink-dir":
        tgt = os.path.join(T, "elsewhere")
        if os.path.exists(tgt):
            shutil.rmtree(tgt)
        os.makedirs(tgt)
        os.chmod(tgt, 0o755)
        with open(os.path.join(tgt, "keep"), "w") as f:
            f.write("k\n")
        os.symlink(tgt, path)
        return [path, tgt]
    if kind == "symlink-dangling":
        os.symlink(os.path.join(T, "nowhere"), path)
        return [path]
    if kind == "file":
        with open(path, "w") as f:
            f.write("not a dir\n")
        os.chmod(path, 0o644)
        return [path]
    raise ValueError(kind)


for which, path in (("claude-auth/", AUTH), ("store/", STORE)):
    for kind in ("symlink-dir", "symlink-dangling", "file"):
        for cmd, args in (("up", ("up", "-C", A)), ("task up", ("task", "up"))):
            reset_store()
            keep = make_bad(kind, path)
            before = [snapshot(p) for p in keep]
            rc, out, cs = sh(*args)
            after = [snapshot(p) if os.path.lexists(p) else None for p in keep]
            ok(rc != 0 and not compose_up_calls(cs), f"{cmd}: {which} is a {kind}: refuses to start", out)
            ok(before == after and not os.path.lexists(os.path.join(T, "nowhere")),
               f"{cmd}: {which} {kind} is not followed, changed or removed", (before, after))

# foreign owner: a root-owned system directory bind-mounted in a user+mount namespace (shows as nobody)
FOREIGN = next((d for d in ("/usr/share", "/usr/lib", "/etc") if os.path.isdir(d) and os.stat(d).st_uid != os.getuid()), None)
probe = subprocess.run(["unshare", "-rm", "true"], capture_output=True) if shutil.which("unshare") else None
if FOREIGN is None or probe is None or probe.returncode != 0:
    ok(False, "foreign-owner cases need unshare -rm and a root-owned directory (not available here)",
       probe.stderr if probe else "no unshare")
else:
    BIND = os.path.join(T, "bind-run.sh")
    with open(BIND, "w") as f:
        f.write('set -e\nmount --bind "$1" "$2"\nshift 2\nexec "$@"\n')
    for which, path in (("claude-auth/", AUTH), ("store/", STORE)):
        for cmd, args in (("up", ("up", "-C", A)), ("task up", ("task", "up"))):
            reset_store()
            os.makedirs(path)
            os.chmod(AUTH, 0o700)
            fst = os.stat(FOREIGN)
            rc, out, cs = sh(*args, wrap=("unshare", "-rm", "--", "bash", BIND, FOREIGN, path))
            fst2 = os.stat(FOREIGN)
            ok(rc != 0 and not compose_up_calls(cs), f"{cmd}: {which} owned by another user: refuses to start", out)
            ok((fst.st_mode, fst.st_uid, fst.st_mtime_ns) == (fst2.st_mode, fst2.st_uid, fst2.st_mtime_ns),
               f"{cmd}: the foreign {which} is not changed", (fst, fst2))

# req: D-13b
# (1) F8: the type, owner and mode checks and the mode change act on the opened directory, not on
# the path a second time. A container can swap store/ for a symlink to another directory of the
# user between the check and the chmod. Hook point: wrappers in PATH for the external commands the
# code may run on these paths; the K-th call whose arguments name claude-auth swaps store/ for a
# symlink to VICTIM (mode 755, one file) right before the real command runs. K runs from 1 until a
# run makes fewer than K such calls, so every window between two of these calls is tried. Whatever
# up then does (refuse or go on), VICTIM keeps its mode, owner and contents.
HOOK = os.path.join(T, "hook")
os.makedirs(HOOK)
HOOK_K = os.path.join(T, "hook-k")
HOOK_N = os.path.join(T, "hook-n")
VICTIM = os.path.join(T, "victim")
HOOKED = ("chmod", "stat", "mkdir", "python3", "perl", "readlink", "realpath", "find", "ls", "install", "chown",
          "test", "touch", "mv", "cp", "id")
for n in HOOKED:
    real = shutil.which(n, path="/usr/bin:/bin")
    if not real:
        continue
    with open(os.path.join(HOOK, n), "w") as f:
        f.write(f'''#!/bin/sh
case "$*" in
*claude-auth*)
    n=$(/bin/cat {HOOK_N!r} 2>/dev/null || echo 0); n=$((n + 1)); echo $n > {HOOK_N!r}
    if [ "$n" = "$(/bin/cat {HOOK_K!r})" ]; then
        /bin/rm -rf {STORE!r} && /bin/ln -s {VICTIM!r} {STORE!r}
    fi ;;
esac
exec {real!r} "$@"
''')
    os.chmod(os.path.join(HOOK, n), 0o755)


def victim_state():
    st = os.lstat(VICTIM)
    return (stat.S_IFMT(st.st_mode), stat.S_IMODE(st.st_mode), st.st_uid, sorted(os.listdir(VICTIM)))


for start in ("store/ exists with mode 777", "store/ missing"):
    for cmd, args in (("up", ("up", "-C", A)), ("task up", ("task", "up"))):
        tried = 0
        for k in range(1, 30):
            reset_store()
            if os.path.lexists(VICTIM):
                os.chmod(VICTIM, 0o700)
                shutil.rmtree(VICTIM)
            os.makedirs(VICTIM)
            with open(os.path.join(VICTIM, "keep"), "w") as f:
                f.write("k\n")
            os.chmod(VICTIM, 0o755)
            os.makedirs(AUTH)
            os.chmod(AUTH, 0o700)
            if start.startswith("store/ exists"):
                os.mkdir(STORE)
                os.chmod(STORE, 0o777)
            with open(HOOK_K, "w") as f:
                f.write(str(k))
            open(HOOK_N, "w").close()
            before = victim_state()
            saved = ENV["PATH"]
            ENV["PATH"] = HOOK + ":" + saved
            try:
                rc, out, cs = sh(*args)
            finally:
                ENV["PATH"] = saved
            with open(HOOK_N) as f:
                made = int(f.read().strip() or 0)
            if made < k:
                break                                  # the swap did not happen: no more windows
            tried += 1
            after = victim_state()
            ok(before == after, f"{cmd} ({start}): store/ swapped for a symlink to another directory before "
               f"call {k} on claude-auth: that directory keeps its mode, owner and contents", (before, after, out))
        if not tried:      # not a failure: the code may open the paths without an external command naming them
            print(f"  INFO {cmd} ({start}): no command named claude-auth/, the race above was not tried")
if os.path.lexists(VICTIM):
    os.chmod(VICTIM, 0o700)
    shutil.rmtree(VICTIM)
reset_store()

# ====================================================================================================
# req: D-13b
# (2) the compose config of each container. Stubs for the gate daemon and the display units: the
# directories and sockets they would create exist beforehand.
for n in ("alpha", "beta"):
    for sub in ("requests", "answers"):
        os.makedirs(os.path.join(RUN, f"agnt-snbx-{n}-sudo-gate", sub), exist_ok=True)
    for d, s in ((f"agnt-snbx-{n}-display", "agnt-snbx-wayland"), (f"agnt-snbx-{n}-audio", "native")):
        os.makedirs(os.path.join(RUN, d), exist_ok=True)
        so = socket.socket(socket.AF_UNIX)
        so.bind(os.path.join(RUN, d, s))
        so.close()


def dev_config(sbx, profile):
    rc, out, cs = sh("up", profile, "-C", sbx)
    ups = compose_up_calls(cs)
    if not ups:
        ok(False, f"up {profile} reached compose up", out)
        return None
    files, envf = compose_of(ups[0])
    return effective(files, read_vars(envf))


for auth in ("shared", None, "none"):
    label = "CLAUDE_AUTH=" + (auth or "unset (default shared)")
    set_conf(A, "CLAUDE_AUTH", auth)
    for mode_ in ("normal", "strict"):
        set_conf(A, "MODE", mode_)
        for profile in ("headless", "display"):
            cfg = dev_config(A, profile)
            if cfg is None:
                continue
            what = f"dev ({label}, {mode_}, {profile})"
            ok("dev" in cfg and "netguard" in cfg, f"{what}: compose has dev and netguard", list(cfg))
            if "dev" in cfg:
                (check_none if auth == "none" else check_shared)(cfg["dev"], what)
            for name, svc in cfg.items():
                if name != "dev":
                    check_none(svc, f"{name} of {what}")
set_conf(A, "MODE", "normal")
set_conf(A, "CLAUDE_AUTH", None)

# (2) F6: only the dev container of a sandbox with AGENT=claude gets the store; AGENT=opencode
# never (also with CLAUDE_AUTH=shared set explicitly); AGENT=claude set explicitly does
for agent in ("opencode", "claude"):
    set_conf(A, "AGENT", agent)
    for auth in ("shared", None, "none"):
        label = f"AGENT={agent}, CLAUDE_AUTH=" + (auth or "unset (default shared)")
        set_conf(A, "CLAUDE_AUTH", auth)
        for mode_ in ("normal", "strict"):
            set_conf(A, "MODE", mode_)
            for profile in ("headless", "display"):
                cfg = dev_config(A, profile)
                if cfg is None:
                    continue
                what = f"dev ({label}, {mode_}, {profile})"
                if "dev" in cfg:
                    (check_shared if agent == "claude" and auth != "none" else check_none)(cfg["dev"], what)
                else:
                    ok(False, f"{what}: compose has dev", list(cfg))
                for name, svc in cfg.items():
                    if name != "dev":
                        check_none(svc, f"{name} of {what}")
set_conf(A, "AGENT", None)
set_conf(A, "MODE", "normal")
set_conf(A, "CLAUDE_AUTH", None)

# one store for all sandboxes: beta's dev mounts the same host directory as alpha's
ca, cb = dev_config(A, "headless"), dev_config(B, "headless")
sa = [v.get("source") for v in store_mounts(ca["dev"])] if ca else None
sb = [v.get("source") for v in store_mounts(cb["dev"])] if cb else None
ok(sa and sa == sb and os.path.realpath(sa[0]) == os.path.realpath(AUTH), "alpha and beta mount the same claude-auth/", (sa, sb))

# the task container: always the store; its netguard never
rc, out, cs = sh("task", "up")
ups = compose_up_calls(cs)
ok(ups, "task up reached compose up", out)
if ups:
    files, envf = compose_of(ups[0])
    cfg = effective(files, read_vars(envf))
    ok("task" in cfg and "netguard" in cfg, "task compose has task and netguard", list(cfg))
    if "task" in cfg:
        check_shared(cfg["task"], "task container")
    for name, svc in cfg.items():
        if name != "task":
            check_none(svc, f"{name} of the task compose")
    # CLAUDE_AUTH=none in a sandbox's conf does not change the task container (it has no such conf)
    set_conf(A, "CLAUDE_AUTH", "none")
    rc, out, cs = sh("task", "up", "-C", A)
    ups = compose_up_calls(cs)
    if ups:
        files, envf = compose_of(ups[0])
        cfg = effective(files, read_vars(envf))
        check_shared(cfg.get("task", {"environment": {}, "volumes": []}), "task container (run next to a CLAUDE_AUTH=none sandbox)")
    set_conf(A, "CLAUDE_AUTH", None)
    # AGENT=opencode in a sandbox's conf does not change the task container either
    set_conf(A, "AGENT", "opencode")
    rc, out, cs = sh("task", "up", "-C", A)
    ups = compose_up_calls(cs)
    ok(ups, "task up -C (AGENT=opencode sandbox) reached compose up", out)
    if ups:
        files, envf = compose_of(ups[0])
        cfg = effective(files, read_vars(envf))
        check_shared(cfg.get("task", {"environment": {}, "volumes": []}), "task container (run next to an AGENT=opencode sandbox)")
    set_conf(A, "AGENT", None)

# ====================================================================================================
# req: D-13b
# (3) check: the container side of check runs in a mount namespace with the store mounted per case.
SETUP = os.path.join(T, "ns-setup.sh")
OTHER = os.path.join(T, "other", "claude-auth")       # another host directory with the same name
os.makedirs(OTHER, mode=0o700)
with open(SETUP, "w") as f:
    f.write(r'''set -e
how=$1; src=$2; script=$3; shift 3
mount -t tmpfs tmpfs /var/lib
mkdir -p /var/lib/agnt-snbx
[ "$how" = nodir ] || mkdir /var/lib/agnt-snbx/claude-auth
case $how in
    none|nodir) ;;
    bind) mount --bind "$src" /var/lib/agnt-snbx/claude-auth ;;
    ro) mount --bind "$src" /var/lib/agnt-snbx/claude-auth; mount -o remount,bind,ro /var/lib/agnt-snbx/claude-auth ;;
    parent) mount --bind "$src" /var/lib/agnt-snbx ;;
    stacked) mount --bind "$src" /var/lib/agnt-snbx/claude-auth; mount --bind "$OTHER_SRC" /var/lib/agnt-snbx/claude-auth ;;
esac
exec env -i "$@" bash "$script"
''')


def host_check(*args):
    """Run check with the stubs; returns (host env passed to the dev/task exec, the script sent)."""
    rc, out, cs = sh(*args)
    for c in cs:
        a = c["argv"]
        if c.get("stdin") and a[:1] == ["exec"] and "-u" in a and a[a.index("-u") + 1] == "dev":
            env = {}
            for i, x in enumerate(a):
                if x == "-e" and "=" in a[i + 1]:
                    k, v = a[i + 1].split("=", 1)
                    env[k] = v
            return env, c["stdin"]
    ok(False, f"{' '.join(args)}: podman exec of the check script as dev", out)
    return None, None


def section(out):
    out = re.sub(r"\x1b\[[0-9;]*m", "", out)
    lines, on = [], False
    for l in out.splitlines():
        if l.startswith("== "):
            on = "D-13b" in l or "login store" in l.lower()
            continue
        if on:
            lines.append(l.strip())
    return lines


def container_check(host_env, script, how, src, env_value, what, expect_ok):
    env = dict(host_env)
    env.update({"PATH": CSTUB + ":/usr/bin:/bin", "HOME": os.path.join(T, "chome"), "TMPDIR": TMP, "LANG": "C"})
    os.makedirs(env["HOME"], exist_ok=True)
    if env_value is not None:
        env[ENVVAR] = env_value
    r = subprocess.run(["unshare", "-rm", "--", "bash", SETUP, how, src or "-", script, *[f"{k}={v}" for k, v in env.items()]],
                       env={"PATH": "/usr/bin:/bin", "OTHER_SRC": OTHER}, capture_output=True, text=True, timeout=120)
    sec = section(r.stdout)
    fl = [l for l in sec if l.startswith("FAIL")]
    oks = [l for l in sec if l.startswith("OK")]
    if expect_ok:
        ok(sec and not fl and oks, f"check passes: {what}", "\n".join(sec) or r.stdout[-1500:] + r.stderr[-1500:])
    else:
        ok(bool(fl), f"check fails: {what}", "\n".join(sec) or r.stdout[-1500:] + r.stderr[-1500:])


if probe is None or probe.returncode != 0:
    ok(False, "check cases need unshare -rm (not available here)")
else:
    os.makedirs(STORE, exist_ok=True)              # the host store as up created it
    os.chmod(AUTH, 0o700)
    os.chmod(STORE, 0o700)
    set_conf(A, "CLAUDE_AUTH", None)
    dev_env, dev_script = host_check("check", "-C", A)
    task_env, task_script = host_check("task", "check")
    set_conf(A, "CLAUDE_AUTH", "none")
    none_env, none_script = host_check("check", "-C", A)
    set_conf(A, "CLAUDE_AUTH", None)
    ok(dev_env is not None and none_env is not None and dev_env.get("CHECK_AUTH") != none_env.get("CHECK_AUTH"),
       "check tells the container side whether the sandbox shares the store (CLAUDE_AUTH)", (dev_env, none_env))

    shared_cases = [
        ("bind", AUTH, WANT_ENV, "the host claude-auth/ rw and the env as set", True),
        ("bind", AUTH, None, "env unset", False),
        ("bind", AUTH, "", "env empty", False),
        ("bind", AUTH, AT, "env = the mount point, not store/", False),
        ("bind", AUTH, WANT_ENV + "/", "env with a trailing slash", False),
        ("bind", AUTH, "/home/dev/.claude", "env points elsewhere", False),
        ("none", None, WANT_ENV, "no mount (empty directory at the target)", False),
        ("nodir", None, WANT_ENV, "no mount, no directory", False),
        ("parent", SHARE, WANT_ENV, "only the parent agnt-snbx/ is mounted (no mount at the target)", False),
        ("ro", AUTH, WANT_ENV, "the mount is read-only", False),
        ("bind", OTHER, WANT_ENV, "the mount comes from another host directory named claude-auth", False),
        ("bind", STORE, WANT_ENV, "the mount comes from store/, not claude-auth/", False),
        ("bind", os.path.join(T, "other"), WANT_ENV, "the mount comes from an unrelated host directory", False),
        ("stacked", AUTH, WANT_ENV, "another host directory is mounted over the right one", False),
    ]
    for prof, henv, script in (("dev", dev_env, dev_script), ("task", task_env, task_script)):
        if henv is None:
            continue
        for how, src, val, what, good in shared_cases:
            container_check(henv, script, how, src, val, f"{prof}: {what}", good)
    if none_env is not None:
        for how, src, val, what, good in (
                ("none", None, None, "no mount and no env", True),
                ("nodir", None, None, "no mount, no directory, no env", True),
                ("bind", AUTH, None, "the store is mounted", False),
                ("none", None, WANT_ENV, "the env is set", False),
                ("none", None, "", "the env is set (empty)", False),
                ("bind", AUTH, WANT_ENV, "mount and env both present", False)):
            container_check(none_env, none_script, how, src, val, f"dev with CLAUDE_AUTH=none: {what}", good)

    # (2) F6: an AGENT=opencode sandbox never has the store: its check requires that the mount and
    # the env are absent (with CLAUDE_AUTH unset, the default shared, and set to shared)
    for auth in (None, "shared"):
        set_conf(A, "AGENT", "opencode")
        set_conf(A, "CLAUDE_AUTH", auth)
        oc_env, oc_script = host_check("check", "-C", A)
        set_conf(A, "AGENT", None)
        set_conf(A, "CLAUDE_AUTH", None)
        if oc_env is None:
            continue
        label = "dev with AGENT=opencode, CLAUDE_AUTH=" + (auth or "unset")
        for how, src, val, what, good in (
                ("none", None, None, "no mount and no env", True),
                ("nodir", None, None, "no mount, no directory, no env", True),
                ("bind", AUTH, None, "the store is mounted", False),
                ("none", None, WANT_ENV, "the env is set", False),
                ("none", None, "", "the env is set (empty)", False),
                ("bind", AUTH, WANT_ENV, "mount and env both present", False)):
            container_check(oc_env, oc_script, how, src, val, f"{label}: {what}", good)

    # (3) F11: the mount is compared with the host claude-auth/ by device and inode, not by its name
    # or path. The host claude-auth/ is itself the root of a file system (a tmpfs mounted on it, so
    # its path in the mount table is "/"): the same directory mounted passes; the root of another
    # tmpfs (same inode number 1 as a root, another device) fails. Host side and container side run
    # in one user+mount namespace (the container side in a nested one, which sees the same mounts).
    FSROOT = os.path.join(T, "fsroot-case.py")
    OTHER_FS = os.path.join(T, "other-fs", "claude-auth")
    os.makedirs(OTHER_FS)
    with open(FSROOT, "w") as f:
        f.write(r'''import json, os, subprocess, sys
c = json.loads(sys.argv[1])
for d in (c["auth"], c["other_fs"]):
    subprocess.run(["mount", "-t", "tmpfs", "-o", "mode=700", "tmpfs", d], check=True)
os.mkdir(os.path.join(c["auth"], "store"), 0o700)
os.mkdir(os.path.join(c["other_fs"], "store"), 0o700)
open(c["log"], "w").close()
subprocess.run(c["argv"], env=c["env"], capture_output=True, timeout=120)
env = script = None
with open(c["log"]) as f:
    for l in f:
        r = json.loads(l)
        a = r["argv"]
        if r.get("stdin") and a[:1] == ["exec"] and "-u" in a and a[a.index("-u") + 1] == "dev":
            env = [a[i + 1] for i, x in enumerate(a) if x == "-e" and "=" in a[i + 1]]
            script = r["stdin"]
            break
if script is None:
    print("NO-EXEC")
    sys.exit(0)
src = c["auth"] if c["which"] == "auth" else c["other_fs"]
r = subprocess.run(["unshare", "-rm", "--", "bash", c["setup"], "bind", src, script, *env, *c["cenv"]],
                   env={"PATH": "/usr/bin:/bin", "OTHER_SRC": c["other"]}, capture_output=True, text=True, timeout=120)
sys.stdout.write(r.stdout + r.stderr)
''')
    os.makedirs(STORE, exist_ok=True)
    os.makedirs(os.path.join(T, "chome"), exist_ok=True)
    cenv = [f"PATH={CSTUB}:/usr/bin:/bin", f"HOME={os.path.join(T, 'chome')}", f"TMPDIR={TMP}", "LANG=C",
            f"{ENVVAR}={WANT_ENV}"]
    for prof, argv in (("dev", [SH, "check", "-C", A]), ("task", [SH, "task", "check"])):
        for which, what, good in (("auth", "the host claude-auth/ is a file system root and is mounted itself", True),
                                  ("other", "the root of another file system named claude-auth is mounted", False)):
            cfg = {"auth": AUTH, "other_fs": OTHER_FS, "log": LOG, "argv": argv, "env": ENV, "setup": SETUP,
                   "which": which, "cenv": cenv, "other": OTHER}
            r = subprocess.run(["unshare", "-rm", "--", "/usr/bin/python3", "-I", FSROOT, json.dumps(cfg)],
                               env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=300)
            sec = section(r.stdout)
            fl = [l for l in sec if l.startswith("FAIL")]
            detail = "\n".join(sec) or r.stdout[-1500:] + r.stderr[-1500:]
            if good:
                ok(sec and not fl, f"check passes: {prof}: {what}", detail)
            else:
                ok(bool(fl), f"check fails: {prof}: {what}", detail)

shutil.rmtree(T)
print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
