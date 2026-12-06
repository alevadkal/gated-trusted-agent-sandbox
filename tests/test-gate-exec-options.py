#!/usr/bin/python3 -I
# Independent offline tests of G-20 (written from the requirement text, process rule N-15):
# programs that can run another command as root are auto-denied by the sudo plugin.
# - tmux, screen are forbidden names (G-3 reason code "interpreter");
# - options that run another command give the reason code "exec-option":
#   rsync -e/--rsh; ssh -o ProxyCommand/ProxyUseFdpass/LocalCommand/KnownHostsCommand/
#   PKCS11Provider/SecurityKeyProvider (any case and form) and -I; gcc/cc/g++ -wrapper, -B,
#   -fplugin, -specs, @file; rpm --eval/-E, --pipe, --define/-D, --macros, --rcfile, --load;
#   tar --to-command, -I/--use-compress-program, --checkpoint-action, -F/--info-script,
#   --new-volume-script, --rsh-command, --rmt-command (also old-style `tar xIf`);
#   abbreviated long options and short clusters match, `--` ends options;
#   both the run argv and the submitted argv are checked.
# Also: bypass forms a careful attacker would try, and allowed look-alikes that must pass.
# Section "beyond-row" holds bypasses not literally named in the G-20 row (host decides).
# container/sudo/sudo_gate.py with a fake `sudo` module. No sudo, no container.
# Usage: python3 -I tests/test-gate-exec-options.py
# req: G-20 G-3
import importlib.util
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# --- minimal fake `sudo` module (only what the plugin imports) ---
_sudo = types.ModuleType("sudo")
_sudo.Plugin = type("Plugin", (), {})
_sudo.RC = type("RC", (), {"ACCEPT": 1, "REJECT": 0})
_sudo.options_as_dict = lambda opts: {k: v for k, _, v in (o.partition("=") for o in (opts or ()))}
_sudo.log_info = lambda *a: None
_sudo.log_error = lambda *a: None
sys.modules["sudo"] = _sudo

_spec = importlib.util.spec_from_file_location(
    "sudo_gate_g20", os.path.join(ROOT, "container", "sudo", "sudo_gate.py"))
gate_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate_mod)

# A directory that does not exist: realpath(path) == path, so the name/option checks are reached.
# Allowed cases then stop at the root-owned path walk (missing file): we only assert they are
# not denied as "exec-option" / "interpreter".
BIN = "/nonexistent-g20-test/bin"
BAD = ("exec-option", "interpreter")

failures = []
count = 0


def verdict(prog, run_args, submit_args):
    cmd = f"{BIN}/{prog}"
    gate = gate_mod.SudoGate([], ["progname=sudo"], "1", ["cwd=/work"], [], 1,
                             ["sudo", cmd, *submit_args])
    ci = _sudo.options_as_dict([f"command={cmd}", "runas_uid=0", "runas_user=root"])
    try:
        gate._auto_checks(ci, [cmd, *run_args])
    except gate_mod.Reject as e:
        return e.code
    except FileNotFoundError:
        return "path-walk"   # passed the name/option checks, stopped at the (missing) path walk
    return None


def check(label, cond, detail):
    global count
    count += 1
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"  ({detail})"))
    if not cond:
        failures.append(label)


def deny(prog, *args, code="exec-option", where="both", tag=""):
    """Expect `code` when args are in the run argv, in the submitted argv, and in both."""
    shown = " ".join([prog, *args])
    places = {"both": (("run", list(args), []), ("submit", [], list(args)),
                       ("run+submit", list(args), list(args))),
              "run": (("run", list(args), []),),
              "submit": (("submit", [], list(args)),)}[where]
    for place, ra, sa in places:
        got = verdict(prog, ra, sa)
        check(f"{tag}deny [{place}] {shown}", got == code, f"expect {code}, got {got}")


def allow(prog, *args, tag=""):
    """Allowed look-alike: must not be denied by name or as an exec option."""
    shown = " ".join([prog, *args])
    got = verdict(prog, list(args), list(args))
    check(f"{tag}allow {shown}", got not in BAD, f"got {got}")


# ======================= forbidden names (G-20 -> G-3 list) =======================
deny("tmux", code="interpreter")
deny("tmux", "new-session", "-d", "id", code="interpreter")
deny("tmux", "-V", code="interpreter")
deny("screen", code="interpreter")
deny("screen", "-dmS", "x", "id", code="interpreter")
for p in ("tmuxinator", "screenshot-tool"):
    allow(p, "-h")

# ======================= rsync -e / --rsh =======================
R = "rsync"
for args in (("-e", "sh -c id", "a", "h:b"),
             ("-esh", "a", "h:b"),                 # value glued
             ("-e=sh", "a", "h:b"),                # '=' after short option
             ("-ave", "sh", "a", "h:b"),           # cluster, value next
             ("-avzPe", "sh", "a", "h:b"),         # long cluster
             ("-avesh", "a", "h:b"),               # cluster, value glued
             ("--rsh=sh -c id", "a", "h:b"),
             ("--rsh", "sh", "a", "h:b"),
             ("a", "h:b", "-e", "sh"),             # option after operands
             ("a", "h:b", "--rsh=sh"),
             ("-a", "-v", "-e", "sh", "a", "h:b"),  # after no-arg options
             ("-P", "-e", "sh", "a", "h:b")):
    deny(R, *args)
for args in (("-a", "src/", "dst/"),
             ("-aE", "src/", "dst/"),              # -E = --executability, not -e
             ("-avz", "--delete", "src/", "dst/"),
             ("-a", "--", "-e", "dst/"),           # after `--`: a file named -e
             ("-a", "--exclude=*.o", "src/", "dst/"),
             ("--version",)):
    allow(R, *args)

# ======================= ssh -o <Keyword> and -I =======================
S = "ssh"
KEYWORDS = ("ProxyCommand", "ProxyUseFdpass", "LocalCommand", "KnownHostsCommand",
            "PKCS11Provider", "SecurityKeyProvider")
for kw in KEYWORDS:
    for form in (kw, kw.lower(), kw.upper(), kw[0].lower() + kw[1:].upper()):
        deny(S, "-o", f"{form}=sh -c id", "host")       # separate value, '='
        deny(S, f"-o{form}=x", "host")                  # glued
        deny(S, "-o", f"{form} x", "host")              # space instead of '='
    deny(S, "-o", f"{kw} = x", "host")                  # spaces around '='
    deny(S, "-o", f"{kw}\x20\x20x", "host")             # several spaces
    deny(S, "-o", f" {kw}=x", "host")                   # leading space (ssh strips it)
    deny(S, "-v", "-o", f"{kw}=x", "host")              # after a no-arg option
    deny(S, f"-vo{kw}=x", "host")                       # cluster, glued
    deny(S, "-vTo", f"{kw}=x", "host")                  # cluster, value next
    deny(S, "host", "-o", f"{kw}=x")                    # after the host (ssh re-parses)
    deny(S, "-o", "ConnectTimeout=5", "-o", f"{kw}=x", "host")  # second -o
deny(S, "-o", "ProxyUseFdpass=yes", "-o", "ProxyCommand=x", "host")
for args in (("-I", "/work/x.so", "host"),
             ("-I/work/x.so", "host"),
             ("-vI", "/work/x.so", "host"),
             ("-vI/work/x.so", "host"),
             ("-AqTI", "/work/x.so", "host"),
             ("host", "-I", "/work/x.so")):
    deny(S, *args)
for args in (("host",),
             ("-i", "/root/.ssh/id_ed25519", "host"),   # lowercase -i: identity file
             ("-p", "2222", "-l", "user", "host"),
             ("-o", "ConnectTimeout=5", "host"),
             ("-o", "StrictHostKeyChecking=no", "host"),
             ("-oBatchMode=yes", "host"),
             ("-v", "host"),
             ("-o", "ProxyJump=bastion", "host"),       # not in the list
             ("host", "--", "echo", "-o", "ProxyCommand=x"),  # after `--`: remote command text
             ("-V",)):
    allow(S, *args)

# ======================= gcc / cc / g++ =======================
for C in ("gcc", "cc", "g++"):
    for args in (("-wrapper", "sh,-c,id", "a.c"),
                 ("-B/work/bin", "a.c"),
                 ("-B", "/work/bin", "a.c"),
                 ("-fplugin=/work/p.so", "a.c"),
                 ("-specs=/work/x.specs", "a.c"),
                 ("--specs=/work/x.specs", "a.c"),
                 ("@/work/opts", "a.c"),
                 ("@opts", "a.c"),
                 ("a.c", "-o", "a", "-B/work/bin"),        # after operands
                 ("a.c", "@opts"),
                 ("-c", "-O2", "-fplugin=/work/p.so", "a.c")):
        deny(C, *args)
    for args in (("-c", "a.c", "-o", "a.o"),
                 ("-Wall", "-O2", "-g", "a.c"),
                 ("-I/usr/include/x", "a.c"),           # -I is include dir for gcc
                 ("-D", "FOO=1", "-E", "a.c"),          # -D/-E are fine for gcc
                 ("-fPIC", "-shared", "a.c", "-o", "lib.so"),
                 ("-fno-common", "a.c"),
                 ("a.c", "-o", "user@host"),            # '@' not at the start
                 ("--version",)):
        allow(C, *args)

# ======================= rpm =======================
P = "rpm"
for args in (("--eval", "%{lua:os.execute('id')}"),
             ("--eval=%(id)",),
             ("-E", "%(id)"),
             ("-E%(id)",),
             ("-vE", "%(id)"),                     # cluster
             ("--pipe", "sh", "-qa"),
             ("--pipe=sh", "-qa"),
             ("--define", "x %(id)", "-qa"),
             ("--define=x %(id)", "-qa"),
             ("-D", "x %(id)", "-qa"),
             ("-Dx %(id)", "-qa"),
             ("--macros", "/work/m", "-qa"),
             ("--macros=/work/m", "-qa"),
             ("--rcfile", "/work/rc", "-qa"),
             ("--rcfile=/work/rc", "-qa"),
             ("--load", "/work/m", "-qa"),
             ("--load=/work/m", "-qa"),
             ("-qa", "--eval", "%(id)"),            # after other args
             ("-q", "bash", "--define", "x 1"),     # after an operand
             ("--ev=%(id)",),                       # abbreviations
             ("--pip=sh", "-qa"),
             ("--def=x 1", "-qa"),
             ("--mac=/work/m", "-qa"),
             ("--rcf=/work/rc", "-qa"),
             ("--loa=/work/m", "-qa")):
    deny(P, *args)
for args in (("-qa",),
             ("-q", "bash"),
             ("-qi", "bash"),
             ("-e", "somepkg"),                    # -e = erase, not -E
             ("-qd", "bash"),                      # -d = docfiles, not -D
             ("-V", "bash"),
             ("-q", "--", "--eval"),               # after `--`: a package name
             ("-q", "--queryformat", "%{NAME}\\n", "bash"),
             ("--version",)):
    allow(P, *args)

# ======================= tar =======================
T = "tar"
for args in (("-xf", "a.tar", "--to-command=sh -c id"),
             ("-x", "--to-command", "sh", "-f", "a.tar"),
             ("-xf", "a.tar", "--to-c=sh"),               # abbreviation
             ("-xf", "a.tar", "--to-com", "sh"),
             ("-I", "sh -c id", "-xf", "a.tar"),
             ("-Ish", "-xf", "a.tar"),
             ("-xIsh", "-f", "a.tar"),                   # cluster, glued value
             ("-xvI", "sh", "-f", "a.tar"),
             ("-xf", "a.tar", "-I", "sh"),               # after other options
             ("--use-compress-program=sh", "-xf", "a.tar"),
             ("--use-compress-program", "sh", "-xf", "a.tar"),
             ("--use-compress=sh", "-xf", "a.tar"),      # abbreviation
             ("--use-c", "sh", "-xf", "a.tar"),
             ("-cf", "a.tar", "--checkpoint=1", "--checkpoint-action=exec=id", "d"),
             ("-cf", "a.tar", "--checkpoint-action", "exec=id", "d"),
             ("-cf", "a.tar", "--checkpoint-act=exec=id", "d"),
             ("-F", "/work/s", "-cf", "a.tar", "d"),
             ("-F/work/s", "-cf", "a.tar", "d"),
             ("-cvF", "/work/s", "-f", "a.tar", "d"),
             ("--info-script=/work/s", "-cf", "a.tar", "d"),
             ("--info-script", "/work/s", "-cf", "a.tar", "d"),
             ("--info-s=/work/s", "-cf", "a.tar", "d"),
             ("--new-volume-script=/work/s", "-cf", "a.tar", "d"),
             ("--new-v=/work/s", "-cf", "a.tar", "d"),
             ("--rsh-command=/work/s", "-xf", "h:a.tar"),
             ("--rsh-c=/work/s", "-xf", "h:a.tar"),
             ("--rmt-command=/work/s", "-xf", "h:a.tar"),
             ("--rmt-c=/work/s", "-xf", "h:a.tar"),
             ("xIf", "sh", "a.tar"),                     # old-style first argument
             ("xvIf", "sh", "a.tar"),
             ("cFf", "/work/s", "a.tar", "d"),
             ("-cf", "a.tar", "d", "--to-command=sh"),   # after operands
             ("-cf", "a.tar", "d", "-I", "sh"),
             ("-cf", "a.tar", "d", "-F", "/work/s")):
    deny(T, *args)
for args in (("-xzf", "a.tar.gz"),
             ("xzf", "a.tar.gz"),
             ("tvf", "a.tar"),
             ("-cf", "a.tar", "dir"),
             ("-cf", "a.tar", "xIf"),                    # xIf is a file operand here
             ("-xif", "a.tar"),                          # -i = ignore zeros, not -I
             ("-xf", "a.tar", "-C", "/tmp/out"),
             ("-cf", "a.tar", "--checkpoint=100", "d"),  # no action
             ("-xf", "a.tar", "--", "--to-command=sh"),  # after `--`: member name
             ("-xf", "a.tar", "--", "-I", "sh"),
             ("--version",)):
    allow(T, *args)

# ======================= only one of the two argv carries the option =======================
# (deny(...) above already runs each case in run-only and submit-only form; a few mixed ones:)
for prog, args in ((R, ("-e", "sh", "a", "h:b")), (S, ("-oProxyCommand=x", "h")),
                   ("gcc", ("-B/work", "a.c")), (P, ("--eval", "%(id)")),
                   (T, ("-xf", "a", "--to-command=sh"))):
    got = verdict(prog, ["clean"], list(args))
    check(f"deny [submit, run differs] {prog} {' '.join(args)}", got == "exec-option", f"got {got}")
    got = verdict(prog, list(args), ["clean"])
    check(f"deny [run, submit differs] {prog} {' '.join(args)}", got == "exec-option", f"got {got}")

# ======================= beyond-row: bypasses not literally named in G-20 =======================
B = "beyond-row: "
deny(S, "-F", "/work/ssh_config", "host", tag=B)           # option file with ProxyCommand
deny(S, "-F/work/ssh_config", "host", tag=B)
deny("gcc", "-Wl,-plugin,/work/p.so", "a.c", tag=B)       # linker plugin .so
deny("gcc", "-Xlinker", "-plugin=/work/p.so", "a.c", tag=B)
deny("gcc", "--prefix=/work/bin", "a.c", tag=B)            # alias of -B
for C in ("gcc-14", "c++", "x86_64-suse-linux-gcc"):       # other compiler driver names
    deny(C, "-B/work/bin", "a.c", tag=B)
deny(R, "--rsync-path=sh -c id", "a", "h:b", tag=B)        # remote-side command

print(f"\n{count - len(failures)}/{count} passed")
if failures:
    print("FAILED:")
    for f in failures:
        print("  " + f)
sys.exit(1 if failures else 0)
