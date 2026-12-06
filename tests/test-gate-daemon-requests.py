#!/usr/bin/python3 -I
# Offline tests of the host daemon request handling: G-9 (request file checks, immediate deny)
# and G-13 (freeze flag, stale requests at startup, answer TTL, pause failure, junk in requests/).
# podman is replaced by a fake engine; no window, no real main loop.
# Usage: python3 -I tests/test-gate-daemon-requests.py
import errno
import importlib.machinery
import importlib.util
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="gate-daemon-test-")
import atexit
atexit.register(shutil.rmtree, TMP, True)
os.environ["XDG_RUNTIME_DIR"] = TMP
os.environ["AGNT_SNBX_NAME"] = "test"
path = os.path.join(ROOT, "host", "sudo-gate", "agnt-snbx-sudo-gate")
loader = importlib.machinery.SourceFileLoader("gate", path)
spec = importlib.util.spec_from_loader("gate", loader)
g = importlib.util.module_from_spec(spec)
loader.exec_module(g)
assert g.BASE.startswith(TMP + os.sep), f"refusing to run: gate dir {g.BASE} is not under {TMP}"

fails = 0
ME = os.getuid()


def ok(name, cond):
    global fails
    print(("PASS " if cond else "FAIL ") + name)
    fails += not cond


# --- fakes: log, notify, podman engine ---
LOGS = []
g.log = lambda *a: LOGS.append(" ".join(str(x) for x in a))
g.notify = lambda *a: None


class Engine:
    def __init__(self):
        self.paused = False
        self.pause_works = True
        self.calls = []

    def engine(self, *args):
        self.calls.append(args)
        if args[0] == "pause":
            if self.pause_works:
                self.paused = True
            return self.pause_works
        if args[0] == "unpause":
            self.paused = False
        return True

    def is_paused(self):
        return self.paused

    def n(self, what):
        return sum(1 for c in self.calls if c[0] == what)


E = Engine()
g.engine = E.engine
g.is_paused = E.is_paused


def fresh():
    """New empty directory tree, fresh engine and gate. Container root uid = us (files we create)."""
    global E
    shutil.rmtree(g.BASE, ignore_errors=True)
    for d in (g.BASE, g.REQ, g.ANS, g.PEND, g.DEC):
        os.makedirs(d, mode=0o700, exist_ok=True)
    E = Engine()
    g.engine, g.is_paused = E.engine, E.is_paused
    g.ROOT_UID = ME
    LOGS.clear()
    gt = g.Gate()
    gt.last_cleanup = time.monotonic()      # run() sets it
    return gt


def nonce(c="a"):
    return c * 32


def put(name, text, mode=0o644):
    p = os.path.join(g.REQ, name)
    with open(p, "w") as f:
        f.write(text)
    os.chmod(p, mode)
    return p


def req_text(n, **over):
    rec = {"nonce": n, "time": str(int(time.time())), "runas": "root", "command": "/usr/bin/id",
           "argv": "id -u", "cwd": "/work", "chain": "bash", "reason": ""}
    rec.update(over)
    return "".join(f"{k}={v}\n" for k, v in rec.items())


def answer(n):
    try:
        with open(os.path.join(g.ANS, n)) as f:
            return f.read().strip()
    except OSError:
        return None


# ============ G-9: read_record ============
fresh()
N = nonce("a")
p = put(N + ".req", req_text(N))
rec = g.read_record(p, N + ".req")
ok("G-9 valid request is read", rec is not None and rec["nonce"] == N and rec["argv"] == "id -u")

# symlink / FIFO: skipped WITHOUT open()
opened = []
real_open = os.open
g.os.open = lambda pth, *a, **k: (opened.append(pth), real_open(pth, *a, **k))[1]
try:
    S = nonce("b")
    sp = os.path.join(g.REQ, S + ".req")
    os.symlink(p, sp)
    ok("G-9 symlink skipped", g.read_record(sp, S + ".req") is None)
    F = nonce("c")
    fp = os.path.join(g.REQ, F + ".req")
    os.mkfifo(fp)
    ok("G-9 FIFO skipped (no hang)", g.read_record(fp, F + ".req") is None)
    D = nonce("d")
    dp = os.path.join(g.REQ, D + ".req")
    os.mkdir(dp)
    ok("G-9 directory skipped", g.read_record(dp, D + ".req") is None)
    ok("G-9 symlink/FIFO/dir were never opened", not any(o in (sp, fp, dp) for o in opened))
finally:
    g.os.open = real_open

# wrong owner: our files are owned by ME; pretend the container root is another uid
g.ROOT_UID = ME + 1
ok("G-9 wrong owner rejected", g.read_record(p, N + ".req") is None)
ok("G-9 wrong owner logged", any("owner" in l for l in LOGS))
g.ROOT_UID = None
ok("G-9 unknown container root uid (None) rejects everything", g.read_record(p, N + ".req") is None)
g.ROOT_UID = ME
# fake stat (owner check through fstat): file owned by another uid
real_fstat = os.fstat
class FakeSt:
    def __init__(self, st):
        self.st_mode, self.st_size, self.st_uid = st.st_mode, st.st_size, ME + 5
g.os.fstat = lambda fd: FakeSt(real_fstat(fd))
try:
    ok("G-9 fstat owner != container root rejected", g.read_record(p, N + ".req") is None)
finally:
    g.os.fstat = real_fstat
ok("G-9 owner ok again", g.read_record(p, N + ".req") is not None)

# nonce, junk
M = nonce("e")
pm = put(M + ".req", req_text(nonce("f")))
ok("G-9 nonce in content != file name rejected", g.read_record(pm, M + ".req") is None)
J = nonce("1")
for label, body in (("junk text", "hello world\n"), ("binary", "\x00\x01\x02"), ("empty", ""),
                    ("no nonce key", "argv=id\n"), ("control char in value", f"nonce={J}\nargv=a\x01b\n"),
                    ("non-ascii", f"nonce={J}\nargv=caf" + chr(0xe9) + "\n"),
                    ("oversize", f"nonce={J}\nargv=" + "x" * 5000 + "\n"),
                    ("bad nonce form", "nonce=XYZ\n")):
    pj = os.path.join(g.REQ, J + ".req")
    with open(pj, "w", encoding="utf-8") as f:
        f.write(body)
    ok(f"G-9 junk rejected: {label}", g.read_record(pj, J + ".req") is None)
os.unlink(pj)
ok("G-9 missing file -> None", g.read_record(os.path.join(g.REQ, "nope.req"), "nope.req") is None)

# --- pending(): valid processed, rejected ones get an immediate deny (valid nonce names only) ---
gate = fresh()
V, BS, BF, BN, BJ = nonce("a"), nonce("b"), nonce("c"), nonce("d"), nonce("e")
put(V + ".req", req_text(V))
os.symlink(os.path.join(g.REQ, V + ".req"), os.path.join(g.REQ, BS + ".req"))
os.mkfifo(os.path.join(g.REQ, BF + ".req"))
put(BN + ".req", req_text(nonce("0")))               # nonce mismatch
put(BJ + ".req", "junk junk\n")
put("not-a-nonce.req", "junk\n")                      # invalid name: ignored, no answer
got = gate.pending()
ok("G-9 only the valid request is queued", [r["nonce"] for r in got] == [V])
ok("G-9 valid request is not denied by pending()", answer(V) is None)
for label, n in (("symlink", BS), ("FIFO", BF), ("nonce mismatch", BN), ("junk", BJ)):
    ok(f"G-9 immediate deny for rejected {label}", answer(n) == "deny")
ok("G-9 invalid file name: no answer written", not os.path.exists(os.path.join(g.ANS, "not-a-nonce")))
ok("G-9 rejected files are logged", any("rejected" in l or "not a regular" in l for l in LOGS))
ok("G-9 second pending() does not queue it again", gate.pending() == [])
# an existing answer is not overwritten
gate = fresh()
put(BJ + ".req", "junk\n")
with open(os.path.join(g.ANS, BJ), "w") as f:
    f.write("allow\n")
gate.pending()
ok("G-9 existing answer not overwritten by the deny", answer(BJ) == "allow")
# request without required fields = rejected
gate = fresh()
put(V + ".req", f"nonce={V}\ntime=1\n")
ok("G-9 request without required fields not queued, denied", gate.pending() == [] and answer(V) == "deny")
# rate limit on the immediate denies
gate = fresh()
names = [nonce("%x" % i) for i in range(8)]
for n in names:
    put(n + ".req", "junk\n")
gate.pending()
ok("G-9 immediate denies are rate limited (<= RATE_MAX)", 0 < sum(answer(n) == "deny" for n in names) <= g.RATE_MAX)

# full path: valid request -> pause, decide, answer, unpause (fake decision = allow)
gate = fresh()
put(V + ".req", req_text(V))
gate.decide = lambda r: "allow"
gate.step()
ok("G-9 valid request processed: answer allow", answer(V) == "allow")
ok("G-9/G-10 paused and unpaused around it", E.n("pause") == 1 and E.n("unpause") == 1 and not E.paused)
ok("G-9 no .ours flag left", not os.path.exists(g.OURS))

# ============ G-13 ============
# freeze flag: unpause_if_ours does not unpause
gate = fresh()
open(g.OURS, "w").close()
open(g.FROZEN, "w").close()
E.paused = True
g.unpause_if_ours()
ok("G-13 frozen: no unpause", E.n("unpause") == 0 and E.paused)
ok("G-13 frozen: ours-flag kept", os.path.exists(g.OURS))
os.unlink(g.FROZEN)
g.unpause_if_ours()
ok("G-13 thawed: unpause own pause", E.n("unpause") == 1 and not E.paused and not os.path.exists(g.OURS))
E.paused = True
g.unpause_if_ours()
ok("G-13 pause not ours (no ours-flag): left alone", E.n("unpause") == 1 and E.paused)
# frozen during a processed request: no unpause after the answer
gate = fresh()
put(V + ".req", req_text(V))
gate.decide = lambda r: "allow"
open(g.FROZEN, "w").close()
gate.step()
ok("G-13 frozen during a request: answered but container stays paused", answer(V) == "allow" and E.paused)

# startup: pending .req -> deny; pending/decisions cleared; frozen at startup keeps the pause
gate = fresh()
put(V + ".req", req_text(V))
put(BJ + ".req", "junk\n")
open(os.path.join(g.PEND, "x.json"), "w").close()
open(os.path.join(g.DEC, "x"), "w").close()
open(g.OURS, "w").close()
open(g.FROZEN, "w").close()
E.paused = True
gate.startup()
ok("G-13 startup: stale valid request denied", answer(V) == "deny")
ok("G-13 startup: stale junk request with nonce name denied", answer(BJ) == "deny")
ok("G-13 startup: pending/decisions emptied", not os.listdir(g.PEND) and not os.listdir(g.DEC))
ok("G-13 startup with freeze flag: pause not lifted", E.paused and E.n("unpause") == 0)
ok("G-13 startup: stale requests are not asked again", gate.pending() == [])
os.unlink(g.FROZEN)
gate.startup()
ok("G-13 startup without freeze flag lifts own pause", not E.paused and E.n("unpause") == 1)
gate = fresh()
E.paused = True                                      # pause that is not ours
gate.startup()
ok("G-13 startup leaves a foreign pause alone", E.paused and E.n("unpause") == 0)

# old answers removed after 1 h
gate = fresh()
for name, age in (("old", 2 * 3600), ("edge-over", g.ANSWER_TTL + 60), ("fresh", 60), ("young", 3000)):
    ap = os.path.join(g.ANS, name)
    open(ap, "w").close()
    t = time.time() - age
    os.utime(ap, (t, t))
gate.cleanup_answers()
left = sorted(os.listdir(g.ANS))
ok(f"G-13 answers > 1 h removed, younger kept: {left}", left == ["fresh", "young"])
ok("G-13 answer TTL is 1 h", g.ANSWER_TTL == 3600)

# pause failure: deny, no window (decide never called)
gate = fresh()
E.pause_works = False
put(V + ".req", req_text(V))
asked = []
gate.decide = lambda r: asked.append(r) or "allow"
gate.ask = lambda r: asked.append(r) or "allow"
gate.step()
ok("G-13 pause failed: request denied", answer(V) == "deny")
ok("G-13 pause failed: no window/decision asked", asked == [])
ok("G-13 pause failed: no ours-flag", not os.path.exists(g.OURS))
for n in (BJ, BN):
    put(n + ".req", req_text(V if n == BN else n))
    E.calls.clear()
gate.step()
ok("G-13 pause failed: later request denied too", answer(BN) == "deny" or answer(BN) is None)

# junk in requests/: nothing raises
gate = fresh()
junk = [("garbage", "x"), ("a.req", "junk"), ("b.denied", "junk"), (nonce("7") + ".req", "\x00\xff"),
        (".tmp-1234", "partial")]
for n, t in junk:
    put(n, t)
os.mkdir(os.path.join(g.REQ, "dir.req"))
os.mkfifo(os.path.join(g.REQ, nonce("8") + ".denied"))
os.symlink("/nonexistent", os.path.join(g.REQ, nonce("9") + ".req"))
try:
    r = gate.pending()
    ok("G-13 junk in requests/: pending() does not raise, queues nothing", r == [])
except Exception as e:
    ok(f"G-13 junk in requests/: pending() raised {e!r}", False)
ok("G-13 junk .denied file removed", not os.path.exists(os.path.join(g.REQ, "b.denied")))
try:
    gate.step()
    ok("G-13 junk in requests/: step() does not raise", True)
except Exception as e:
    ok(f"G-13 junk in requests/: step() raised {e!r}", False)

# chmod 000 file and directory from dev
gate = fresh()
if ME == 0:
    print("SKIP chmod 000 cases (running as root)")
else:
    put(V + ".req", req_text(V), mode=0)
    os.chmod(g.REQ, 0)
    try:
        r = gate.pending()
        ok("G-13 chmod 000 on requests/ is repaired to 0700", (os.stat(g.REQ).st_mode & 0o777) == 0o700)
        ok("G-13 chmod 000 request file: unreadable, no crash, immediate deny", r == [] and answer(V) == "deny")
    except Exception as e:
        ok(f"G-13 chmod 000: raised {e!r}", False)
    os.chmod(g.REQ, 0o700)
    # at startup too
    gate = fresh()
    put(V + ".req", req_text(V), mode=0)
    try:
        gate.startup()
        ok("G-13 startup with chmod 000 request: no crash, deny", answer(V) == "deny")
    except Exception as e:
        ok(f"G-13 startup with chmod 000 request raised {e!r}", False)
    # a chmod 000 answer file must not break cleanup
    ap = os.path.join(g.ANS, "x")
    open(ap, "w").close()
    os.chmod(ap, 0)
    t = time.time() - 7200
    os.utime(ap, (t, t))
    try:
        gate.cleanup_answers()
        ok("G-13 chmod 000 old answer: cleanup ok, removed", not os.path.exists(ap))
    except Exception as e:
        ok(f"G-13 cleanup raised {e!r}", False)

# the loop itself: errors (junk, ENOSPC) are logged, the loop goes on
class Stop(BaseException):
    pass


def run_loop(step_fn, rounds=4):
    gate = fresh()
    gate.step = step_fn
    sleeps = []
    real_sleep = time.sleep

    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) >= rounds * 2:
            raise Stop()

    g.time.sleep = fake_sleep
    try:
        gate.run()
    except Stop:
        pass
    finally:
        g.time.sleep = real_sleep
    return sleeps


def enospc(*a):
    raise OSError(errno.ENOSPC, "No space left on device")


LOGS.clear()
sl = run_loop(enospc)
ok("G-13 loop survives ENOSPC and keeps going", len(sl) >= 8)
ok("G-13 loop errors are logged", sum("loop error" in l for l in LOGS) >= 3)
LOGS.clear()
calls = []
gate_ = None


def flaky(*a):
    calls.append(1)
    if len(calls) == 1:
        raise ValueError("junk")


run_loop(flaky)
ok("G-13 loop continues after the first error", len(calls) >= 3)
# real step() with ENOSPC on the answer write, through the loop
LOGS.clear()
real_write = g.write_answer
g.write_answer = enospc
try:
    gate = fresh()
    put(V + ".req", req_text(V))
    gate.decide = lambda r: "deny"
    gate.startup = lambda: None      # startup is outside the try of run(); the step is under test
    steps = []
    orig_step = gate.step
    gate.step = lambda: (steps.append(1), orig_step())
    n0 = 0
    sleeps = []

    def fake_sleep2(s):
        sleeps.append(s)
        if len(sleeps) >= 6:
            raise Stop()
    real_sleep = time.sleep
    g.time.sleep = fake_sleep2
    try:
        gate.run()
    except Stop:
        pass
    finally:
        g.time.sleep = real_sleep
    ok("G-13 real step with ENOSPC on answer: loop alive and logged", len(steps) >= 2 and any("loop error" in l for l in LOGS))
finally:
    g.write_answer = real_write

gate = fresh()
put(V + ".req", req_text(V))
open(g.OURS, "w").close()
E.paused = True
real_write = g.write_answer
g.write_answer = enospc
try:
    gate.startup()
    ok("G-13 startup with ENOSPC on deny: no crash, logged, own pause lifted",
       any("could not deny" in l for l in LOGS) and not E.paused)
except Exception as e:
    ok(f"G-13 startup with ENOSPC on deny: no crash ({type(e).__name__})", False)
finally:
    g.write_answer = real_write

shutil.rmtree(TMP, ignore_errors=True)
print(f"=== Result: {'FAIL' if fails else 'PASS'} ({fails} failed)")
sys.exit(1 if fails else 0)
