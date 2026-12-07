# sudo gate: sudo approval plugin (G-1..G-7, docs/requirements/sudo-gate.md).
# Loaded from /etc/sudo.conf. Runs as root (euid 0) inside sudo.
# Any error = deny (fail-closed).
import os
import re
import secrets
import shlex
import time

import sudo

GATE_OFF = "/etc/agnt-snbx/gate-off"  # mounted by the host only in MODE=normal (compose.normal.yaml)
REQ_DIR = "/run/sudo-gate/requests"   # rw: requests are written here (bind from host)
ANS_DIR = "/run/sudo-gate/answers"    # ro: the host daemon puts answers here
MAX_LEN = 1024                        # SUDO_GATE_MAX_LEN
MAX_CWD = 256
MAX_REASON = 500                      # SUDO_GATE_REASON: the agent's justification shown in the window
TIMEOUT = 1800                        # s, by CLOCK_BOOTTIME (keeps running while paused)
POLL = 0.2

# Shells/interpreters and wrappers (G-3). A name with '*' = prefix.
FORBIDDEN = (
    "sh bash zsh dash fish ksh mksh csh tcsh "
    "python* perl* ruby* node* lua* tclsh* wish* awk gawk mawk nawk m4 php* ld-* "
    "env nice ionice timeout stdbuf nohup setsid xargs chroot flock script chrt "
    "taskset unshare nsenter runuser su sudo sudoedit strace ltrace gdb lldb busybox "
    # run arbitrary files/commands or are interactive (= root shell):
    "make gmake cmake ninja meson npm* npx* pip* vi vim view less more man find "
    "perf valgrind git "
    # terminal multiplexers: `sudo tmux` = a root shell in a new window (G-20)
    "tmux screen "
    # run a command given as an argument or load code chosen by the caller (G-20)
    "lldb-server ccache watch scan-build apitrace renderdoccmd"
).split()

# G-20 (1): a trailing version (optional '-', then digits and dots starting with a digit:
# lldb-23, gcc16, perl5.40, clang-16.2.1) is removed and the base name is checked too.
_VERSION = re.compile(r"-?[0-9][0-9.]*$")


def _base_name(name):
    return _VERSION.sub("", name)


# --- G-20: programs that run another command through one of their options ----------------
# Checked on the arguments (run_argv[1:] and the submitted argv[2:]). Conservative: a form the
# program might read as the option is denied (abbreviated GNU long options, short-option clusters).
# Not a complete list either (G-3): the human is the last line.

def _long_hit(arg, names, single_dash=False, exact=()):
    """arg is a long option (--name or --name=value) naming one of names or an abbreviation of
    one (getopt_long/argp/popt accept any unambiguous prefix, so 2+ chars after `--` match; a
    deny of an ambiguous prefix is harmless). After a single dash (popt) 3+ chars: `-ev` is
    the cluster -e -v there, not a long option.
    exact: harmless options of the program that are also a prefix of a bad one (an exact
    match wins in getopt_long/argp)."""
    if arg.startswith("--"):
        body, least = arg[2:], 2
    elif single_dash and arg.startswith("-") and len(arg) > 2:
        body, least = arg[1:], 3     # popt (rpm) may take a long option after a single dash
    else:
        return None
    key = body.split("=", 1)[0].lower()
    if key in exact:
        return None
    for n in names:
        if key == n or (len(key) >= least and n.startswith(key)):
            return n
    return None


def _short_hit(arg, bad, takes_value):
    """Short-option cluster '-abc': a letter in bad before any letter that takes a value
    (the rest of the cluster is then that value)."""
    if not arg.startswith("-") or arg.startswith("--") or len(arg) < 2:
        return None
    for c in arg[1:]:
        if c in bad:
            return c
        if c in takes_value or not (c.isalnum() or c == "@"):
            return None      # the rest is a value; a non-letter is no option (getopt errors out)
    return None


def _options(args):
    """Arguments up to a bare `--` (after it everything is an operand)."""
    out = []
    for a in args:
        if a == "--":
            break
        out.append(a)
    return out


def _exec_rsync(args):
    # -e/--rsh COMMAND: the remote shell is run as root; --rsync-path PROG: the command run on
    # the remote side (a shell command line; local with a local or loopback "remote").
    opts = _options(args)
    for i, a in enumerate(opts):
        hit = _long_hit(a, ("rsh", "rsync-path", "remote-option"))
        if hit == "rsync-path":
            if "=" in a:
                value = a.split("=", 1)[1]
            else:
                value = opts[i + 1] if i + 1 < len(opts) else ""
            if value != "rsync":     # exactly the default (remote PATH lookup): harmless
                return "rsync --rsync-path"
        elif hit == "remote-option":
            return "rsync -M/--remote-option"
        elif hit:
            return "rsync -e/--rsh"
        else:
            c = _short_hit(a, "eM", "BfT@")
            if c:
                return "rsync -e/--rsh" if c == "e" else "rsync -M/--remote-option"
    return None


SSH_BAD_OPTS = ("proxycommand", "proxyusefdpass", "localcommand", "knownhostscommand",
                "pkcs11provider", "securitykeyprovider")
SSH_TAKES_VALUE = "bceilmopBDEFIJLOPQRSwW"   # from the ssh getopt string


def _ssh_bad_value(value):
    key = value.strip().replace("=", " ").replace("\t", " ").split(" ", 1)[0].lower()
    return key in SSH_BAD_OPTS


def _exec_ssh(args):
    # -o ProxyCommand=.. (any case; -oX, -o X, -o 'X Y', inside a cluster like -vo X)
    # ssh also parses options after the host, so all arguments are scanned.
    args = _options(args)
    for i, a in enumerate(args):
        if not a.startswith("-") or a.startswith("--"):
            continue
        cluster = a[1:]
        for j, c in enumerate(cluster):
            if c in SSH_TAKES_VALUE:
                value = cluster[j + 1:] or (args[i + 1] if i + 1 < len(args) else "")
                if c == "o" and _ssh_bad_value(value):
                    return "ssh -o " + value.strip().split("=", 1)[0].split(" ", 1)[0]
                if c == "I":
                    return "ssh -I (PKCS#11 library)"
                if c == "F":
                    return "ssh -F (config file: may hold ProxyCommand/LocalCommand)"
                break
    return None


LINKERS = ("ld", "ld.bfd", "ld.gold", "ld.lld", "lld", "mold", "gold")


def _exec_ld(args, name="ld"):
    # -plugin/--plugin X (and lld --load-pass-plugin etc.): a shared object loaded as root;
    # mold -run/--run CMD: runs CMD; @FILE: more options from a file. A linker has no `--`
    # end of options worth trusting here, so all arguments are scanned.
    for a in args:
        if a.startswith("@"):
            return name + " @file (options from a file)"
        if a.startswith("-") and "plugin" in a.lower():
            return name + " -plugin (linker plugin)"
        if _long_hit(a, ("run",), single_dash=True):
            return name + " --run (runs a command)"
    return None


def _exec_cc(args, clang=False):
    # -wrapper PROG: every compiler stage runs through PROG; -B DIR / -fplugin= / -specs= load
    # programs, plugins or specs (which can run commands); @FILE reads more options from a file.
    # --prefix DIR is an alias of -B; arguments passed to the linker (-Wl,..., -Xlinker X) get
    # the linker rules (-plugin, mold --run). clang: also -fpass-plugin=, -Xclang -load/-plugin,
    # --config FILE, a linker given by path (-fuse-ld=/path, --ld-path).
    linker_args = []
    for i, a in enumerate(args):
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if a in ("-wrapper", "--wrapper") or a.startswith(("-wrapper=", "--wrapper=")):
            return "gcc -wrapper"
        if a.startswith(("-B", "-fplugin", "-fpass-plugin", "-specs", "--specs")):
            return "gcc " + a.split("=", 1)[0][:14]
        if a.startswith("--prefix"):
            return "gcc --prefix"
        if a.startswith("@"):
            return "gcc @file (options from a file)"
        if a.startswith("-Wl,"):
            linker_args += a[4:].split(",")
        if a == "-Xlinker":
            linker_args.append(nxt)
        if a == "-Xclang" and nxt.lower().lstrip("-").startswith(("load", "plugin", "add-plugin")):
            return "clang -Xclang " + nxt
        if a.startswith(("--config", "--ld-path")) or \
                (a.startswith("-fuse-ld=") and "/" in a):
            return "clang " + a.split("=", 1)[0]
    hit = _exec_ld(linker_args, "linker")
    if hit:
        return "-Wl/-Xlinker: " + hit
    return None


RPM_BAD_LONG = ("eval", "pipe", "define", "macros", "rcfile", "load")


def _exec_rpm(args):
    # --eval/-E EXPR: macros expand %(shell) and %{lua:}; --define/-D, --macros, --rcfile and
    # --load can redefine macros rpm expands itself; --pipe CMD runs CMD through the shell.
    for a in _options(args):
        hit = _long_hit(a, RPM_BAD_LONG, single_dash=True)
        if hit:
            return "rpm --" + hit
        c = _short_hit(a, "ED", "")
        if c:
            return "rpm -" + c
    return None


TAR_BAD_LONG = ("to-command", "use-compress-program", "checkpoint-action", "info-script",
                "new-volume-script", "rsh-command", "rmt-command")
TAR_TAKES_VALUE = "bCfFgHIKLNTVX"


def _exec_tar(args):
    # --to-command, -I/--use-compress-program, --checkpoint-action=exec=, -F/--info-script,
    # --rsh-command/--rmt-command: all run a command.
    opts = _options(args)
    for i, a in enumerate(opts):
        hit = _long_hit(a, TAR_BAD_LONG, exact=("checkpoint",))
        if hit:
            return "tar --" + hit
        if i == 0 and a and not a.startswith("-"):
            # traditional form `tar xIf a.tar gzip`: the first argument is all option letters
            a = "-" + a
        c = _short_hit(a, "IF", TAR_TAKES_VALUE)
        if c:
            return "tar -" + c
    return None


def _exec_sort(args):
    # --compress-program PROG: sort runs PROG for its temporary files.
    for a in _options(args):
        if _long_hit(a, ("compress-program",)):
            return "sort --compress-program"
    return None


def _long_name(arg, names):
    """getopt_long: the option named by --arg (exact or an unambiguous prefix), else None."""
    key = arg[2:].split("=", 1)[0]
    if key in names:
        return key
    cand = [n for n in names if n.startswith(key)]
    return cand[0] if len(cand) == 1 and key else None


SED_LONG_VALUE = ("expression", "file", "line-length")
SED_LONG = SED_LONG_VALUE + ("in-place", "quiet", "silent", "debug", "posix", "regexp-extended",
                             "separate", "sandbox", "unbuffered", "null-data", "zero-terminated",
                             "follow-symlinks", "binary", "help", "version")


def _exec_sed(args):
    # GNU sed runs commands by `e` (command and s///e flag) and writes files by `w`/`r`... unless
    # --sandbox. Options are permuted (getopt_long), so they count anywhere before `--`.
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            break
        if a.startswith("--"):
            n = _long_name(a, SED_LONG)
            if n in ("sandbox", "help", "version"):
                return None
            if n in SED_LONG_VALUE and "=" not in a:
                i += 1
        elif a.startswith("-") and len(a) > 1:
            for j, c in enumerate(a[1:]):
                if c in "efl":
                    if j == len(a) - 2:
                        i += 1          # value is the next argument
                    break
                if c == "i":
                    break               # the rest is the backup suffix
    return "sed without --sandbox (a sed script can run commands by `e` and write files by `w`; " \
           "use sed --sandbox)"


JOURNALCTL_NOVALUE_SHORT = "hefalqmkrxN"
JOURNALCTL_NOVALUE_LONG = (
    "help", "version", "no-pager", "pager-end", "follow", "all", "full", "no-full", "quiet",
    "merge", "reverse", "this-boot", "dmesg", "system", "user", "list-boots", "list-catalog",
    "dump-catalog", "update-catalog", "catalog", "header", "disk-usage", "flush", "rotate",
    "sync", "relinquish-var", "smart-relinquish-var", "verify", "new-id128", "fields",
    "list-namespaces", "no-tail", "utc", "no-hostname", "show-cursor", "lines", "boot",
    "case-sensitive", "force", "setup-keys", "list-fields", "list-invocations")


def _exec_journalctl(args):
    # journalctl pipes its output to a pager (less: `!cmd` = a root shell) unless --no-pager.
    # An unknown long option without '=' is assumed to take the next argument (conservative).
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            break
        if a.startswith("--"):
            key = a[2:].split("=", 1)[0]
            if len(key) >= 4 and "no-pager".startswith(key):   # "no-p": unambiguous
                return None
            if "=" not in a and not any(n.startswith(key) for n in JOURNALCTL_NOVALUE_LONG):
                i += 1
        elif a.startswith("-") and len(a) > 1:
            for j, c in enumerate(a[1:]):
                if c in "nb":
                    break               # optional value, glued only
                if c not in JOURNALCTL_NOVALUE_SHORT:
                    if j == len(a) - 2:
                        i += 1
                    break
    return "journalctl without --no-pager (its pager runs commands)"


def _cc_name(name):
    return (name in ("cc", "c++", "gcc", "g++") or name.startswith(("gcc-", "g++-"))
            or name.endswith(("-gcc", "-g++", "-cc", "-c++")) or "-gcc-" in name or "-g++-" in name
            or _clang_name(name))


def _clang_name(name):
    return name in ("clang", "clang++", "clang-cpp", "clang-cl") or name.endswith(("-clang", "-clang++"))


def _exec_option(name, args):
    """None, or a short description of the option that runs another command (G-20)."""
    if name == "rsync":
        return _exec_rsync(args)
    if name == "ssh":
        return _exec_ssh(args)
    if _cc_name(name):
        return _exec_cc(args)
    if name in LINKERS:
        return _exec_ld(args, name)
    if name == "sort":
        return _exec_sort(args)
    if name == "sed":
        return _exec_sed(args)
    if name == "journalctl":
        return _exec_journalctl(args)
    if name == "rpm":
        return _exec_rpm(args)
    if name in ("tar", "gtar", "bsdtar"):
        return _exec_tar(args)
    return None


def _forbidden(name):
    for pat in FORBIDDEN:
        if pat.endswith("*") and name.startswith(pat[:-1]):
            return True
        if name == pat:
            return True
    return False


def _printable(s):
    return all(0x20 <= ord(c) <= 0x7E for c in s)


def _writable_by_nonroot(path):
    st = os.lstat(path)
    return st.st_uid != 0 or (st.st_mode & 0o022) != 0


def _clean(s):
    return "".join(c if _printable(c) else "?" for c in s)


def _gate_off():
    """MODE=normal: the host mounted the marker. A file the agent created does not count: only a
    mount point listed in /proc/self/mountinfo (mounting needs privileges dev does not have)."""
    try:
        with open("/proc/self/mountinfo", encoding="ascii", errors="replace") as f:
            return any(l.split()[4] == GATE_OFF for l in f if len(l.split()) > 4)
    except OSError:
        return False


def _chain(pid):
    """Parent chain 'exe[pid] < ...' from /proc/<pid>/exe (comm is set by the process itself).
    exe is read with the caller's euid (container root has no CAP_SYS_PTRACE)."""
    if pid <= 0:  # parent outside the container pid namespace: exec from the host
        return "exec-from-host"
    out = []
    euid = os.geteuid()
    try:
        os.seteuid(int(os.getuid()))
        for _ in range(8):
            try:
                exe = os.readlink(f"/proc/{pid}/exe")
                with open(f"/proc/{pid}/stat") as f:
                    stat = f.read()
                ppid = int(stat[stat.rindex(")") + 2:].split()[1])
            except (OSError, ValueError):
                out.append(f"?[{pid}]")
                break
            out.append(f"{_clean(exe)}[{pid}]")
            if ppid <= 1:
                break
            pid = ppid
    finally:
        os.seteuid(euid)
    return " < ".join(out)


def _write_excl(directory, name, text):
    """G-5: create under a random name with O_EXCL|O_NOFOLLOW, then rename."""
    tmp = os.path.join(directory, f".tmp-{secrets.token_hex(8)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    try:
        os.write(fd, text.encode("ascii"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.rename(tmp, os.path.join(directory, name))


def _record(fields):
    return "".join(f"{k}={v}\n" for k, v in fields)


class Reject(Exception):
    """code - ASCII reason code for .denied (gate files are ASCII only), msg - for the agent."""
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


class SudoGate(sudo.Plugin):
    def __init__(self, user_env, settings, version, user_info, plugin_options,
                 submit_optind, submit_argv, **kwargs):
        self.settings = sudo.options_as_dict(settings)
        self.user_info = sudo.options_as_dict(user_info)
        self.submit_optind = submit_optind
        self.submit_argv = tuple(submit_argv)
        # G-5: optional justification from the caller's environment (SUDO_GATE_REASON="..." sudo cmd);
        # env_reset keeps it away from the command itself.
        self.reason = ""
        for kv in user_env or ():
            if kv.startswith("SUDO_GATE_REASON="):
                self.reason = kv.partition("=")[2]

    def check(self, command_info, run_argv, run_env):
        try:
            if _gate_off():
                return 1                      # MODE=normal: no gate (user 2026-12-06)
            # P-6: in a container without the gate directories (agnt-snbx-task) the image's empty
            # mount points remain: deny at once instead of waiting for a timeout.
            if not (os.path.ismount(REQ_DIR) and os.path.ismount(ANS_DIR)):
                return self._reject("sudo is not available in this container (no gate connected)", "nogate")
            ci = sudo.options_as_dict(command_info)
            self._auto_checks(ci, run_argv)
            return self._ask_host(ci, run_argv)
        except Reject as e:
            self._denied_notice(e.code, run_argv)
            return self._reject(str(e), "rule")
        except BaseException as e:  # fail-closed
            return self._reject(f"internal gate error: {type(e).__name__}: {e}", "error")

    # --- G-3: auto-deny -------------------------------------------------
    def _auto_checks(self, ci, run_argv):
        argv = self.submit_argv
        cwd = self.user_info.get("cwd", "")
        if self.settings.get("progname") != "sudo" or os.path.basename(argv[0]) != "sudo" \
                or self.settings.get("sudoedit") == "true" or ci.get("sudoedit") == "true":
            raise Reject("not-plain-sudo", "only plain `sudo <command>` is allowed (sudoedit etc. are not allowed)")
        if not _printable(self.reason):
            raise Reject("reason-non-ascii", "SUDO_GATE_REASON contains non-printable/non-ASCII characters")
        if len(self.reason) > MAX_REASON:
            raise Reject("reason-too-long", f"SUDO_GATE_REASON longer than {MAX_REASON} characters")
        if not all(_printable(a) for a in argv) or not _printable(cwd):
            raise Reject("non-ascii", "command or cwd contains non-printable/non-ASCII characters")
        if len(" ".join(argv)) > MAX_LEN or len(shlex.join(run_argv)) > MAX_LEN:
            raise Reject("too-long", f"command longer than {MAX_LEN} bytes")
        if len(cwd) > MAX_CWD:
            raise Reject("cwd-too-long", f"cwd longer than {MAX_CWD} bytes")
        if self.submit_optind != 1 or len(argv) < 2 or argv[1].startswith("-"):
            raise Reject("sudo-options", "sudo options are not allowed")
        if "=" in argv[1]:
            raise Reject("env-assignment", "variable assignments in sudo are not allowed")
        if ci.get("runas_uid") != "0" or ci.get("runas_user") != "root":
            raise Reject("runas-not-root", "only running as root is allowed")
        command = ci.get("command", "")
        if not command.startswith("/"):
            raise Reject("no-command-path", "could not determine the command path")
        real = os.path.realpath(command)
        if real != command:
            # sudo executes command, not realpath: a symlink/`..` could be swapped after approval.
            raise Reject("symlink-path", f"use the real path to the command: {real}")
        names = {os.path.basename(command), os.path.basename(real),
                 os.path.basename(run_argv[0]) if run_argv else ""}
        names |= {_base_name(n) for n in names}    # G-20 (1): lldb-23 -> lldb, clang-23 -> clang
        for name in sorted(names):
            if _forbidden(name):
                raise Reject("interpreter", "shells, interpreters, wrappers and programs that run other "
                             f"commands or code are not allowed under sudo: {name}")
        # G-20: options that make the program run another command or load code (as root)
        for name in sorted(names):
            for args in (list(run_argv[1:]), list(argv[2:])):
                hit = _exec_option(name, args)
                if hit:
                    raise Reject("exec-option", "options that run another command or load code are not "
                                 f"allowed under sudo: {hit}")
        path = real
        while True:
            if _writable_by_nonroot(path):
                raise Reject("writable-path", f"{path} is not owned by root or is writable by non-root")
            if path == "/":
                break
            path = os.path.dirname(path)

    # --- G-5/G-6: request to the host and waiting -----------------------
    def _ask_host(self, ci, run_argv):
        nonce = secrets.token_hex(16)
        fields = [
            ("nonce", nonce),
            ("time", str(int(time.time()))),
            ("runas", ci.get("runas_user", "?")),
            ("command", ci.get("command", "?")),
            ("argv", shlex.join(run_argv)),
            ("cwd", self.user_info.get("cwd", "?")),
            ("chain", _chain(int(self.user_info.get("ppid", "0")))),
            ("reason", self.reason),
        ]
        _write_excl(REQ_DIR, f"{nonce}.req", _record(fields))
        sudo.log_info("sudo-gate: request sent to the human on the host, waiting for a decision "
                      "(the container will be paused meanwhile)...")
        answer_path = os.path.join(ANS_DIR, nonce)
        deadline = time.clock_gettime(time.CLOCK_BOOTTIME) + TIMEOUT
        try:
            while True:
                answer = self._read_answer(answer_path)       # answer first,
                if answer is not None:
                    break
                if time.clock_gettime(time.CLOCK_BOOTTIME) > deadline:  # then timeout
                    answer = "timeout"
                    break
                time.sleep(POLL)
        finally:
            try:
                os.unlink(os.path.join(REQ_DIR, f"{nonce}.req"))
            except OSError:
                pass
        if answer == "allow":
            return sudo.RC.ACCEPT
        if answer == "timeout":
            return self._reject("no answer from the human", "timeout")
        return self._reject("denied by the human" if answer == "deny" else f"not approved ({answer})", "human")

    @staticmethod
    def _read_answer(path):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        try:
            return os.read(fd, 16).decode("ascii", "replace").strip()
        finally:
            os.close(fd)

    # --- G-7: auto-deny notification ------------------------------------
    def _denied_notice(self, reason, run_argv):
        try:
            argv = shlex.join(run_argv) if run_argv else shlex.join(self.submit_argv)
            argv = _clean(argv)[:MAX_LEN]
            cwd = _clean(self.user_info.get("cwd", ""))
            nonce = secrets.token_hex(16)
            _write_excl(REQ_DIR, f"{nonce}.denied", _record([
                ("nonce", nonce), ("time", str(int(time.time()))),
                ("reason", reason), ("argv", argv), ("cwd", cwd[:MAX_CWD]),
            ]))
        except Exception:
            pass

    # G-7: what happened, not an order. The agent comes back to the user with its reasons ready.
    JUSTIFY = ("If root is really required for the task, return to the user with a justification: "
               "what needs root, why, and which ways without root were considered.")
    HINTS = {
        "human": "sudo-gate: the user declined root for this command. " + JUSTIFY,
        "timeout": "sudo-gate: the user did not answer in time. " + JUSTIFY,
        "rule": "sudo-gate: declined automatically by the gate rules; the user did not see this request. "
                "Only plain `sudo <program> [args]` reaches the user (a justification can be attached: "
                "SUDO_GATE_REASON=\"...\" sudo <program> [args]). " + JUSTIFY,
        "nogate": "sudo-gate: this container has no root by design. " + JUSTIFY,
        "error": "sudo-gate: gate error, not a decision of the user; the user should see the message above.",
    }

    @classmethod
    def _reject(cls, msg, kind):
        sudo.log_error(f"sudo-gate: denied: {msg}")
        sudo.log_error(cls.HINTS.get(kind, cls.HINTS["error"]))
        return sudo.RC.REJECT
