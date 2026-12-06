# sudo gate: sudo approval plugin (G-1..G-7, docs/requirements/sudo-gate.md).
# Loaded from /etc/sudo.conf. Runs as root (euid 0) inside sudo.
# Any error = deny (fail-closed).
import os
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
    "perf valgrind git"
).split()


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
        for name in {os.path.basename(command), os.path.basename(real),
                     os.path.basename(run_argv[0]) if run_argv else ""}:
            if _forbidden(name):
                raise Reject("interpreter", f"shells, interpreters and wrappers under sudo are not allowed: {name}")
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
