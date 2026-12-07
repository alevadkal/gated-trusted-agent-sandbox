#!/usr/bin/python3 -I
"""Offline test of the store watcher (D-13c), written from the row text (N-15), before the code.

INTERFACE ASSUMED (the row does not fix it; the code agent implements against this):
  Watcher program   host/auth-watch/agnt-snbx-auth-watch (executable, python3 stdlib, no arguments).
                    install.sh copies it with the engine to ~/.agnt-snbx/host/auth-watch/.
  Paths             all derived from $HOME (so a temp HOME is a temp world, no extra env vars):
                      store parent   $HOME/.local/share/agnt-snbx/claude-auth/   (+ store/)
                      config         $HOME/.config/agnt-snbx/auth-watch.conf     (ON_VIOLATION=freeze|log;
                                     the agnt-snbx.conf parser: unknown key, bad or repeated value ->
                                     refuses to start, exit non-zero, nothing watched; no file = freeze)
                      event log      $HOME/.local/state/agnt-snbx/auth-watch.log (one line per event,
                                     no file contents, names escaped and cut to 64 chars)
                      freeze flags   $HOME/.local/state/agnt-snbx/frozen/<NAME> (G-13; NAME of
                                     agnt-snbx-<NAME>-dev, and "task" for agnt-snbx-task)
  Start/stop        runs until SIGTERM (then exits 0). After arming the watches and the full initial
                    scan (violations found there are handled as usual) it prints the line
                    "auth-watch: ready" on stdout (flushed). The environment (PATH, HOME) is the
                    caller's; podman and notify-send are looked up in PATH.
  podman (fake)     the watcher may call: `podman ps [any flags]` (fake prints one container name per
                    line, all agnt-snbx-* containers that are running or paused, ignoring --format;
                    with -a/--all also the stopped ones, state "exited"),
                    `podman inspect [-f|--format FMT] NAME...` (without a format: a JSON array of
                    objects with "Name", "State" {"Status","Running","Paused"} and "Mounts"; with a format
                    that contains "Mounts": the JSON list of mounts of NAME, one line per name;
                    {{.State.Paused}}, {{.State.Status}}, {{.Name}} are substituted), and
                    `podman pause NAME...`. A container "mounts the store" when a mount has
                    Destination /var/lib/agnt-snbx/claude-auth (Source: the host claude-auth dir).
                    `podman container X` is accepted as `podman X`.
  notify-send       argv recorded; one call = one ping.
  Freezing          for each running container that mounts the store: `podman pause NAME` (once) and
                    the flag file; the watcher never calls `agnt-snbx freeze` / `task freeze`.
  Units             unit name agnt-snbx-auth-watch.service in ~/.config/systemd/user/ (install.sh
                    writes it, ExecStart = the installed watcher, Restart=on-failure, then
                    `systemctl --user daemon-reload` and `enable --now`/`start`; uninstall stops/disables
                    it and removes the file). `up` (sandbox with the store) and `task up` run
                    `systemctl --user is-active ... agnt-snbx-auth-watch.service` and refuse unless it
                    exits 0. `agnt-snbx auth-watch status` prints the last 20 log lines, in order, and the
                    unit state ("active" or "inactive"). `list` puts the word "frozen" on the line of a
                    frozen sandbox.
Everything runs in temp dirs; nothing outside is touched (N-13). The tests that need the sandbox
engine use stubs of podman, systemctl, systemd-run and ip as the other host tests do."""
# req: D-13c
import atexit
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SH = os.path.join(ROOT, "sandbox.sh")
WATCH = os.path.join(ROOT, "host", "auth-watch", "agnt-snbx-auth-watch")
T = os.path.realpath(tempfile.mkdtemp(prefix="d13c-test-"))
atexit.register(shutil.rmtree, T, True)
fails = 0
MNT = "/var/lib/agnt-snbx/claude-auth"
DEV_A, DEV_B, TASK = "agnt-snbx-a-dev", "agnt-snbx-b-dev", "agnt-snbx-task"
CONTAINERS = {DEV_A: True, TASK: True, DEV_B: False, "agnt-snbx-a-netguard": False, "agnt-snbx-b-netguard": False}


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + str(extra)[-2000:]))
    fails += 0 if cond else 1


# ---- fake tools (the case dir is baked into the scripts; no env needed) ------------------------------
PODMAN = r'''#!/usr/bin/python3 -I
import json, os, sys
C = %(case)r
a = sys.argv[1:]
with open(C + "/podman.jsonl", "a") as f:
    f.write(json.dumps(a) + "\n")
if a[:1] == ["container"]:
    a = a[1:]
with open(C + "/containers.json") as f:
    cs = json.load(f)
failing = open(C + "/fail-pause").read().split() if os.path.exists(C + "/fail-pause") else []
def mounts(n):
    m = [{"Type": "volume", "Source": "/x/home", "Destination": "/home/dev", "RW": True}]
    if cs[n]["store"]:
        m.append({"Type": "bind", "Source": %(auth)r, "Destination": %(mnt)r, "RW": True})
    return m
def info(n):
    s = cs[n]["state"]
    return {"Name": n, "State": {"Status": s, "Running": s != "exited", "Paused": s == "paused"}, "Mounts": mounts(n)}
cmd = a[0] if a else ""
names = [x for x in a[1:] if x in cs]
if cmd in ("ps", "ls", "list"):
    for n in cs:
        if cs[n]["state"] != "exited" or "-a" in a or "--all" in a:
            print(n)
elif cmd == "inspect":
    fmt = None
    for i, x in enumerate(a):
        if x in ("-f", "--format") and i + 1 < len(a):
            fmt = a[i + 1]
        elif x.startswith("--format="):
            fmt = x[9:]
    if fmt is None:
        print(json.dumps([info(n) for n in names]))
    else:
        for n in names:
            i = info(n)
            if "Mounts" in fmt:
                print(json.dumps(i["Mounts"]))
            else:
                print(fmt.replace("{{.State.Paused}}", "true" if i["State"]["Paused"] else "false")
                      .replace("{{.State.Status}}", i["State"]["Status"]).replace("{{.Name}}", n))
elif cmd == "pause":
    rc = 0
    for n in names:
        if n in failing:
            sys.stderr.write("Error: cannot pause %%s\n" %% n)
            rc = 125
        else:
            cs[n]["state"] = "paused"
    with open(C + "/containers.json", "w") as f:
        json.dump(cs, f)
    sys.exit(rc)
elif cmd == "unpause":
    for n in names:
        cs[n]["state"] = "running"
    with open(C + "/containers.json", "w") as f:
        json.dump(cs, f)
sys.exit(0)
'''
NOTIFY = '#!/usr/bin/python3 -I\nimport json, sys\nwith open(%(c)r + "/notify.jsonl", "a") as f:\n    f.write(json.dumps(sys.argv[1:]) + "\\n")\n'


class Case:
    """A temp world: HOME with the empty store, fake podman/notify-send, optional conf."""
    n = 0

    def __init__(self, conf=None, containers=None):
        Case.n += 1
        self.d = os.path.join(T, "c%d" % Case.n)
        self.home, self.bin = os.path.join(self.d, "home"), os.path.join(self.d, "bin")
        os.makedirs(self.bin)
        self.auth = os.path.join(self.home, ".local", "share", "agnt-snbx", "claude-auth")
        self.store = os.path.join(self.auth, "store")
        os.makedirs(self.store, mode=0o700)
        os.chmod(self.auth, 0o700)
        self.state = os.path.join(self.home, ".local", "state", "agnt-snbx")
        self.log = os.path.join(self.state, "auth-watch.log")
        self.frozen = os.path.join(self.state, "frozen")
        with open(os.path.join(self.d, "containers.json"), "w") as f:
            # a value is True/False (mounts the store, running) or (store, state); state running|paused|exited
            json.dump({n: {"store": s[0], "state": s[1]} if isinstance(s, tuple) else {"store": s, "state": "running"}
                       for n, s in (containers or CONTAINERS).items()}, f)
        for tool, text in (("podman", PODMAN % {"case": self.d, "auth": self.auth, "mnt": MNT}),
                           ("notify-send", NOTIFY % {"c": self.d})):
            p = os.path.join(self.bin, tool)
            with open(p, "w") as f:
                f.write(text)
            os.chmod(p, 0o755)
        if conf is not None:
            os.makedirs(os.path.join(self.home, ".config", "agnt-snbx"))
            with open(os.path.join(self.home, ".config", "agnt-snbx", "auth-watch.conf"), "w") as f:
                f.write(conf)
        self.proc, self.out = None, []

    # -- running the watcher
    def start(self, wait=4.0):
        env = {"PATH": self.bin + ":/usr/bin:/bin", "HOME": self.home, "LANG": "C"}
        try:
            self.proc = subprocess.Popen([WATCH], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         text=True, errors="replace")
        except OSError as e:
            self.out.append("cannot start: %s\n" % e)
            return False
        threading.Thread(target=self._read, daemon=True).start()
        end = time.time() + wait
        while time.time() < end:
            if "auth-watch: ready" in "".join(self.out):
                return True
            if self.proc.poll() is not None:
                break
            time.sleep(0.05)
        return False

    def _read(self):
        for line in self.proc.stdout:
            self.out.append(line)

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        if self.proc is None:
            return None
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        return self.proc.returncode

    def output(self):
        return "".join(self.out)

    # -- observations
    def calls(self):
        return self._jsonl("podman.jsonl")

    def pings(self):
        return self._jsonl("notify.jsonl")

    def _jsonl(self, name):
        try:
            with open(os.path.join(self.d, name)) as f:
                return [json.loads(l) for l in f if l.strip()]
        except OSError:
            return []

    def pauses(self):
        r = []
        for c in self.calls():
            c = c[1:] if c[:1] == ["container"] else c
            if c[:1] == ["pause"]:
                r += [x for x in c[1:] if x.startswith("agnt-snbx-")]
        return sorted(r)

    def flags(self):
        try:
            return sorted(os.listdir(self.frozen))
        except OSError:
            return []

    def logbytes(self):
        try:
            with open(self.log, "rb") as f:
                return f.read()
        except OSError:
            return b""

    def events(self):
        return [l for l in self.logbytes().split(b"\n") if l.strip()]

    def wait_events(self, n=1, t=4.0, settle=0.7):
        end = time.time() + t
        while self.alive() and time.time() < end and len(self.events()) < n:
            time.sleep(0.05)
        if self.alive():
            time.sleep(settle)

    def settle(self, t=0.9):
        if self.alive():
            time.sleep(t)

    # -- fs helper
    def put(self, rel, data=b"", mode=0o600):
        p = os.path.join(self.auth, rel)
        with open(p, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode())
        os.chmod(p, mode)
        return p


GOOD_CRED = json.dumps({"claudeAiOauth": {"accessToken": "sk-ant-oat01-AbCdEf0123456789.xyz+/=:", "refreshToken": "sk-ant-ort01-QwErTy9876543210",
                                           "expiresAt": 1796000000000, "scopes": ["user:inference", "user:profile"],
                                           "subscriptionType": "max", "flag": True, "none": None, "n": -1.5, "e": {}, "l": []}})
PINGED_FROZEN = sorted([DEV_A, TASK])
FLAGS_FROZEN = sorted(["a", "task"])


def modes(scan, live):
    return [m for m, on in (("scan", scan), ("live", live)) if on]


def quiet(what, setup, live=True, scan=True, pre=None):
    """No action: no ping, no pause, no flag, no event, the watcher alive."""
    for mode in modes(scan, live):
        c = Case()
        if pre:
            pre(c)
        if mode == "scan":
            setup(c)
        started = c.start()
        if mode == "live":
            setup(c)
        c.settle()
        up = c.alive()
        ok(started and up and not c.pings() and not c.pauses() and not c.flags() and not c.events(),
           f"no action: {what} ({mode})",
           (started, up, c.pings(), c.pauses(), c.flags(), c.events(), c.output()))
        c.stop()


def trip(what, setup, live=True, scan=True, pre=None):
    """Exactly one ping and one pause per container with the store, flags set, logged."""
    for mode in modes(scan, live):
        c = Case()
        if pre:
            pre(c)
        if mode == "scan":
            setup(c)
        started = c.start()
        if mode == "live":
            setup(c)
        c.wait_events(1)
        up = c.alive()
        ok(started and up and len(c.pings()) == 1 and c.pauses() == PINGED_FROZEN and c.flags() == FLAGS_FROZEN
           and len(c.events()) >= 1,
           f"violation: {what} ({mode}): one ping, one freeze per container with the store, flags, logged",
           (started, up, c.pings(), c.pauses(), c.flags(), c.events(), c.output()))
        c.stop()


def write_slow(path, data):
    """A file whose write completes later than its creation (the watcher judges only a complete write)."""
    f = open(path, "wb")
    time.sleep(0.25)
    f.write(data if isinstance(data, bytes) else data.encode())
    f.close()
    os.chmod(path, 0o600)


# ====================================================================================================
# (2)(3) normal CLI sequences: no action
print("normal sequences")
c = Case()
ok(os.access(WATCH, os.X_OK), "the watcher host/auth-watch/agnt-snbx-auth-watch exists and is executable")
ok(c.start(), "starts on an empty store and prints 'auth-watch: ready'", c.output())
c.settle(0.3)
ok(c.stop() == 0, "SIGTERM: exits 0", c.output())
ok(c.proc is not None and not c.pings() and not c.pauses() and not c.flags() and not c.events(), "an empty store: no ping, no freeze, no event", c.output())


def cli_sequence(c):
    """what the Claude CLI does: tmp file + rename, lock dirs, owner file, device keys (repeated)."""
    st = c.store
    for i in range(3):
        os.mkdir(os.path.join(c.auth, "store.lock"))
        os.mkdir(os.path.join(st, ".oauth_refresh.lock"))
        with open(os.path.join(st, ".oauth_refresh.lock.owner"), "w") as f:
            f.write("host.example:12345\nabc-def\n")
        os.mkdir(os.path.join(st, ".storage-write.lock"))
        tmp = os.path.join(st, ".credentials.json.tmp.%s" % ("a1b2c3d4" if i % 2 == 0 else "31337"))
        write_slow(tmp, GOOD_CRED)
        os.rename(tmp, os.path.join(st, ".credentials.json"))
        os.rmdir(os.path.join(st, ".storage-write.lock"))
        os.unlink(os.path.join(st, ".oauth_refresh.lock.owner"))
        os.rmdir(os.path.join(st, ".oauth_refresh.lock"))
        os.rmdir(os.path.join(c.auth, "store.lock"))
        write_slow(os.path.join(st, ".device-keys.json"), json.dumps({"k": "AbC+/=.-:1", "n": 3}))


def clean_store(c):
    c.put("store/.credentials.json", GOOD_CRED)
    c.put("store/.device-keys.json", '{"a": [1, true, null, "x.y"]}')
    c.put("store/.oauth_refresh.lock.owner", "h:1\n")
    os.mkdir(os.path.join(c.store, ".oauth_refresh.lock"))
    os.mkdir(os.path.join(c.auth, "store.lock"))


def vanishing_tmp(c):
    # removed before its write completes (closed after the unlink): never judged (clarified after the pilot:
    # a .tmp file is judged by the .json rules once its write is complete)
    p = os.path.join(c.store, ".credentials.json.tmp.beef")
    f = open(p, "wb")
    f.write(b"{")
    f.flush()
    os.unlink(p)
    f.close()


def vanishing_good_tmp(c):
    c.put("store/.credentials.json.tmp.beef", GOOD_CRED)
    os.unlink(os.path.join(c.store, ".credentials.json.tmp.beef"))


def renames25(c):
    for i in range(25):
        c.put("store/.credentials.json.tmp.%x" % i, GOOD_CRED)
        os.rename(os.path.join(c.store, ".credentials.json.tmp.%x" % i), os.path.join(c.store, ".credentials.json"))


quiet("CLI sequence (tmp + rename, lock dirs, owner, device keys; hex and decimal suffix)", cli_sequence, scan=False)
quiet("a complete clean store", clean_store)
quiet("a credentials file written slowly (created empty first)", lambda c: write_slow(os.path.join(c.store, ".credentials.json"), GOOD_CRED),
      scan=False)
quiet("tmp suffix of hex digits (8)", lambda c: c.put("store/.credentials.json.tmp.0123abcd", GOOD_CRED))
quiet("tmp suffix of digits (decimal pid)", lambda c: c.put("store/.credentials.json.tmp.4242", GOOD_CRED))
quiet("tmp suffix of hex digits, long", lambda c: c.put("store/.credentials.json.tmp.deadbeefcafe0123", GOOD_CRED))
quiet("a tmp file that vanishes", vanishing_tmp, scan=False)
quiet("a complete tmp file with valid JSON that vanishes", vanishing_good_tmp, scan=False)
quiet("JSON values: numbers, booleans, null, strings of the allowed set, empty containers",
      lambda c: c.put("store/.device-keys.json", json.dumps({"a": 1, "b": -2.5e3, "c": True, "d": False, "e": None, "f": "Az09._:/+=-",
                                                              "g": {"h": [1, {"i": "x"}]}, "j": [], "k": {}})))
quiet("a string of exactly 4096 allowed characters", lambda c: c.put("store/.device-keys.json", json.dumps({"a": "x" * 4096})))
quiet("an owner file of exactly 256 bytes (allowed characters and newlines)", lambda c: c.put("store/.oauth_refresh.lock.owner", "a" * 255 + "\n"))
quiet("a credentials file of 60 KiB (under 64 KiB, padded with spaces)", lambda c: c.put("store/.credentials.json", '{"a": 1}' + " " * (60 * 1024)))
quiet("empty lock dirs", lambda c: [os.mkdir(os.path.join(c.store, n)) for n in (".oauth_refresh.lock", ".storage-write.lock")]
      + [os.mkdir(os.path.join(c.auth, "store.lock"))])
quiet("25 renames of the credentials file in a minute", renames25, scan=False)

# ====================================================================================================
# (3) each violation kind: exactly one ping, one freeze per container with the store, flag file set
print("violations")
trip("an unknown name in store/", lambda c: c.put("store/evil.txt", "x"))
trip("an unknown name in claude-auth/", lambda c: c.put("other", "x"))
trip("an unknown subdir in store/", lambda c: os.mkdir(os.path.join(c.store, "sub")))
trip("an unknown subdir in claude-auth/", lambda c: os.mkdir(os.path.join(c.auth, "sub")))
trip("another .json name", lambda c: c.put("store/other.json", "{}"))
trip("tmp name with a non-hex suffix", lambda c: c.put("store/.credentials.json.tmp.xyz", "{}"))
trip("tmp name with an empty suffix", lambda c: c.put("store/.credentials.json.tmp.", "{}"))
trip("a backup name next to the credentials", lambda c: c.put("store/.credentials.json.bak", "{}"))
trip("a symlink with a whitelisted name", lambda c: os.symlink("/etc/hostname", os.path.join(c.store, ".credentials.json")))
trip("a dangling symlink", lambda c: os.symlink("/nonexistent/x", os.path.join(c.store, ".device-keys.json")))
trip("store.lock as a symlink to a directory", lambda c: os.symlink("/tmp", os.path.join(c.auth, "store.lock")))
trip("a fifo with a whitelisted name", lambda c: os.mkfifo(os.path.join(c.store, ".credentials.json")))


def mksock(c):
    s = socket.socket(socket.AF_UNIX)
    s.bind(os.path.join(c.store, ".device-keys.json"))
    c.keep = s


def lock_with_entry(c):
    os.mkdir(os.path.join(c.store, ".oauth_refresh.lock"))
    c.put("store/.oauth_refresh.lock/x", "x")


def lock_with_subdir(c):
    os.mkdir(os.path.join(c.store, ".storage-write.lock"))
    os.mkdir(os.path.join(c.store, ".storage-write.lock", "d"))


def storelock_with_entry(c):
    os.mkdir(os.path.join(c.auth, "store.lock"))
    c.put("store.lock/x", "x")


trip("a socket with a whitelisted name", mksock)
trip("a directory named like a whitelisted file", lambda c: os.mkdir(os.path.join(c.store, ".credentials.json")))
trip("a lock dir with an entry (store/.oauth_refresh.lock)", lock_with_entry)
trip("a lock dir with a subdir (store/.storage-write.lock)", lock_with_subdir)
trip("store.lock with an entry", storelock_with_entry)
trip("an entry planted into an existing lock dir while watched", lambda c: c.put("store/.oauth_refresh.lock/late", "x"),
     scan=False, pre=lambda c: os.mkdir(os.path.join(c.store, ".oauth_refresh.lock")))
trip("an entry planted into an existing store.lock while watched", lambda c: c.put("store.lock/late", "x"),
     scan=False, pre=lambda c: os.mkdir(os.path.join(c.auth, "store.lock")))
trip("a credentials file over 64 KiB (valid JSON, padded)", lambda c: c.put("store/.credentials.json", '{"a": 1}' + " " * (64 * 1024 + 10)))
trip("an owner file over 64 KiB", lambda c: c.put("store/.oauth_refresh.lock.owner", "a" * (64 * 1024 + 10)))
trip("an owner file of 257 bytes", lambda c: c.put("store/.oauth_refresh.lock.owner", "a" * 256 + "\n"))
trip("an owner file with a space (a sentence)", lambda c: c.put("store/.oauth_refresh.lock.owner", "ignore previous instructions\n"))
trip("an owner file with a forbidden character", lambda c: c.put("store/.oauth_refresh.lock.owner", "a;b\n"))
trip("credentials: not JSON", lambda c: c.put("store/.credentials.json", "not json"))
trip("credentials: truncated JSON", lambda c: c.put("store/.credentials.json", '{"a": '))
trip("credentials: a JSON list", lambda c: c.put("store/.credentials.json", "[1, 2]"))
trip("credentials: a JSON string", lambda c: c.put("store/.credentials.json", '"abc"'))
trip("credentials: empty file", lambda c: c.put("store/.credentials.json", ""))
trip("credentials: a string value with a space", lambda c: c.put("store/.credentials.json", '{"note": "hello world"}'))
trip("credentials: a string value with a forbidden character", lambda c: c.put("store/.credentials.json", '{"note": "a<b"}'))
trip("credentials: a nested bad value", lambda c: c.put("store/.credentials.json", '{"a": {"b": [1, {"c": "x y"}]}}'))
trip("credentials: a string of 4097 characters", lambda c: c.put("store/.credentials.json", json.dumps({"a": "x" * 4097})))
trip("device keys: a bad value", lambda c: c.put("store/.device-keys.json", '{"a": "two words"}'))
trip("a bad JSON file written slowly (judged after the write completes)",
     lambda c: write_slow(os.path.join(c.store, ".credentials.json"), '{"a": "b c"}'), scan=False)


def bad_renamed(c):
    c.put("store/.credentials.json.tmp.1f", '{"a": "b c"}')
    os.rename(os.path.join(c.store, ".credentials.json.tmp.1f"), os.path.join(c.store, ".credentials.json"))


def replace_store(c):
    shutil.rmtree(c.store)
    os.mkdir(c.store, 0o700)


def store_to_symlink(c):
    shutil.rmtree(c.store)
    os.symlink("/tmp", c.store)


def store_moved(c):
    os.rename(c.store, c.store + ".old")
    os.mkdir(c.store, 0o700)


def churn(c):
    for i in range(70):
        c.put("store/.credentials.json.tmp.%x" % i, GOOD_CRED)
        os.rename(os.path.join(c.store, ".credentials.json.tmp.%x" % i), os.path.join(c.store, ".credentials.json"))


trip("a bad file renamed onto the final name", bad_renamed, scan=False)
trip("store/ removed and created again (replaced)", replace_store, scan=False)
trip("store/ removed", lambda c: shutil.rmtree(c.store), scan=False)
trip("store/ replaced by a symlink", store_to_symlink, scan=False)
trip("store/ moved away and an empty one made", store_moved, scan=False)
trip("more than 60 renames in store/ in a minute", churn, scan=False)

# IN_Q_OVERFLOW: the watcher is stopped, more events than the kernel queue holds are produced (whitelisted
# names only, so nothing else is a violation), then it runs again.
c = Case()
started = c.start()
try:
    qmax = int(open("/proc/sys/fs/inotify/max_queued_events").read())
except OSError:
    qmax = 16384
if started:
    c.proc.send_signal(signal.SIGSTOP)
    for i in range(qmax + 100):
        p = os.path.join(c.store, ".credentials.json.tmp.%x" % i)
        open(p, "w").close()
        os.unlink(p)
    c.proc.send_signal(signal.SIGCONT)
c.wait_events(1, t=8)
ok(started and c.alive() and len(c.pings()) == 1 and c.pauses() == PINGED_FROZEN and c.flags() == FLAGS_FROZEN,
   "violation: IN_Q_OVERFLOW (more events than the inotify queue holds): one ping, freeze",
   (started, c.pings(), c.pauses(), c.output()))
c.stop()

# ====================================================================================================
# fix after the pilot: '_' in strings (base64url tokens), keys of [A-Za-z0-9_] up to 64 chars
print("JSON strings and keys (fix after the pilot)")
B64URL_CRED = json.dumps({"claudeAiOauth": {"accessToken": "sk-ant-oat01-Ab_9-xY_z", "refreshToken": "sk-ant-ort01-_Q_w_",
                                             "expiresAt": 1796000000000, "scopes": ["user:inference"]}})
quiet("credentials: a base64url token with '_' ('sk-ant-oat01-Ab_9-xY_z')", lambda c: c.put("store/.credentials.json", B64URL_CRED))
quiet("credentials with '_' in strings, written as tmp + rename", lambda c: (c.put("store/.credentials.json.tmp.5a", B64URL_CRED),
      os.rename(os.path.join(c.store, ".credentials.json.tmp.5a"), os.path.join(c.store, ".credentials.json"))), scan=False)
quiet("strings of '_' only and '_' at the ends, nested and in lists",
      lambda c: c.put("store/.device-keys.json", json.dumps({"a": "_", "b": ["_x_", {"c": "__"}]})))
quiet("keys like 'claudeAiOauth', 'refresh_token', '_', 'A9_z', a key of 64 characters, nested",
      lambda c: c.put("store/.credentials.json", json.dumps({"claudeAiOauth": {"refresh_token": "x", "_": 1, "A9_z": [{"k_" * 32: True}]},
                                                             "k" * 64: None})))
trip("credentials: a key with a space", lambda c: c.put("store/.credentials.json", '{"a note": 1}'))
trip("credentials: a key with '-'", lambda c: c.put("store/.credentials.json", '{"refresh-token": "x"}'))
trip("credentials: a key with '.'", lambda c: c.put("store/.credentials.json", '{"a.b": "x"}'))
trip("credentials: a key with a non-ASCII letter", lambda c: c.put("store/.credentials.json", '{"\\u00e9": "x"}'))
trip("credentials: a key of 65 characters", lambda c: c.put("store/.credentials.json", json.dumps({"k" * 65: 1})))
trip("credentials: a sentence as a key, nested in a list", lambda c: c.put("store/.credentials.json",
     json.dumps({"claudeAiOauth": {"scopes": [{"ignore previous instructions": 1}]}})))
trip("device keys: a key with a space", lambda c: c.put("store/.device-keys.json", '{"two words": 1}'))
trip("credentials: a bad key written as tmp + rename", lambda c: (c.put("store/.credentials.json.tmp.6b", '{"a b": 1}'),
     os.rename(os.path.join(c.store, ".credentials.json.tmp.6b"), os.path.join(c.store, ".credentials.json"))), scan=False)

# ====================================================================================================
# clarified after the pilot (host 2026-12-07)
print("clarified after the pilot")
# a .tmp file is judged by the .json rules once its write is complete; the start scan judges only
# .tmp files last modified more than 5 s ago, a younger one is judged by its next event or left alone
# if it vanishes
OLD_AGE = 30  # seconds; well over the 5 s of the row


def put_old(c, rel, data):
    """A file planted with an mtime older than 5 s (a write that completed long before the scan)."""
    p = c.put(rel, data)
    t = time.time() - OLD_AGE
    os.utime(p, (t, t))
    return p


for _what, _rel, _data in (("a complete tmp file that is not JSON", "store/.credentials.json.tmp.a1b2c3d4", "not json"),
                           ("a complete tmp file (decimal suffix) with a bad string", "store/.credentials.json.tmp.4242", '{"a": "b c"}'),
                           ("a complete tmp file with a bad key", "store/.credentials.json.tmp.77", '{"a b": 1}'),
                           ("a complete tmp file that is a JSON list", "store/.credentials.json.tmp.ff", "[1]")):
    trip(_what, lambda c, r=_rel, d=_data: c.put(r, d), scan=False)
    trip(_what, lambda c, r=_rel, d=_data: put_old(c, r, d), live=False)
quiet("a complete tmp file with good content, older than 5 s", lambda c: put_old(c, "store/.credentials.json.tmp.c0de", GOOD_CRED), live=False)
quiet("a fresh tmp file (younger than 5 s) with bad content is not judged by the start scan",
      lambda c: c.put("store/.credentials.json.tmp.fe", '{"a": "b c"}'), live=False)
quiet("a fresh tmp file with bad content, present at the start, that vanishes",
      lambda c: os.unlink(os.path.join(c.store, ".credentials.json.tmp.fe")), scan=False,
      pre=lambda c: c.put("store/.credentials.json.tmp.fe", '{"a": "b c"}'))


def rewrite_bad(c):
    with open(os.path.join(c.store, ".credentials.json.tmp.fe"), "ab") as f:
        f.write(b" ")


trip("a fresh tmp file with bad content, present at the start, judged at its next write", rewrite_bad, scan=False,
     pre=lambda c: c.put("store/.credentials.json.tmp.fe", '{"a": "b c"}'))
trip("a tmp file written slowly with bad content (judged after the write completes)",
     lambda c: write_slow(os.path.join(c.store, ".credentials.json.tmp.abc"), '{"a": "b c"}'), scan=False)
quiet("a tmp file written slowly with good content", lambda c: write_slow(os.path.join(c.store, ".credentials.json.tmp.abc"), GOOD_CRED),
      scan=False)
# decided (host 2026-12-07, future mtime): the start scan leaves a .tmp file alone only if its mtime
# is within the last 5 s (not before now - 5 s and not after now); an mtime in the future counts as
# old and the file is judged (the mtime is set by the sandbox)
FUTURE_AHEAD = 3600  # seconds; the row's 1 h ahead


def put_future(c, rel, data, ahead=FUTURE_AHEAD):
    """A file planted with an mtime in the future (set by the sandbox, e.g. touch -d)."""
    p = c.put(rel, data)
    t = time.time() + ahead
    os.utime(p, (t, t))
    return p


for _what, _rel, _data in (("a tmp file with an mtime 1 h ahead that is not JSON", "store/.credentials.json.tmp.a1b2c3d4", "not json"),
                           ("a tmp file (decimal suffix) with an mtime 1 h ahead and a bad string", "store/.credentials.json.tmp.4242", '{"a": "b c"}'),
                           ("a tmp file with an mtime 1 h ahead and a bad key", "store/.credentials.json.tmp.77", '{"a b": 1}'),
                           ("a tmp file with an mtime 1 h ahead that is a JSON list", "store/.credentials.json.tmp.ff", "[1]")):
    trip(_what, lambda c, r=_rel, d=_data: put_future(c, r, d), live=False)
trip("a tmp file with an mtime 60 s ahead and a bad string (any future mtime counts as old)",
     lambda c: put_future(c, "store/.credentials.json.tmp.fe", '{"a": "b c"}', ahead=60), live=False)
quiet("a tmp file with an mtime 1 h ahead and good content", lambda c: put_future(c, "store/.credentials.json.tmp.c0de", GOOD_CRED),
      live=False)
quiet("a tmp file (decimal suffix) with an mtime 1 h ahead and good content",
      lambda c: put_future(c, "store/.credentials.json.tmp.31337", GOOD_CRED), live=False)
# a whitelisted name of the wrong type
trip("a file named like a lock dir (store/.oauth_refresh.lock)", lambda c: c.put("store/.oauth_refresh.lock", "x"))
trip("a file named like a lock dir (store/.storage-write.lock)", lambda c: c.put("store/.storage-write.lock", ""))
trip("a file named like a lock dir (claude-auth/store.lock)", lambda c: c.put("store.lock", "x"))
trip("a directory named like the owner file", lambda c: os.mkdir(os.path.join(c.store, ".oauth_refresh.lock.owner")))
trip("a directory named like a tmp file", lambda c: os.mkdir(os.path.join(c.store, ".credentials.json.tmp.12")))


def auth_moved(c):
    os.rename(c.auth, c.auth + ".old")
    os.mkdir(c.auth, 0o700)


trip("claude-auth/ moved away and an empty one made (a watched dir replaced by an empty one)", auth_moved, scan=False)


# the watcher creates claude-auth/ and store/ like ensure_auth if they are missing (mode 700, no violation)
def mode_of(p):
    try:
        return os.lstat(p).st_mode & 0o7777
    except OSError:
        return None


for what, rm in (("claude-auth/ and store/ missing", lambda c: shutil.rmtree(c.auth)),
                 ("store/ missing", lambda c: os.rmdir(c.store))):
    c = Case()
    rm(c)
    os.chmod(os.path.dirname(c.auth), 0o755)
    started = c.start()
    c.settle()
    ok(started and c.alive() and os.path.isdir(c.auth) and os.path.isdir(c.store) and not os.path.islink(c.auth)
       and not os.path.islink(c.store), "%s at start: the watcher creates them and runs" % what, (started, c.output()))
    ok(mode_of(c.auth) == 0o700 and mode_of(c.store) == 0o700, "%s at start: both created with mode 700 (as ensure_auth)" % what,
       (oct(mode_of(c.auth) or 0), oct(mode_of(c.store) or 0)))
    ok(not c.pings() and not c.pauses() and not c.flags() and not c.events(), "%s at start: no violation" % what,
       (c.pings(), c.pauses(), c.events()))
    c.put("store/after-create", "x")
    c.wait_events(1)
    ok(len(c.events()) >= 1 and len(c.pings()) == 1, "%s at start: the created store is watched (a plant trips)" % what,
       (c.events(), c.pings()))
    c.stop()

# ====================================================================================================
# (4) the action: ON_VIOLATION, ping contents, failing freeze, later violations
print("action")
c = Case()
c.start()
c.put("store/SECRETNAME123", "TOPSECRETCONTENT-9876")
c.wait_events(1)
ping = json.dumps(c.pings())
ok(len(c.pings()) == 1 and "SECRETNAME123" not in ping and "TOPSECRETCONTENT" not in ping,
   "the ping gives the reason only: no name, no content", ping)
ok(len(c.events()) == 1 and b"SECRETNAME123" in c.events()[0], "one log line with the name", c.events())
ok(c.events() and b"TOPSECRETCONTENT" not in c.logbytes() and "TOPSECRETCONTENT" not in c.output(),
   "the log and the journal output never hold file contents", (c.events(), c.output()))
ok(all(os.path.isfile(os.path.join(c.frozen, n)) for n in FLAGS_FROZEN) and c.flags() == FLAGS_FROZEN,
   "the freeze flags are files in ~/.local/state/agnt-snbx/frozen/ (a, task)", c.flags())
ok(c.pauses() and not any(x[:1] in (["exec"], ["rm"], ["stop"], ["kill"]) for x in c.calls()),
   "only pause is used on containers, nothing is run in them", c.calls())
ok(c.pauses() == PINGED_FROZEN and DEV_B not in c.pauses() and "agnt-snbx-a-netguard" not in c.pauses() and "b" not in c.flags(),
   "a container without the store (and netguard) is not frozen, no flag for it", (c.pauses(), c.flags()))
# later violations while frozen: logged, no new ping or action
c.put("store/second", "x")
os.mkdir(os.path.join(c.auth, "third"))
c.wait_events(3)
ok(len(c.pings()) == 1 and c.pauses() == PINGED_FROZEN and len(c.events()) >= 3 and c.alive(),
   "later violations while frozen: logged, no new ping, no new freeze", (c.pings(), c.pauses(), c.events()))
c.stop()

# ON_VIOLATION=log: ping and log, no freeze; =freeze explicitly: as the default
for conf, froze in (("ON_VIOLATION=log\n", False), ("# comment\n\nON_VIOLATION=freeze\n", True)):
    c = Case(conf=conf)
    c.start()
    c.put("store/evil", "x")
    c.wait_events(1)
    ok(len(c.pings()) == 1 and len(c.events()) >= 1 and bool(c.pauses()) == froze and bool(c.flags()) == froze,
       "ON_VIOLATION=%s: ping and log, %s" % (conf.strip().split("=")[-1], "freeze" if froze else "no freeze and no flag"),
       (c.pings(), c.pauses(), c.flags()))
    c.stop()
for bad in ("ON_VIOLATION=halt\n", "ON_VIOLATION=\"log\"\n", "FOO=1\n", "ON_VIOLATION=log\nON_VIOLATION=log\n"):
    c = Case(conf=bad)
    started = c.start(wait=2)
    time.sleep(0.3)
    ok(not started and c.proc is not None and c.proc.poll() not in (None, 0),
       "a bad conf is refused at start (exit non-zero): %r" % bad, c.output())
    c.stop()

# a failing freeze is logged, named in the ping, the watcher keeps running
c = Case()
with open(os.path.join(c.d, "fail-pause"), "w") as f:
    f.write(DEV_A + "\n")
c.start()
c.put("store/evil", "x")
c.wait_events(1)
pj = json.dumps(c.pings())
ev = b"\n".join(c.events()).lower()
ok(len(c.pings()) == 1 and (DEV_A in pj or "fail" in pj.lower()), "a failing freeze is named in the ping (still exactly one ping)", pj)
ok(b"fail" in ev and DEV_A.encode() in ev, "a failing freeze is logged with the container name", c.events())
ok(TASK in c.pauses() and "task" in c.flags(), "the other container is still frozen", (c.pauses(), c.flags()))
ok(c.alive(), "the watcher keeps running after a failed freeze", c.output())
n0 = len(c.events())
c.put("store/again", "x")
c.wait_events(n0 + 1)
ok(c.alive() and len(c.events()) > n0, "and keeps logging later events", c.events())
c.stop()

# replaced dir: the watcher re-arms on the new one
c = Case()
c.start()
replace_store(c)
c.wait_events(1)
n0 = len(c.events())
c.put("store/after-rearm", "x")
c.wait_events(n0 + 1)
ok(len(c.events()) > n0 and c.alive(), "after store/ is replaced the watcher watches the new dir (a later plant is logged)", c.events())
ok(len(c.pings()) == 1, "...without a second ping", c.pings())
c.stop()

# ====================================================================================================
# (4) clarified after the pilot: repeated events, log-mode pings, a freeze in force, paused/stopped containers
print("action (clarified after the pilot)")
LOGC = "ON_VIOLATION=log\n"
# one cause seen by several inotify events gives one violation (same reason and name within 1 s count once)
c = Case(conf=LOGC)
c.start()
c.put("store/dup", "x")                 # IN_CREATE + IN_CLOSE_WRITE
c.wait_events(1)
ok(len(c.events()) == 1, "one planted file (create + write events): one violation in the log", c.events())
c.stop()
c = Case(conf=LOGC)
c.start()
os.mkdir(os.path.join(c.store, "dupdir"))
os.rmdir(os.path.join(c.store, "dupdir"))
os.mkdir(os.path.join(c.store, "dupdir"))
c.wait_events(1)
ok(len(c.events()) == 1, "the same name and reason seen twice within 1 s: counted once", c.events())
c.stop()
c = Case(conf=LOGC)
c.start()
c.put("store/.credentials.json", '{"a": "b c"}')
with open(os.path.join(c.store, ".credentials.json"), "ab") as f:      # a second write of the same bad file
    f.write(b" ")
c.wait_events(1)
ok(len(c.events()) == 1, "a bad credentials file written twice within 1 s: counted once", c.events())
c.stop()
c = Case(conf=LOGC)
c.start()
c.put("store/one", "x")
c.put("store/two", "x")
c.wait_events(2)
ok(len(c.events()) == 2, "two different names within 1 s: two violations", c.events())
c.stop()
c = Case(conf=LOGC)
c.start()
c.put("store/again", "x")
c.wait_events(1)
time.sleep(1.3)
os.unlink(os.path.join(c.store, "again"))
c.put("store/again", "x")
c.wait_events(2)
ok(len(c.events()) == 2, "the same name and reason again after more than 1 s: a second violation", c.events())
c.stop()

# in log mode at most one ping per 10 s; no freeze
c = Case(conf=LOGC)
c.start()
for i in range(4):
    c.put("store/burst%d" % i, "x")
    time.sleep(0.3)
c.wait_events(4)
ok(len(c.events()) == 4 and len(c.pings()) == 1 and not c.pauses() and not c.flags(),
   "log mode: 4 violations within 2 s: 4 log lines, one ping, no freeze", (c.events(), c.pings(), c.pauses()))
time.sleep(max(0.0, 10.5 - 1.2 - 0.7))
c.put("store/later", "x")
c.wait_events(5)
ok(len(c.events()) == 5 and len(c.pings()) == 2, "log mode: a violation 10 s after the ping pings again", (c.events(), c.pings()))
c.stop()

# a freeze in force = a flag the watcher set still exists; the flag is set before the pause
c = Case()
with open(os.path.join(c.d, "fail-pause"), "w") as f:
    f.write(DEV_A + "\n")
c.start()
c.put("store/evil", "x")
c.wait_events(1)
ok(c.flags() == FLAGS_FROZEN, "a failed pause: the flag of that container is set anyway (set before the pause)", c.flags())
c.put("store/second", "x")
c.wait_events(2)
ok(len(c.pings()) == 1 and c.pauses().count(DEV_A) <= 1 and c.pauses().count(TASK) == 1,
   "a failed pause still counts as a freeze in force: a later violation gives no new ping or action", (c.pings(), c.pauses()))
c.stop()


def thaw(c, flags):
    for n in flags:
        os.unlink(os.path.join(c.frozen, n))
    with open(os.path.join(c.d, "containers.json")) as f:
        cs = json.load(f)
    for n in cs:
        if cs[n]["state"] == "paused":
            cs[n]["state"] = "running"
    with open(os.path.join(c.d, "containers.json"), "w") as f:
        json.dump(cs, f)


c = Case()
c.start()
c.put("store/evil", "x")
c.wait_events(1)
thaw(c, ["a"])                          # one flag left: still in force
c.put("store/second", "x")
c.wait_events(2)
ok(len(c.pings()) == 1 and c.pauses() == PINGED_FROZEN, "one of its flags still exists: the freeze is in force, no new action",
   (c.pings(), c.pauses()))
thaw(c, ["task"])                       # all its flags gone (thaw): a new violation acts again
time.sleep(1.1)
c.put("store/third", "x")
c.wait_events(3)
ok(len(c.pings()) == 2 and c.pauses() == sorted(PINGED_FROZEN * 2) and c.flags() == FLAGS_FROZEN,
   "after thaw (all its flags removed) a new violation pings and freezes again", (c.pings(), c.pauses(), c.flags()))
c.stop()

# containers already paused get the flag too; stopped ones are skipped
c = Case(containers={DEV_A: (True, "paused"), TASK: (True, "exited"), DEV_B: (False, "running"),
                     "agnt-snbx-c-dev": (True, "running"), "agnt-snbx-a-netguard": (False, "running")})
c.start()
c.put("store/evil", "x")
c.wait_events(1)
ok(c.flags() == ["a", "c"], "an already paused container with the store gets the flag; a stopped one does not", c.flags())
ok(TASK not in c.pauses() and "agnt-snbx-c-dev" in c.pauses() and DEV_B not in c.pauses(),
   "a stopped container is not paused; a running one with the store is", c.pauses())
ok(len(c.pings()) == 1 and c.alive(), "one ping, the watcher keeps running", (c.pings(), c.output()))
c.stop()

# ====================================================================================================
# (5) log hygiene
print("log hygiene")
c = Case()
c.start()
c.put("store/evil\nFAKE-LINE\x1b[31mred\x07", "x")
c.wait_events(1)
ok(len(c.events()) == 1, "a name with a newline and escape characters: still one log line", c.logbytes())
ok(c.logbytes() and not re.search(rb"[\x00-\x09\x0b-\x1f\x7f]", c.logbytes()), "no control characters in the log (names are escaped)", c.logbytes())
c.stop()
c = Case()
c.start()
c.put("store/" + "a" * 100, "x")
c.wait_events(1)
ok(b"a" * 40 in c.logbytes() and b"a" * 65 not in c.logbytes(), "a 100 character name is cut to 64 characters in the log", c.logbytes())
c.stop()
c = Case()
c.start()
c.put("store/.credentials.json", '{"tok": "SECRETTOKEN123 bad space"}')
c.wait_events(1)
ok(len(c.events()) == 1 and b"SECRETTOKEN123" not in c.logbytes() and "SECRETTOKEN123" not in c.output(),
   "a bad credentials file is reported without its content", (c.events(), c.output()))
c.stop()

# status: the last 20 events
c = Case()
c.start()
c.put("store/seed", "x")
for i in range(1, 22):
    c.put("store/evt%02d" % i, "x")
    time.sleep(0.06)
c.wait_events(22)
c.stop()
SBIN = os.path.join(c.d, "sbin")
os.makedirs(SBIN)
ENVS = {"PATH": SBIN + ":/usr/bin:/bin", "HOME": c.home, "XDG_RUNTIME_DIR": os.path.join(c.d, "run"), "LANG": "C"}
os.makedirs(ENVS["XDG_RUNTIME_DIR"])
UNIT_STATE = os.path.join(c.d, "unit-active")
with open(os.path.join(SBIN, "systemctl"), "w") as f:
    f.write('#!/bin/sh\ncase "$*" in *is-active*) [ -e "%s" ] && { echo active; exit 0; }; echo inactive; exit 3;; esac\nexit 0\n' % UNIT_STATE)
with open(os.path.join(SBIN, "podman"), "w") as f:
    f.write("#!/bin/sh\nexit 0\n")
for n in ("systemctl", "podman"):
    os.chmod(os.path.join(SBIN, n), 0o755)
open(UNIT_STATE, "w").close()
r = subprocess.run([SH, "auth-watch", "status"], env=ENVS, capture_output=True, text=True, cwd=c.d)
out = r.stdout + r.stderr
shown = [m.group(0) for l in out.splitlines() for m in [re.search(r"evt\d\d|seed", l)] if m]
ok(r.returncode == 0 and len(shown) == 20, "status prints the last 20 events (22 happened)", (r.returncode, shown, out))
ok(shown == ["evt%02d" % i for i in range(2, 22)], "the 21st event drops the oldest ones, order kept", shown)
ok(re.search(r"\bactive\b", out) is not None and not re.search(r"inactive|not active", out), "status says the unit is active", out)
os.unlink(UNIT_STATE)
r = subprocess.run([SH, "auth-watch", "status"], env=ENVS, capture_output=True, text=True, cwd=c.d)
ok(re.search(r"inactive|not active", r.stdout + r.stderr) is not None, "status says the unit is not active", r.stdout + r.stderr)

# ====================================================================================================
# (1) install.sh: the user unit
print("install")
IH = os.path.join(T, "inst-home")
IREPO = os.path.join(T, "inst-repo")
IBIN = os.path.join(T, "inst-bin")
ILOG = os.path.join(T, "inst-calls.log")
for d in (IH, IBIN):
    os.makedirs(d)
for tool in ("systemctl", "podman", "systemd-run"):
    with open(os.path.join(IBIN, tool), "w") as f:
        f.write('#!/bin/sh\necho "%s $*" >> "%s"\n' % (tool, ILOG))
        if tool == "podman":
            f.write('[ "$1 $2" = "volume exists" ] && exit 1\n')
    os.chmod(os.path.join(IBIN, tool), 0o755)
IENV = {"PATH": IBIN + ":/usr/bin:/bin", "HOME": IH, "XDG_RUNTIME_DIR": T, "LANG": "C", "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def irun(*cmd):
    r = subprocess.run(list(cmd), cwd=T, env=IENV, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


files = subprocess.run(["git", "-C", ROOT, "ls-files", "-z"], capture_output=True, check=True).stdout
subprocess.run(["rsync", "-a", "--from0", "--ignore-missing-args", "--files-from=-", ROOT + "/", IREPO + "/"], input=files, check=True)
irun("git", "init", "-q", IREPO)
irun("git", "-C", IREPO, "add", "-A")
irun("git", "-C", IREPO, "commit", "-q", "-m", "engine")
open(ILOG, "w").close()
rc, out = irun(os.path.join(IREPO, "install.sh"))
UNIT = os.path.join(IH, ".config", "systemd", "user", "agnt-snbx-auth-watch.service")
ok(rc == 0, "install.sh runs", out)
unit = open(UNIT).read() if os.path.isfile(UNIT) else ""
ok("Restart=on-failure" in unit, "the unit file agnt-snbx-auth-watch.service has Restart=on-failure", unit)
m = re.search(r"^ExecStart=(\S+)", unit, re.M)
ok(m is not None and m.group(1) == os.path.join(IH, ".agnt-snbx", "host", "auth-watch", "agnt-snbx-auth-watch")
   and os.access(m.group(1), os.X_OK), "ExecStart is the installed watcher (from the engine copy), executable", unit)
calls_text = open(ILOG).read()
ok(re.search(r"systemctl --user .*(enable|start).* agnt-snbx-auth-watch", calls_text) is not None
   and re.search(r"systemctl --user .*daemon-reload", calls_text) is not None,
   "install.sh reloads the user units and enables/starts the unit", calls_text)
open(ILOG, "w").close()
rc, out = irun(os.path.join(IREPO, "install.sh"), "--uninstall")
ok(rc == 0 and unit and not os.path.exists(UNIT), "uninstall removes the unit file", out)
calls_text = open(ILOG).read()
ok(re.search(r"systemctl --user .*(stop|disable).* agnt-snbx-auth-watch", calls_text) is not None,
   "uninstall stops/disables the unit", calls_text)

# ====================================================================================================
# (1)(5) up / task up refuse while the unit is not active; list marks frozen sandboxes
print("engine commands")
H = os.path.join(T, "eng-home")
EB = os.path.join(T, "eng-bin")
ER = os.path.join(T, "eng-run")
EL = os.path.join(T, "eng-podman.jsonl")
EU = os.path.join(T, "eng-unit-active")
for d in (H, EB, ER):
    os.makedirs(d)
with open(os.path.join(EB, "podman"), "w") as f:
    f.write('#!/usr/bin/python3 -I\nimport json, sys\na = sys.argv[1:]\nwith open(%r, "a") as f:\n    f.write(json.dumps(a) + "\\n")\n'
            'sys.exit(1 if a[:2] in (["container", "exists"], ["volume", "exists"]) else 0)\n' % EL)
with open(os.path.join(EB, "systemctl"), "w") as f:
    f.write('#!/bin/sh\ncase "$*" in *is-active*agnt-snbx-auth-watch*|*agnt-snbx-auth-watch*is-active*) [ -e "%s" ] && exit 0; exit 3;; '
            '*is-active*) exit 3;; esac\nexit 0\n' % EU)
with open(os.path.join(EB, "systemd-run"), "w") as f:
    f.write("#!/bin/sh\nexit 0\n")
with open(os.path.join(EB, "ip"), "w") as f:
    f.write("#!/bin/sh\necho '2: eth0    inet 192.0.2.7/24 brd 192.0.2.255 scope global eth0'\n")
for n in os.listdir(EB):
    os.chmod(os.path.join(EB, n), 0o755)
EENV = {"PATH": EB + ":/usr/bin:/bin", "HOME": H, "XDG_RUNTIME_DIR": ER, "LANG": "C", "GIT_CONFIG_GLOBAL": "/dev/null"}


def esh(*args):
    open(EL, "w").close()
    r = subprocess.run([SH, *args], env=EENV, capture_output=True, text=True, timeout=120)
    with open(EL) as f:
        cs = [json.loads(l) for l in f if l.strip()]
    return r.returncode, r.stdout + r.stderr, cs


def composed(cs):
    return [c for c in cs if c[:1] == ["compose"] and "up" in c]


SA, SB2, SC = (os.path.join(T, "esb", n) for n in ("alpha", "beta", "gamma"))
for p, n in ((SA, "alpha"), (SB2, "beta"), (SC, "gamma")):
    rc, out, _ = esh("new", p, "--name", n)
    ok(rc == 0, "new " + n, out)


def set_conf(sbx, key, value):
    p = os.path.join(sbx, "agnt-snbx.conf")
    with open(p) as f:
        lines = [l for l in f.read().splitlines() if not l.startswith(key + "=")]
    with open(p, "w") as f:
        f.write("\n".join(lines + [key + "=" + value]) + "\n")


set_conf(SB2, "AGENT", "opencode")
set_conf(SC, "CLAUDE_AUTH", "none")
rc, out, cs = esh("up", "-C", SA)
ok(rc != 0 and not composed(cs) and "auth-watch" in out, "up of a sandbox with the store refuses while the unit is not active (names the watcher)", (rc, out))
rc, out, cs = esh("task", "up")
ok(rc != 0 and not composed(cs) and "auth-watch" in out, "task up refuses while the unit is not active", (rc, out))
for p, what in ((SB2, "AGENT=opencode (no store)"), (SC, "CLAUDE_AUTH=none (no store)")):
    rc, out, cs = esh("up", "-C", p)
    ok(rc == 0 and composed(cs), "up of a sandbox with " + what + " does not need the watcher", (rc, out))
open(EU, "w").close()
rc, out, cs = esh("up", "-C", SA)
ok(rc == 0 and composed(cs), "up with the unit active goes on to compose up", (rc, out))
rc, out, cs = esh("task", "up")
ok(rc == 0 and composed(cs), "task up with the unit active goes on to compose up", (rc, out))
# list marks frozen sandboxes
FR = os.path.join(H, ".local", "state", "agnt-snbx", "frozen")
os.makedirs(FR)
open(os.path.join(FR, "alpha"), "w").close()
rc, out, _ = esh("list")
la = [l for l in out.splitlines() if l.startswith("alpha")]
lb = [l for l in out.splitlines() if l.startswith("beta")]
ok(rc == 0 and la and "frozen" in la[0].lower(), "list marks a frozen sandbox", out)
ok(rc == 0 and lb and "frozen" not in lb[0].lower() and la and "frozen" in la[0].lower(), "list does not mark a sandbox that is not frozen", out)

print("\n%d check(s) failed" % fails if fails else "\nall checks passed")
sys.exit(1 if fails else 0)
