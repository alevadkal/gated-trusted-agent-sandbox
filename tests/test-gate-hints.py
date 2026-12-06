#!/usr/bin/python3 -I
# Offline tests of the sudo plugin deny hints and the .denied file (G-7, G-7b):
# - the timeout hint (no answer before the deadline) and the gate-error hint (exception in check())
#   are what the plugin prints to the agent, after the "denied: <msg>" line;
# - the .denied record: fields nonce, time, reason (ASCII code), argv, cwd; ASCII only;
# - HINTS in sudo_gate.py match the hint texts quoted in the G-7 row of
#   docs/requirements/sudo-gate.md (the row is parsed, read only).
# container/sudo/sudo_gate.py with a fake `sudo` module. No sudo, no container.
# Usage: python3 -I tests/test-gate-hints.py
# req: G-7b G-7 G-6
import importlib.util
import os
import re
import shlex
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# --- fake `sudo` module: only the names sudo_gate.py uses; log_error is captured ---
fake = types.ModuleType("sudo")
ERR = []


class _Plugin:
    pass


class _RC:
    ACCEPT, REJECT = "ACCEPT", "REJECT"


fake.Plugin = _Plugin
fake.RC = _RC
fake.options_as_dict = lambda opts: dict(o.partition("=")[::2] for o in (opts or ()))
fake.log_info = lambda *a: None
fake.log_error = lambda *a: ERR.append(" ".join(str(x) for x in a))
sys.modules["sudo"] = fake

path = os.path.join(ROOT, "container", "sudo", "sudo_gate.py")
spec = importlib.util.spec_from_file_location("sudo_gate_under_test", path)
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)

fails = 0


def ok(name, cond):
    global fails
    print(("PASS " if cond else "FAIL ") + name)
    fails += not cond


REAL_TRUE = os.path.realpath("/usr/bin/true")
CI = ["command=" + REAL_TRUE, "runas_uid=0", "runas_user=root"]


def make(argv=("sudo", REAL_TRUE), cwd="/work", reason="", optind=1):
    return g.SudoGate([f"SUDO_GATE_REASON={reason}"], ["progname=sudo"], "1", [f"cwd={cwd}"], [],
                      optind, list(argv))


def records(d, suffix):
    """{file name: (raw text, [(key, value)...])} for files in d ending with suffix."""
    out = {}
    for n in os.listdir(d):
        if n.endswith(suffix):
            raw = open(os.path.join(d, n), "rb").read()
            text = raw.decode("ascii", "replace")
            out[n] = (raw, [tuple(l.split("=", 1)) if "=" in l else (l, None) for l in text.split("\n")[:-1]])
    return out


saved = (g.REQ_DIR, g.ANS_DIR, g.time.sleep, g.time.clock_gettime, g._gate_off, g.os.path.ismount)


def restore():
    (g.REQ_DIR, g.ANS_DIR, g.time.sleep, g.time.clock_gettime, g._gate_off, g.os.path.ismount) = saved


rd_obj, ad_obj = tempfile.TemporaryDirectory(), tempfile.TemporaryDirectory()
RD, AD = rd_obj.name, ad_obj.name
g.REQ_DIR, g.ANS_DIR = RD, AD
g._gate_off = lambda: False
g.os.path.ismount = lambda p: True


def clear():
    for n in os.listdir(RD) + os.listdir(AD):
        for d in (RD, AD):
            if os.path.exists(os.path.join(d, n)):
                os.unlink(os.path.join(d, n))
    ERR.clear()


# --- timeout hint (G-6/G-7): no answer, the BOOTTIME clock passes the deadline ---
try:
    clear()
    clock = [1000.0]
    g.time.clock_gettime = lambda c: clock[0]

    def sleep_jump(_):
        clock[0] += g.TIMEOUT / 2 + 1       # two polls without an answer pass the deadline
    g.time.sleep = sleep_jump
    gate = make()
    rc = gate.check(CI, [REAL_TRUE], [])
    ok("timeout: check() -> REJECT", rc == "REJECT")
    ok(f"timeout: two lines on stderr ({len(ERR)})", len(ERR) == 2)
    ok("timeout: first line names no answer", ERR[:1] == ["sudo-gate: denied: no answer from the human"])
    ok("timeout: second line is HINTS['timeout']", ERR[1:2] == [g.SudoGate.HINTS["timeout"]])
    ok("timeout: hint says the user did not answer in time", "the user did not answer in time" in ERR[-1])
    ok("timeout: hint is not the human-deny or error hint",
       ERR[-1] not in (g.SudoGate.HINTS["human"], g.SudoGate.HINTS["error"]))
    ok("timeout: request removed, no .denied (not an auto-deny)", os.listdir(RD) == [])
    ok("timeout: waited until past TIMEOUT", clock[0] > 1000.0 + g.TIMEOUT)

    # answer first, then timeout: an answer present at the deadline still counts
    clear()
    clock[0] = 1000.0

    def sleep_answer(_):
        clock[0] += g.TIMEOUT * 2
        n = [x for x in os.listdir(RD) if x.endswith(".req")][0]
        open(os.path.join(AD, n[:-4]), "w").write("deny\n")
    g.time.sleep = sleep_answer
    rc = make().check(CI, [REAL_TRUE], [])
    ok("answer before timeout check: deny -> REJECT with the human hint, not timeout",
       rc == "REJECT" and ERR[-1:] == [g.SudoGate.HINTS["human"]])
finally:
    g.time.sleep, g.time.clock_gettime = saved[2], saved[3]

# --- gate-error hint: any unexpected exception in check() is fail-closed with the error hint ---
clear()
gate = make()
gate._auto_checks = lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))
rc = gate.check(CI, [REAL_TRUE], [])
ok("error: check() -> REJECT", rc == "REJECT")
ok(f"error: two lines on stderr ({len(ERR)})", len(ERR) == 2)
ok("error: first line names the exception",
   ERR[:1] == ["sudo-gate: denied: internal gate error: RuntimeError: boom"])
ok("error: second line is HINTS['error']", ERR[1:2] == [g.SudoGate.HINTS["error"]])
ok("error: hint says not a decision of the user", "gate error, not a decision of the user" in ERR[-1])
ok("error: no request and no .denied written", os.listdir(RD) == [])

clear()
gate = make()
gate._auto_checks = lambda *a: None
gate._ask_host = lambda *a: (_ for _ in ()).throw(OSError("disk full"))
ok("error: request write failure -> REJECT + error hint",
   gate.check(CI, [REAL_TRUE], []) == "REJECT" and ERR[-1:] == [g.SudoGate.HINTS["error"]])

clear()
ok("error: unknown kind falls back to the error hint",
   g.SudoGate._reject("x", "no-such-kind") == "REJECT" and ERR[-1:] == [g.SudoGate.HINTS["error"]])

# the other kinds, for completeness (G-7): each reject prints exactly its own hint
clear()
g.os.path.ismount = lambda p: False
ok("nogate: no gate mounts -> nogate hint",
   make().check(CI, [REAL_TRUE], []) == "REJECT" and ERR[-1:] == [g.SudoGate.HINTS["nogate"]])
g.os.path.ismount = lambda p: True

# --- rule deny: rule hint + .denied record format (G-7) ---
clear()
argv = ("sudo", "-s")
rc = make(argv=argv, cwd="/work/dir with space").check(CI, ["/bin/bash"], [])
ok("rule: sudo -s -> REJECT", rc == "REJECT")
ok("rule: first line names the rule", ERR[:1] == ["sudo-gate: denied: sudo options are not allowed"])
ok("rule: second line is HINTS['rule']", ERR[1:2] == [g.SudoGate.HINTS["rule"]])
recs = records(RD, ".denied")
ok(f"denied: exactly one .denied file and nothing else ({os.listdir(RD)})",
   len(recs) == 1 and len(os.listdir(RD)) == 1)
DENIED_KEYS = ["nonce", "time", "reason", "argv", "cwd"]
for name, (raw, kv) in recs.items():
    ok(f"denied: file name <32 hex>.denied ({name})", re.fullmatch(r"[0-9a-f]{32}\.denied", name) is not None)
    ok("denied: printable ASCII + LF only", all(0x20 <= b <= 0x7E or b == 0x0A for b in raw))
    ok("denied: one key=value per line, ends with LF", raw.endswith(b"\n") and all(v is not None for _, v in kv))
    keys = [k for k, _ in kv]
    ok(f"denied: fields are {DENIED_KEYS} in order (got {keys})", keys == DENIED_KEYS)
    rec = dict(kv)
    ok("denied: nonce equals file name", rec.get("nonce") == name[:-len(".denied")])
    ok("denied: time is integer epoch seconds", re.fullmatch(r"[0-9]+", rec.get("time", "")) is not None)
    ok(f"denied: reason is the ASCII rule code ({rec.get('reason')})", rec.get("reason") == "sudo-options")
    ok(f"denied: argv is the shell-quoted command ({rec.get('argv')})", rec.get("argv") == shlex.join(["/bin/bash"]))
    ok("denied: cwd as given", rec.get("cwd") == "/work/dir with space")
    mode = os.stat(os.path.join(RD, name)).st_mode & 0o7777
    ok(f"denied: mode 0644 ({oct(mode)})", mode == 0o644)

# non-ASCII and control characters in argv/cwd are replaced; lengths are capped; one line per field
clear()
bad_cwd = "/work/\x1b[31m\n" + chr(0xe9) + "x" * 400
bad_arg = "a\nreason=forged\n" + chr(0x441) + "y" * 2000
rc = make(argv=("sudo", REAL_TRUE, bad_arg), cwd=bad_cwd).check(CI, [REAL_TRUE, bad_arg], [])
recs = records(RD, ".denied")
ok("denied (dirty input): REJECT, one .denied", rc == "REJECT" and len(recs) == 1)
for name, (raw, kv) in recs.items():
    ok("denied (dirty input): printable ASCII + LF only", all(0x20 <= b <= 0x7E or b == 0x0A for b in raw))
    ok(f"denied (dirty input): still exactly {DENIED_KEYS} (no forged field)", [k for k, _ in kv] == DENIED_KEYS)
    rec = dict(kv)
    ok(f"denied (dirty input): reason code non-ascii ({rec.get('reason')})", rec.get("reason") == "non-ascii")
    ok(f"denied (dirty input): argv capped at MAX_LEN ({len(rec.get('argv', ''))})",
       0 < len(rec.get("argv", "")) <= g.MAX_LEN and "reason=forged" in rec.get("argv", ""))
    ok(f"denied (dirty input): cwd capped at MAX_CWD ({len(rec.get('cwd', ''))})",
       len(rec.get("cwd", "")) == g.MAX_CWD and rec["cwd"].startswith("/work/?[31m??"))

restore()
rd_obj.cleanup()
ad_obj.cleanup()

# --- HINTS match the texts quoted in the G-7 row of docs/requirements/sudo-gate.md (read only) ---
# Comparison rule: the plugin prefixes every hint with "sudo-gate: "; the requirement quotes the
# hint as one phrase, so case, "." vs ";" between clauses and the quote characters around the
# example (`"...")` vs `...`) are not compared; "..." in the requirement stands for any text.
req = open(os.path.join(ROOT, "docs", "requirements", "sudo-gate.md"), encoding="utf-8").read()
row = next((l for l in req.splitlines() if re.match(r"\|\s*\[.\]\s*\|\s*G-7\s*\|", l)), None)
ok("G-7 row found in sudo-gate.md", row is not None)
row = row or ""
LABELS = {"human deny": "human", "timeout": "timeout", "gate rule": "rule",
          "no gate (task container)": "nogate", "gate error": "error"}
doc = {}
for label, text in re.findall(r'(human deny|timeout|gate rule|no gate \(task container\)|gate error) -- "(.*?)"(?=[,;] |\. )',
                              row):
    doc[LABELS[label]] = text
m = re.search(r'each followed by "(.*?)";', row)
justify = m.group(1) if m else None
ok(f"G-7 row: all hint kinds quoted ({sorted(doc)})", set(doc) == set(LABELS.values()))
ok("G-7 row: the common follow-up sentence quoted", justify is not None)
ok(f"HINTS has exactly the kinds of the G-7 row ({sorted(g.SudoGate.HINTS)})",
   set(g.SudoGate.HINTS) == set(LABELS.values()))


def norm(s):
    s = s.lower().replace('"', "").replace("`", "")
    s = re.sub(r"\s*[.;]\s*", "; ", s)
    return re.sub(r"\s+", " ", s).strip("; ")


def pattern(doc_text):
    parts = [re.escape(norm(p)) for p in doc_text.split("...")]
    return "^" + ".*".join(parts) + "$"


for kind, text in sorted(doc.items()):
    hint = g.SudoGate.HINTS.get(kind, "")
    ok(f"HINTS[{kind}] starts with 'sudo-gate: '", hint.startswith("sudo-gate: "))
    body = hint[len("sudo-gate: "):]
    expect = text if kind == "error" else f"{text}. {justify}"
    if kind != "error":
        ok(f"HINTS[{kind}] ends with the follow-up sentence verbatim", justify is not None and body.endswith(" " + justify))
    else:
        ok("HINTS[error] has no follow-up sentence", justify is not None and justify not in body)
    got = re.match(pattern(expect), norm(body)) is not None
    ok(f"HINTS[{kind}] matches the G-7 text" + ("" if got else f"\n  req:  {norm(expect)}\n  code: {norm(body)}"), got)

print(f"=== Result: {'FAIL' if fails else 'PASS'} ({fails} failed)")
sys.exit(1 if fails else 0)
