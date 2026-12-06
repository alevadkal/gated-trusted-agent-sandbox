#!/usr/bin/python3 -I
# Offline table test of the sudo plugin auto-deny rules (G-3) and _chain (G-2 part):
# container/sudo/sudo_gate.py with a fake `sudo` module. No sudo, no container.
# Usage: python3 -I tests/test-gate-plugin-rules.py
import importlib.util
import io
import os
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# --- fake `sudo` module: only the names sudo_gate.py uses ---
fake = types.ModuleType("sudo")


class _Plugin:
    pass


class _RC:
    ACCEPT, REJECT = "ACCEPT", "REJECT"


fake.Plugin = _Plugin
fake.RC = _RC
fake.options_as_dict = lambda opts: dict(o.partition("=")[::2] for o in (opts or ()))
fake.log_info = lambda *a: None
fake.log_error = lambda *a: None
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


def make(argv=("sudo", "/usr/bin/true"), cwd="/work", reason="", progname="sudo",
         optind=1, settings_extra=()):
    s = [f"progname={progname}", *settings_extra]
    return g.SudoGate([f"SUDO_GATE_REASON={reason}"] if reason is not None else [],
                      s, "1", [f"cwd={cwd}"], [], optind, list(argv))


def ci(command=REAL_TRUE, uid="0", user="root", extra=()):
    return fake.options_as_dict([f"command={command}", f"runas_uid={uid}", f"runas_user={user}", *extra])


def code(gate, cinfo, run_argv):
    """None if allowed by the rules, else the Reject code."""
    try:
        gate._auto_checks(cinfo, run_argv)
    except g.Reject as e:
        return e.code
    return None


def case(name, expect, gate=None, cinfo=None, run_argv=None):
    gate = gate or make()
    cinfo = cinfo or ci()
    run_argv = run_argv if run_argv is not None else [cinfo.get("command", "")]
    got = code(gate, cinfo, run_argv)
    ok(f"{name}: expect {expect}, got {got}", got == expect)


# --- allowed case ---
case("allowed: sudo /usr/bin/true", None)

# --- sudo options / not plain sudo ---
case("progname not sudo", "not-plain-sudo", make(progname="sudoedit"))
case("argv[0] not sudo", "not-plain-sudo", make(argv=("sudoedit", "/usr/bin/true")))
case("sudoedit setting", "not-plain-sudo", make(settings_extra=("sudoedit=true",)))
case("sudoedit in command_info", "not-plain-sudo", cinfo=ci(extra=("sudoedit=true",)))
for opt in ("-u", "-s", "-i", "-E", "-g", "--user"):
    case(f"option {opt} in argv[1]", "sudo-options", make(argv=("sudo", opt, "root", "/usr/bin/true")))
case("submit_optind != 1", "sudo-options", make(optind=2))
case("no command (argv len 1)", "sudo-options", make(argv=("sudo",)))
case("assignment in argv[1]", "env-assignment", make(argv=("sudo", "FOO=1", "/usr/bin/true")))
case("assignment later in argv is fine here", None, make(argv=("sudo", "/usr/bin/true", "a=b")))

# --- non-ASCII / non-printable ---
for label, bad in (("high byte", "caf" + chr(0xe9)), ("control char", "a\x01b"), ("newline", "a\nb"),
                   ("DEL", "a\x7fb"), ("tab", "a\tb")):
    case(f"{label} in argv", "non-ascii", make(argv=("sudo", "/usr/bin/true", bad)))
    case(f"{label} in cwd", "non-ascii", make(cwd="/work/" + bad))
    case(f"{label} in reason", "reason-non-ascii", make(reason=bad))

# --- length limits ---
case("argv joined = 1024 ok", None,
     make(argv=("sudo", "/usr/bin/true", "a" * (1024 - len("sudo /usr/bin/true "))))
     , run_argv=[REAL_TRUE])
case("argv joined = 1025", "too-long",
     make(argv=("sudo", "/usr/bin/true", "a" * (1025 - len("sudo /usr/bin/true ")))),
     run_argv=[REAL_TRUE])
# shlex.join inflates: 600 spaces in one arg -> quotes; joined by spaces is short
case("shlex.join form > 1024 (quotes inflate)", "too-long",
     make(argv=("sudo", "/usr/bin/true", "'" * 600)), run_argv=[REAL_TRUE, "'" * 600])
case("cwd 256 ok", None, make(cwd="/" + "c" * 255))
case("cwd 257", "cwd-too-long", make(cwd="/" + "c" * 256))
case("reason 500 ok", None, make(reason="r" * 500))
case("reason 501", "reason-too-long", make(reason="r" * 501))

# --- runas / command path ---
case("runas not root (uid)", "runas-not-root", cinfo=ci(uid="1000"))
case("runas not root (user)", "runas-not-root", cinfo=ci(user="dev"))
case("relative command", "no-command-path", cinfo=ci(command="true"), run_argv=["true"])
case("empty command", "no-command-path", cinfo=ci(command=""), run_argv=[])
for label, cmd in (("dotdot", "/usr/bin/../bin/true"), ("double slash", "/usr//bin/true")):
    case(f"realpath mismatch: {label}", "symlink-path", cinfo=ci(command=cmd), run_argv=[cmd])
with tempfile.TemporaryDirectory(prefix="gate-rules-") as td:
    real = os.path.join(td, "real")
    open(real, "w").close()
    link = os.path.join(td, "link")
    os.symlink(real, link)
    case("realpath mismatch: symlink", "symlink-path", cinfo=ci(command=link), run_argv=[link])

# --- forbidden names: every one the code lists, plus wildcard samples ---
# /nonexistent-gate-test/<name> has realpath == itself, the name check comes before the path walk.
names = [p for p in g.FORBIDDEN if not p.endswith("*")]
wild = {"python*": ["python", "python3", "python3.12"], "perl*": ["perl", "perl5.38"],
        "ruby*": ["ruby", "ruby3.2"], "node*": ["node", "nodejs"], "lua*": ["lua", "lua5.4"],
        "tclsh*": ["tclsh", "tclsh8.6"], "wish*": ["wish", "wish8.6"], "php*": ["php", "php8"],
        "ld-*": ["ld-linux-x86-64.so.2"], "npm*": ["npm"], "npx*": ["npx"], "pip*": ["pip", "pip3"]}
ok("FORBIDDEN wildcards all covered by this table",
   {p for p in g.FORBIDDEN if p.endswith("*")} == set(wild))
for n in names + [x for v in wild.values() for x in v]:
    cmd = f"/nonexistent-gate-test/{n}"
    case(f"forbidden name {n}", "interpreter", cinfo=ci(command=cmd), run_argv=[cmd])
for p in ("make", "find", "git", "vim", "su", "sudo", "env", "bash", "awk", "xargs", "busybox",
          "timeout", "chroot", "nsenter", "less", "perf", "valgrind", "cmake", "meson", "ninja"):
    ok(f"table lists {p}", p in g.FORBIDDEN or any(f.endswith("*") and p.startswith(f[:-1]) for f in g.FORBIDDEN))
# the name is also taken from run_argv[0]
case("forbidden via run_argv[0]", "interpreter", cinfo=ci(command="/nonexistent-gate-test/ok"),
     run_argv=["/nonexistent-gate-test/bash"])
# lookalikes are not forbidden by name (they fail later on the path walk, not as interpreter)
for n in ("shx", "mypython", "bashful", "envx", "sshd"):
    cmd = f"/nonexistent-gate-test/{n}"
    try:
        got = code(make(), ci(command=cmd), [cmd])
    except FileNotFoundError:
        got = "path-walk"      # reached the ancestor walk = passed the name check
    ok(f"not forbidden by name: {n} (got {got})", got != "interpreter")

# req: G-20
# --- G-20: root shells and options that run another command ---
def g20(name, *args, via="both"):
    """Reject code for `sudo /nonexistent-gate-test/<name> args`, or "path-walk" when the
    name and option rules passed (the ancestor walk then fails on the missing dir).
    via: put the args in run_argv, in the submitted argv, or both (the plugin checks both)."""
    cmd = f"/nonexistent-gate-test/{name}"
    sub = ("sudo", cmd) + (args if via in ("both", "submit") else ())
    run = [cmd] + (list(args) if via in ("both", "run") else [])
    try:
        return code(make(argv=sub), ci(command=cmd), run)
    except FileNotFoundError:
        return "path-walk"


for name, args in (("tmux", ()), ("tmux", ("new-session",)), ("tmux", ("-V",)), ("screen", ())):
    got = g20(name, *args)
    ok(f"G-20 denied: {name} {' '.join(args)} (got {got})", got == "interpreter")

DENY = [
    ("rsync", ("-e", "sh -c id", "a", "b")),
    ("rsync", ("-essh", "a", "h:b")),
    ("rsync", ("-ae", "ssh", "a", "h:b")),
    ("rsync", ("-avze", "ssh", "a", "h:b")),
    ("rsync", ("--rsh=ssh", "a", "h:b")),
    ("rsync", ("--rsh", "ssh", "a", "h:b")),
    ("rsync", ("-a", "--rsh=ssh", "a", "h:b")),
    ("ssh", ("-o", "ProxyCommand=sh -c id", "h")),
    ("ssh", ("-oProxyCommand=sh", "h")),
    ("ssh", ("-oproxycommand=sh", "h")),
    ("ssh", ("-o", "PROXYCOMMAND sh", "h")),
    ("ssh", ("-o", " ProxyCommand=sh", "h")),
    ("ssh", ("-o", "ProxyUseFdpass=yes", "h")),
    ("ssh", ("-oProxyUseFdpass yes", "h")),
    ("ssh", ("-o", "LocalCommand=id", "-o", "PermitLocalCommand=yes", "h")),
    ("ssh", ("-olocalcommand=id", "h")),
    ("ssh", ("-vo", "ProxyCommand=sh", "h")),
    ("ssh", ("-vvoProxyCommand=sh", "h")),
    ("ssh", ("h", "-o", "ProxyCommand=sh")),
    ("ssh", ("-o", "KnownHostsCommand=id", "h")),
    ("ssh", ("-o", "PKCS11Provider=/tmp/x.so", "h")),
    ("ssh", ("-I", "/tmp/x.so", "h")),
    ("gcc", ("-wrapper", "sh,-c,id", "x.c")),
    ("cc", ("-wrapper", "sh", "x.c")),
    ("g++", ("-wrapper", "sh", "x.cc")),
    ("c++", ("-wrapper", "sh", "x.cc")),
    ("gcc-13", ("-wrapper", "sh", "x.c")),
    ("x86_64-suse-linux-gcc", ("-wrapper", "sh", "x.c")),
    ("gcc", ("--wrapper=sh", "x.c")),
    ("gcc", ("-B/work/evil", "x.c")),
    ("gcc", ("-fplugin=/work/p.so", "x.c")),
    ("gcc", ("-specs=/work/s", "x.c")),
    ("gcc", ("@/work/opts",)),
    ("rpm", ("--eval", "%(id)")),
    ("rpm", ("--eval=%(id)",)),
    ("rpm", ("-E", "%(id)")),
    ("rpm", ("-E%(id)",)),
    ("rpm", ("-vE", "%(id)")),
    ("rpm", ("--eva", "%(id)")),
    ("rpm", ("-eval", "%(id)")),
    ("rpm", ("-qa", "--pipe", "sh")),
    ("rpm", ("--define", "_dbpath %(id)", "-qa")),
    ("rpm", ("-D", "_dbpath %(id)", "-qa")),
    ("rpm", ("--macros=/work/m", "-qa")),
    ("tar", ("-xf", "x.tar", "--to-command=sh")),
    ("tar", ("-xf", "x.tar", "--to-command", "sh")),
    ("tar", ("-xf", "x.tar", "--to-com=sh")),
    ("tar", ("--use-compress-program=sh", "-xf", "x.tar")),
    ("tar", ("--use-compress-program", "sh", "-xf", "x.tar")),
    ("tar", ("--use-comp=sh", "-xf", "x.tar")),
    ("tar", ("-I", "sh", "-xf", "x.tar")),
    ("tar", ("-Ish", "-xf", "x.tar")),
    ("tar", ("-xIsh", "-f", "x.tar")),
    ("tar", ("xIf", "sh", "x.tar")),
    ("tar", ("-cf", "x.tar", "--checkpoint=1", "--checkpoint-action=exec=sh", "d")),
    ("tar", ("-cf", "x.tar", "--checkpoint-action", "exec=sh", "d")),
    ("tar", ("-xf", "x.tar", "-F", "sh")),
    ("tar", ("-xf", "x.tar", "--info-script=sh")),
    ("tar", ("-xf", "x.tar", "--rsh-command=sh")),
    ("tar", ("-xf", "x.tar", "--rmt-command=sh")),
]
for name, args in DENY:
    for via in ("both", "run", "submit"):
        got = g20(name, *args, via=via)
        ok(f"G-20 denied ({via}): {name} {' '.join(args)} (got {got})", got == "exec-option")

ALLOW = [
    ("rsync", ("-a", "a", "b")),
    ("rsync", ("-avz", "--delete", "a/", "b/")),
    ("rsync", ("-a", "--exclude", "*.e", "a", "b")),
    ("rsync", ("-a", "--rsync-path=rsync", "a", "b")),
    ("rsync", ("-a", "-f", "- e", "a", "b")),          # filter value contains 'e'
    ("rsync", ("-afe", "a", "b")),                     # 'e' is the value of -f
    ("rsync", ("-a", "--", "-e", "b")),                # after -- an operand
    ("ssh", ("h",)),
    ("ssh", ("-p", "2222", "h", "uptime")),
    ("ssh", ("-o", "StrictHostKeyChecking=no", "h")),
    ("ssh", ("-oBatchMode=yes", "h")),
    ("ssh", ("-o", "ProxyJump=j", "h")),
    ("ssh", ("-i", "/root/.ssh/id", "h")),
    ("ssh", ("-lProxyCommand", "h")),                  # a user name, not -o
    ("gcc", ("-O2", "-o", "x", "x.c")),
    ("gcc", ("-Wall", "-c", "x.c")),
    ("cc", ("-v",)),
    ("g++", ("-std=c++17", "x.cc")),
    ("rpm", ("-qa",)),
    ("rpm", ("-q", "--qf", "%{NAME}\\n", "bash")),
    ("rpm", ("-ivh", "/var/cache/x.rpm")),
    ("rpm", ("-e", "pkg")),
    ("rpm", ("-Uvh", "--nodeps", "x.rpm")),
    ("rpm", ("--rebuilddb",)),
    ("tar", ("-xf", "x.tar")),
    ("tar", ("xf", "x.tar")),
    ("tar", ("-czf", "x.tgz", "d")),
    ("tar", ("-xzf", "x.tgz", "-C", "/opt")),
    ("tar", ("-cf", "x.tar", "--checkpoint=10", "d")),
    ("tar", ("-xf", "x.tar", "--to-stdout")),
    ("tar", ("-xfIF.tar",)),                           # 'I', 'F' are in the -f value
    ("tar", ("-xf", "x.tar", "--", "-I")),
    ("tmuxinator", ()),                                # not tmux
    ("rsyncd", ("-e", "x")),                           # option rules only for the named programs
    ("gccgo-wrapperless", ("-wrapper", "x")),
]
for name, args in ALLOW:
    got = g20(name, *args)
    ok(f"G-20 allowed look-alike: {name} {' '.join(args)} (got {got})", got == "path-walk")

# --- owner / writable ancestors ---
me = os.getuid()
with tempfile.TemporaryDirectory(prefix="gate-rules-") as td:
    f = os.path.join(td, "tool")
    open(f, "w").close()
    os.chmod(f, 0o755)
    f = os.path.realpath(f)
    if me != 0:
        case("binary owned by non-root", "writable-path", cinfo=ci(command=f), run_argv=[f])
        ok("_writable_by_nonroot: non-root owned file", g._writable_by_nonroot(f))
    else:
        print("SKIP non-root owner cases (tests run as root)")
ok("_writable_by_nonroot: /usr/bin/true is root-owned, not writable", not g._writable_by_nonroot(REAL_TRUE))
# writable ancestor of a root-owned binary: fake lstat result for /usr/bin only
orig = g._writable_by_nonroot
for bad in ("/usr/bin", "/usr", "/"):
    g._writable_by_nonroot = lambda p, bad=bad: True if p == bad else orig(p)
    case(f"writable ancestor {bad}", "writable-path")
g._writable_by_nonroot = orig
# real group/other-writable bit on an ancestor (temp dir with mode 0777 is also non-root owned)
with tempfile.TemporaryDirectory(prefix="gate-rules-") as td:
    os.chmod(td, 0o777)
    ok("_writable_by_nonroot: 0777 dir", g._writable_by_nonroot(td))
    ok("_writable_by_nonroot: 0755 mine is non-root-owned" if me else "_writable_by_nonroot: root 0777",
       g._writable_by_nonroot(td))
# fake lstat for the bit check: root-owned but group-writable
real_lstat = os.lstat
class St:
    st_uid = 0
    st_mode = 0o40775
g.os.lstat = lambda p: St()
try:
    ok("group-writable root-owned dir is writable-by-nonroot", g._writable_by_nonroot("/x"))
    St.st_mode = 0o40755
    ok("root-owned 0755 is not", not g._writable_by_nonroot("/x"))
    St.st_mode = 0o40757
    ok("other-writable root-owned dir is", g._writable_by_nonroot("/x"))
finally:
    g.os.lstat = real_lstat

# --- check(): a rule reject goes to REJECT (no host request), fail-closed on errors ---
# _gate_off() reads the real /proc/self/mountinfo: in a normal-mode sandbox the marker is mounted
# and check() would accept before the rules run. Stub it so the result does not depend on where
# the test runs; the gate-off path itself is tested below.
real_gate_off = g._gate_off
real_ismount = os.path.ismount
g._gate_off = lambda: False
gate = make(argv=("sudo", "-s"))
g.os.path.ismount = lambda p: True
g._denied_notice = lambda *a: None
gate._denied_notice = lambda *a: None
ok("check(): rule reject -> REJECT", gate.check(["command=/bin/sh", "runas_uid=0", "runas_user=root"], ["/bin/sh"], []) == "REJECT")
gate2 = make()
gate2._auto_checks = lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))
ok("check(): internal error -> REJECT (fail-closed)", gate2.check([], [], []) == "REJECT")
g.os.path.ismount = lambda p: False
ok("check(): no gate mounts -> REJECT", make().check([], [], []) == "REJECT")

# --- check(): MODE=normal (gate-off marker mounted) accepts without a host request ---
asked = []
g._gate_off = lambda: True
for argv in (("sudo", "/usr/bin/true"), ("sudo", "-s")):     # even a rule-violating command
    gate = make(argv=argv)
    gate._ask_host = lambda *a: asked.append(a) or "ASKED"
    gate._auto_checks = lambda *a: asked.append(a)
    ok(f"check(): gate off -> accept (1), argv {argv[1]}",
       gate.check(["command=/usr/bin/true", "runas_uid=0", "runas_user=root"], [REAL_TRUE], []) == 1)
ok("check(): gate off -> no rules, no host request", asked == [])
g._gate_off = lambda: False
g.os.path.ismount = lambda p: False
gate = make()
gate._ask_host = lambda *a: asked.append(a) or "ASKED"
ok("check(): gate on, no gate mounts -> REJECT", gate.check([], [], []) == "REJECT")
ok("check(): gate on, no gate mounts -> no host request", asked == [])
g.os.path.ismount = real_ismount

# --- _gate_off(): only a mount point equal to GATE_OFF in mountinfo field 5 counts ---
g._gate_off = real_gate_off
def with_mountinfo(text):
    def fake_open(*a, **k):
        if text is None:
            raise OSError("no mountinfo")
        return io.StringIO(text)
    g.open = fake_open
    try:
        return g._gate_off()
    finally:
        del g.open
line = "1 2 0:1 / {mp} rw - tmpfs tmpfs rw\n"
ok("_gate_off: marker mounted -> True", with_mountinfo(line.format(mp="/") + line.format(mp=g.GATE_OFF)))
ok("_gate_off: marker not mounted -> False", not with_mountinfo(line.format(mp="/")))
ok("_gate_off: marker as root (field 4) only -> False",
   not with_mountinfo(f"1 2 0:1 {g.GATE_OFF} /x rw - tmpfs tmpfs rw\n"))
ok("_gate_off: short lines ignored", not with_mountinfo("1 2 3\n\n"))
ok("_gate_off: unreadable mountinfo -> False", not with_mountinfo(None))

# --- _chain (G-2) ---
ok("_chain pid<=0 -> exec-from-host", g._chain(0) == "exec-from-host" and g._chain(-1) == "exec-from-host")
ch = g._chain(os.getpid())
ok(f"_chain own pid has exe[pid]: {ch[:60]}", f"[{os.getpid()}]" in ch and ch.split("[")[0].startswith("/"))
ok("_chain nonexistent pid -> ?[pid]", g._chain(4194303) == "?[4194303]")
ok("_clean replaces non-printable", g._clean("a\x1b[b" + chr(0xe9)) == "a?[b?")

# --- _write_excl (G-5): O_EXCL|O_NOFOLLOW temp file + rename; mode/content ---
import re
real_token_hex = g.secrets.token_hex
real_write_excl = g._write_excl
with tempfile.TemporaryDirectory() as d:
    g._write_excl(d, "x.req", "a=1\nb=2\n")
    st = os.stat(os.path.join(d, "x.req"))
    ok("_write_excl: content as given", open(os.path.join(d, "x.req")).read() == "a=1\nb=2\n")
    ok(f"_write_excl: regular file, mode 0644 (got {oct(st.st_mode & 0o7777)})",
       (st.st_mode & 0o7777) == 0o644 and os.path.isfile(os.path.join(d, "x.req")))
    ok("_write_excl: no temp file left", os.listdir(d) == ["x.req"])
    # existing temp name (forced collision): error, existing file untouched
    g.secrets.token_hex = lambda n: "00" * n
    victim = os.path.join(d, ".tmp-" + "00" * 8)
    open(victim, "w").write("keep")
    try:
        g._write_excl(d, "y.req", "new")
        err = None
    except FileExistsError as e:
        err = e
    ok("_write_excl: existing temp file -> FileExistsError", err is not None)
    ok("_write_excl: existing file not overwritten", open(victim).read() == "keep")
    ok("_write_excl: no final file after failure", not os.path.exists(os.path.join(d, "y.req")))
    os.unlink(victim)
    # symlink at the temp name: not followed
    target = os.path.join(d, "target")
    open(target, "w").write("secret")
    os.symlink(target, victim)
    try:
        g._write_excl(d, "z.req", "new")
        err = None
    except OSError as e:
        err = e
    ok("_write_excl: symlink at temp name -> error", err is not None)
    ok("_write_excl: symlink target not written", open(target).read() == "secret")
    ok("_write_excl: no final file after symlink", not os.path.exists(os.path.join(d, "z.req")))
    g.secrets.token_hex = real_token_hex
    # symlink at the FINAL name: rename replaces the link itself, never writes through it
    os.symlink(target, os.path.join(d, "w.req"))
    g._write_excl(d, "w.req", "new")
    ok("_write_excl: final-name symlink replaced, not followed",
       not os.path.islink(os.path.join(d, "w.req")) and open(target).read() == "secret"
       and open(os.path.join(d, "w.req")).read() == "new")
    try:
        g._write_excl(os.path.join(d, "nodir"), "q.req", "x")
        err = None
    except OSError as e:
        err = e
    ok("_write_excl: missing directory -> OSError", err is not None)

# --- _ask_host / _denied_notice: nonce 32 hex, file name = nonce, fail-closed ---
real_req, real_ans, real_sleep = g.REQ_DIR, g.ANS_DIR, g.time.sleep
with tempfile.TemporaryDirectory() as rd, tempfile.TemporaryDirectory() as ad:
    g.REQ_DIR, g.ANS_DIR = rd, ad
    seen = {}

    def fake_sleep(_):
        names = os.listdir(rd)
        seen["names"] = names
        seen["text"] = open(os.path.join(rd, names[0])).read()
        seen["mode"] = os.stat(os.path.join(rd, names[0])).st_mode & 0o7777
        open(os.path.join(ad, names[0][:-4]), "w").write("allow\n")
    g.time.sleep = fake_sleep
    gate = make(argv=("sudo", "/usr/bin/true"), reason="why")
    rc = gate._ask_host(ci(), [REAL_TRUE])
    ok("_ask_host: allow answer -> ACCEPT", rc == "ACCEPT")
    names = seen.get("names", [])
    m = re.fullmatch(r"([0-9a-f]{32})\.req", names[0]) if len(names) == 1 else None
    ok(f"_ask_host: one request file <32 hex>.req ({names})", m is not None)
    nonce = m.group(1) if m else None
    rec = dict(l.split("=", 1) for l in seen.get("text", "").splitlines())
    ok("_ask_host: nonce field equals file name", rec.get("nonce") == nonce)
    ok("_ask_host: record has command/argv/cwd/reason",
       rec.get("command") == REAL_TRUE and rec.get("argv") == REAL_TRUE
       and rec.get("cwd") == "/work" and rec.get("reason") == "why")
    ok("_ask_host: request file mode 0644", seen.get("mode") == 0o644)
    ok("_ask_host: request removed after answer", os.listdir(rd) == [])
    n = {real_token_hex(16) for _ in range(50)}
    ok("token_hex(16): 32 hex chars, unique", len(n) == 50 and all(re.fullmatch(r"[0-9a-f]{32}", x) for x in n))

    gate._denied_notice("rule-x", ["/bin/sh"])
    dn = os.listdir(rd)
    md = re.fullmatch(r"([0-9a-f]{32})\.denied", dn[0]) if len(dn) == 1 else None
    ok(f"_denied_notice: one <32 hex>.denied file ({dn})", md is not None)
    if md:
        rec = dict(l.split("=", 1) for l in open(os.path.join(rd, dn[0])).read().splitlines())
        ok("_denied_notice: nonce field equals file name, reason kept",
           rec.get("nonce") == md.group(1) and rec.get("reason") == "rule-x")

    # fail-closed: request write failure inside check() -> REJECT, no waiting for an answer
    for f in os.listdir(rd):
        os.unlink(os.path.join(rd, f))
    g.time.sleep = lambda _: (_ for _ in ()).throw(AssertionError("must not wait"))
    g._gate_off = lambda: False
    g.os.path.ismount = lambda p: True
    gate = make()
    gate._auto_checks = lambda *a: None
    g._write_excl = lambda *a: (_ for _ in ()).throw(OSError("disk full"))
    ok("check(): request write failure -> REJECT (fail-closed)",
       gate.check(["command=/usr/bin/true", "runas_uid=0", "runas_user=root"], [REAL_TRUE], []) == "REJECT")
    ok("check(): write failure leaves no request file", os.listdir(rd) == [])
    # real failure: request dir missing
    g._write_excl = real_write_excl
    g.REQ_DIR = os.path.join(rd, "missing")
    ok("check(): request dir missing -> REJECT (fail-closed)",
       gate.check(["command=/usr/bin/true", "runas_uid=0", "runas_user=root"], [REAL_TRUE], []) == "REJECT")
g.REQ_DIR, g.ANS_DIR, g.time.sleep = real_req, real_ans, real_sleep
g._write_excl = real_write_excl
g.os.path.ismount = real_ismount
g._gate_off = real_gate_off

print(f"=== Result: {'FAIL' if fails else 'PASS'} ({fails} failed)")
sys.exit(1 if fails else 0)
