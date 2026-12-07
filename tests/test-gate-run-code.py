#!/usr/bin/python3 -I
# Independent offline tests of the remaining work of G-20 (written from the row text "Left:",
# process rule N-15; docs/requirements/sudo-gate.md):
# Property: a program, or an option of an allowed program, that runs a command or loads code
# chosen by the caller is auto-denied (reason `exec-option` or the forbidden-name reason
# `interpreter`), so it never reaches the human. Examples from the row:
# (1) a forbidden name also matches with a version suffix: trailing `-N`, `N` or `-N.N...`
#     (digits) removed is compared too (lldb-23, gdb-16, perl5.40);
# (2) forbidden names added: lldb-server, ccache, watch, scan-build, apitrace, renderdoccmd;
# (3) options denied: mold --run/-run; ld, ld.bfd, ld.gold, ld.lld, mold -plugin/--plugin;
#     clang/clang++: the gcc rules plus -fplugin=, -fpass-plugin=, -Xclang -load / -plugin;
#     rsync -M/--remote-option; sort --compress-program; sed without --sandbox (the hint names
#     --sandbox); journalctl without --no-pager.
# Section "property:" holds cases not literally in (1)-(3) that follow from the property
# (host decides). Allowed look-alikes check that the rules do not deny the plain program.
# container/sudo/sudo_gate.py with a fake `sudo` module. No sudo, no container, no temp files.
# Usage: python3 -I tests/test-gate-run-code.py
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
    "sudo_gate_g20_left", os.path.join(ROOT, "container", "sudo", "sudo_gate.py"))
gate_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate_mod)

# A directory that does not exist: realpath(path) == path, so the name/option checks are reached.
# Allowed cases then stop at the root-owned path walk (missing file): we only assert they are
# not denied by name or as an exec option.
BIN = "/nonexistent-g20-left-test/bin"
BAD = ("exec-option", "interpreter")   # the two auto-deny reasons the row allows

failures = []
count = 0


def judge(prog, run_args, submit_args):
    """(reason code or None, message) of the gate's auto checks for `sudo BIN/prog args`."""
    cmd = f"{BIN}/{prog}"
    gate = gate_mod.SudoGate([], ["progname=sudo"], "1", ["cwd=/work"], [], 1,
                             ["sudo", cmd, *submit_args])
    ci = _sudo.options_as_dict([f"command={cmd}", "runas_uid=0", "runas_user=root"])
    try:
        gate._auto_checks(ci, [cmd, *run_args])
    except gate_mod.Reject as e:
        return e.code, str(e)
    except FileNotFoundError:
        return "path-walk", ""   # passed the name/option checks, stopped at the (missing) path walk
    return None, ""


def check(label, cond, detail):
    global count
    count += 1
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"  ({detail})"))
    if not cond:
        failures.append(label)


def deny(prog, *args, codes=BAD, tag=""):
    """Expect an auto-deny when args are in the run argv, in the submitted argv, and in both."""
    shown = " ".join([prog, *args])
    for place, ra, sa in (("run", list(args), []), ("submit", [], list(args)),
                          ("run+submit", list(args), list(args))):
        got, _ = judge(prog, ra, sa)
        check(f"{tag}deny [{place}] {shown}", got in codes, f"expect one of {codes}, got {got}")


def deny_name(prog, *args, tag=""):
    """A forbidden name: denied whatever the arguments, with the forbidden-name reason."""
    got, _ = judge(prog, list(args), list(args))
    check(f"{tag}deny name {' '.join([prog, *args])}", got == "interpreter",
          f"expect interpreter, got {got}")


def allow(prog, *args, tag=""):
    """Allowed look-alike: must not be denied by name or as an exec option."""
    shown = " ".join([prog, *args])
    got, _ = judge(prog, list(args), list(args))
    check(f"{tag}allow {shown}", got not in BAD, f"got {got}")


# ======================= (1) version suffix on forbidden names =======================
# Base names that are forbidden today (G-3 list, G-20 done part); the row's examples first.
for name in ("lldb-23", "gdb-16", "perl5.40",
             "gdb16", "gdb-16.2", "gdb-16.2.1",          # forms: N, -N.N, -N.N.N
             "lldb23", "lldb-23.1",
             "bash5", "bash-5", "bash-5.2",
             "zsh-5.9", "dash-0.5.12", "fish4",
             "vim9", "vim-9.1", "vi-9",
             "make-4.4", "make4",
             "git-2.47", "tmux-3", "tmux3.5", "screen-5.0",
             "strace-6.12", "valgrind-3.24", "busybox-1.37",
             "awk-5", "gawk-5.3", "m4-1.4", "find-4.10", "less-668", "env-9",
             "node22", "node-22.11"):
    deny_name(name)
deny_name("lldb-23", "-p", "1")
deny_name("gdb-16", "-batch", "-ex", "shell id")
# with a version suffix and the added names of (2): forbidden only after removal (still denied)
for name in ("lldb-server-23", "ccache-4", "ccache4.10", "watch-4", "scan-build-23",
             "apitrace-13", "renderdoccmd-1.35"):
    deny_name(name)
# the suffix rule must not make plain programs forbidden: stripped name is not forbidden
for name, args in (("bzip2", ("-d", "a.bz2")), ("lz4", ("-d", "a.lz4")),
                   ("mkfs.ext4", ("/dev/x",)), ("sha256sum", ("f",)),
                   ("tar-1.35", ("-tf", "a.tar")), ("screenshot-2", ("-h",)),
                   ("gzip-1.13", ("-d", "a.gz")),
                   ("xz-5", ("-d", "a.xz"))):
    allow(name, *args)

# ======================= (2) forbidden names added =======================
for name, args in (("lldb-server", ("gdbserver", ":1234", "--", "/bin/sh")),
                   ("lldb-server", ("platform", "--server", "--listen", "*:1234")),
                   ("lldb-server", ()),
                   ("ccache", ("sh", "-c", "id")),
                   ("ccache", ("gcc", "-c", "a.c")),
                   ("ccache", ("-s",)),
                   ("watch", ("-n", "1", "id")),
                   ("watch", ("id",)),
                   ("scan-build", ("make",)),
                   ("scan-build", ("sh", "-c", "id")),
                   ("apitrace", ("trace", "/bin/sh")),
                   ("renderdoccmd", ("capture", "/bin/sh"))):
    deny_name(name, *args)
# look-alikes that are not these names
for name in ("watchdog", "ccachex", "scan-builder", "apitracer",
             "lldb-servers", "renderdoc"):
    allow(name, "-h")

# ======================= (3) mold --run / -run =======================
for args in (("--run", "sh", "-c", "id"),
             ("-run", "sh", "-c", "id"),
             ("--run", "make"),
             ("-run", "make"),
             ("--run=sh",),                     # '=' form
             ("-run=sh",),
             ("-o", "a", "--run", "sh")):
    deny("mold", *args)
for args in (("-o", "a", "a.o"),
             ("-r", "-o", "b.o", "a.o"),          # -r: relocatable, not --run
             ("--version",),
             ("-o", "a", "a.o", "-lc")):
    allow("mold", *args)

# ======================= (3) linker -plugin / --plugin =======================
for L in ("ld", "ld.bfd", "ld.gold", "ld.lld", "mold"):
    for args in (("-plugin", "/work/p.so", "-o", "a", "a.o"),
                 ("--plugin", "/work/p.so", "-o", "a", "a.o"),
                 ("-plugin=/work/p.so", "-o", "a", "a.o"),
                 ("--plugin=/work/p.so", "-o", "a", "a.o"),
                 ("-o", "a", "a.o", "-plugin", "/work/p.so"),   # after operands
                 ("-o", "a", "a.o", "--plugin=/work/p.so")):
        deny(L, *args)
    for args in (("-o", "a", "a.o"),
                 ("-shared", "-o", "lib.so", "a.o"),
                 ("-o", "a", "a.o", "-L/usr/lib64", "-lc"),
                 ("--version",)):
        allow(L, *args)

# ======================= (3) clang / clang++: gcc rules + plugins =======================
for C in ("clang", "clang++"):
    for args in (# the gcc rules (G-20 done part)
                 ("-wrapper", "sh,-c,id", "a.c"),
                 ("-B/work/bin", "a.c"),
                 ("-B", "/work/bin", "a.c"),
                 ("--prefix=/work/bin", "a.c"),
                 ("-specs=/work/x.specs", "a.c"),
                 ("--specs=/work/x.specs", "a.c"),
                 ("@/work/opts", "a.c"),
                 ("a.c", "@opts"),
                 ("-Wl,-plugin,/work/p.so", "a.c"),
                 ("-Xlinker", "-plugin=/work/p.so", "a.c"),
                 # added for clang
                 ("-fplugin=/work/p.so", "a.c"),
                 ("-fpass-plugin=/work/p.so", "a.c"),
                 ("-c", "-O2", "-fplugin=/work/p.so", "a.c"),
                 ("a.c", "-fpass-plugin=/work/p.so"),
                 ("-Xclang", "-load", "-Xclang", "/work/p.so", "a.c"),
                 ("-Xclang", "-plugin", "-Xclang", "x", "a.c"),
                 ("-c", "a.c", "-Xclang", "-load", "-Xclang", "/work/p.so")):
        deny(C, *args)
    for args in (("-c", "a.c", "-o", "a.o"),
                 ("-Wall", "-O2", "-g", "a.c"),
                 ("-I/usr/include/x", "a.c"),
                 ("-fPIC", "-shared", "a.c", "-o", "lib.so"),
                 ("-Xclang", "-ast-dump", "-fsyntax-only", "a.c"),   # -Xclang without -load/-plugin
                 ("a.c", "-o", "user@host"),
                 ("--version",)):
        allow(C, *args)

# ======================= (3) rsync -M / --remote-option =======================
R = "rsync"
for args in (("-M", "--rsync-path=sh", "a", "h:b"),
             ("-M--rsync-path=sh", "a", "h:b"),       # value glued
             ("-aM", "--fake-super", "a", "h:b"),     # cluster, value next
             ("-avM--fake-super", "a", "h:b"),        # cluster, value glued
             ("--remote-option=--rsync-path=sh", "a", "h:b"),
             ("--remote-option", "--rsync-path=sh", "a", "h:b"),
             ("--remote-opt=--fake-super", "a", "h:b"),  # abbreviation
             ("a", "h:b", "-M", "--fake-super"),      # after operands
             ("a", "h:b", "--remote-option=x")):
    deny(R, *args)
for args in (("-a", "src/", "dst/"),
             ("-avz", "--delete", "src/", "dst/"),
             ("-am", "src/", "dst/"),                 # -m = prune empty dirs, not -M
             ("-a", "--", "-M", "dst/"),              # after `--`: a file named -M
             ("--version",)):
    allow(R, *args)

# ======================= (3) sort --compress-program =======================
for args in (("--compress-program=sh", "f"),
             ("--compress-program", "sh", "f"),
             ("-S", "1", "--compress-program=sh", "f"),
             ("f", "--compress-program=sh"),          # after operands
             ("--compress-prog=sh", "f"),             # abbreviation
             ("--compress-p", "sh", "f")):
    deny("sort", *args)
for args in (("f",),
             ("-u", "-o", "out", "f"),
             ("-n", "-k", "2", "f"),
             ("--", "--compress-program=sh"),         # after `--`: a file name
             ("--version",)):
    allow("sort", *args)

# ======================= (3) sed without --sandbox =======================
for args in (("s/a/b/", "f"),
             ("s/a/b/e", "f"),                        # `e` flag runs the pattern space
             ("-e", "1e id", "f"),                    # `e` command
             ("-n", "w /etc/x", "f"),                 # `w` writes a file
             ("-i", "s/a/b/", "/etc/x"),
             ("-f", "/work/script.sed", "f"),         # script from a dev-writable file
             ("--expression=1e id", "f"),
             ("-e", "--sandbox", "f"),                # --sandbox as the value of -e
             ("--", "--sandbox", "f"),                # after `--`: not an option
             ("-n", "p", "f", "--", "--sandbox")):
    deny("sed", *args)
for args in (("--sandbox", "s/a/b/", "f"),
             ("--sandbox", "-n", "p", "f"),
             ("-n", "--sandbox", "p", "f"),
             ("-i", "--sandbox", "s/a/b/", "/etc/x"),
             ("s/a/b/", "--sandbox", "f"),            # GNU sed permutes options
             ("--sandbox", "-e", "s/a/b/", "f")):
    allow("sed", *args)
# the hint names --sandbox
got, msg = judge("sed", ["-i", "s/a/b/", "/etc/x"], ["-i", "s/a/b/", "/etc/x"])
check("sed deny message names --sandbox", got in BAD and "--sandbox" in msg,
      f"got {got}: {msg!r}")

# ======================= (3) journalctl without --no-pager =======================
for args in ((),
             ("-u", "sshd"),
             ("-b", "-p", "err"),
             ("-xe",),
             ("--pager-end",),
             ("-e",),
             ("-u", "x", "--", "--no-pager")):          # after `--`: a match, not an option
    deny("journalctl", *args)
for args in (("--no-pager",),
             ("--no-pager", "-u", "sshd"),
             ("-u", "sshd", "--no-pager"),
             ("-b", "--no-pager", "-p", "err")):
    allow("journalctl", *args)

# ======================= property: cases that follow from the rule, not listed in (1)-(3) ===
P = "property: "
# versioned names of programs with option rules (the gate's own hint "use the real path"
# leads from clang to clang-23)
for C in ("clang-23", "clang++-23", "gcc-16", "g++-16"):
    deny(C, "-fplugin=/work/p.so", "a.c", tag=P)
    deny(C, "-B/work/bin", "a.c", tag=P)
deny("clang-23", "-Xclang", "-load", "-Xclang", "/work/p.so", "a.c", tag=P)
deny("ld.lld-23", "--plugin=/work/p.so", "-o", "a", "a.o", tag=P)
# option files that can carry a denied option
for L in ("ld", "ld.bfd", "ld.gold", "ld.lld", "mold"):
    deny(L, "@/work/opts", "-o", "a", "a.o", tag=P)
deny("ld.lld", "--load-pass-plugin=/work/p.so", "-o", "a", "a.o", tag=P)
# a linker chosen by the compiler driver that runs a command
deny("clang", "-fuse-ld=mold", "-Wl,--run,sh", "a.c", tag=P)
deny("gcc", "-fuse-ld=mold", "-Wl,--run,sh", "a.c", tag=P)

print(f"\n{count - len(failures)}/{count} passed")
if failures:
    print("FAILED:")
    for f in failures:
        print("  " + f)
sys.exit(1 if failures else 0)
