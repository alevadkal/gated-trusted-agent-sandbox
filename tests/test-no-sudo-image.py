#!/usr/bin/python3 -I
# Independent offline tests of G-0a "No sudo in the images" (written from the row text,
# process rule N-15; docs/requirements/sudo-gate.md). No image build, no podman, no sudo:
# - recipes (container/Dockerfile*): no sudo package, no gate plugin, sudo.conf or sudoers;
#   a `sudo` replacement is COPYed into a PATH directory of agnt-snbx-base (the task image,
#   and the base of the dev image); its source in container/ is run here as `sudo`:
#   one line that names no root command (G-0d: no `agnt-snbx root`, no `root -- CMD`) and
#   says to ask the user, who adds the package to the image recipe; exit non-zero, nothing asked (stdin stays open: a read would hang);
# - container/harden.sh with stub commands and its share dir moved into a temp dir:
#   it strips setuid/setgid from everything (sudo, sudoedit, su, pkexec, doas included),
#   the build fails if any setuid file or file capability is left; since N-4 (2026-12-09)
#   it writes no reference files (setuid.txt, reference.sha256) and hashes nothing;
# - `check` (container/check-sandbox.sh as dev in both profiles) verifies both clauses: run
#   differentially with stub commands, a correct `sudo` replacement gives no failure that a
#   wrong one (works, exits 0, other text, asks) does not give too, and every wrong one gives
#   one more failure;
# - container/check-root.sh (N-4) has exactly two checks, run with stub commands: no
#   setuid/setgid file in the image, no file capability; no reference, no hashes, no volume
#   scan, no list of sudo parts. Failures the environment causes (the machine running this
#   test may have sudo) are the same in every run and do not count.
# The compose side of N-4 (security_opt no-new-privileges) is tests/test-no-new-privileges.py.
# Assumption for the code (row: "any path in PATH"): the replacement is a file in container/
# installed by COPY/ADD to <PATH dir>/sudo in Dockerfile.base.
# Usage: python3 -I tests/test-no-sudo-image.py
# req: G-0a G-0d
import atexit
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile

# G-0d: a root command offered to the reader (agnt-snbx root, agnt-snbx task root, root -- CMD)
ROOT_CMD = re.compile(r"(?:agnt-snbx|sandbox\.sh)(?:\s+task)?\s+root\b|(?<![\w-])root\s+--(?:\s|$)")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONT = os.path.join(ROOT, "container")
TOP = tempfile.mkdtemp(prefix="g0a-test-")
atexit.register(shutil.rmtree, TOP, True)
PATH_DIRS = ("/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin")
RUNNERS = ("sudo", "sudoedit", "su", "pkexec", "doas")
SUDO_PARTS = ("/etc/sudoers", "/etc/sudo.conf", "sudo_gate.py", "pam.d/sudo",
              "/usr/bin/sudo", "sudoers.so", "python_plugin.so")
REAL_TIMEOUT = shutil.which("timeout") or "/usr/bin/timeout"
SYS_PATH = "/usr/local/bin:/usr/bin:/bin"

fails = 0


def check(name, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + ("" if cond or not detail else "  [" + detail + "]"))
    fails += not cond


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


# ---------------------------------------------------------------- recipes
def instructions(path):
    """Dockerfile instructions: continuation lines joined, comment lines dropped."""
    out, cur = [], ""
    for line in read(path).splitlines():
        s = line.strip()
        if s.startswith("#") or not s:
            continue
        if s.endswith("\\"):
            cur += s[:-1] + " "
            continue
        out.append(cur + s)
        cur = ""
    if cur:
        out.append(cur)
    return out


def copies(instrs):
    """(sources, dest, flags) of every COPY/ADD."""
    res = []
    for ins in instrs:
        t = ins.split()
        if t[0].upper() not in ("COPY", "ADD"):
            continue
        args = t[1:]
        flags = [a for a in args if a.startswith("--")]
        rest = [a for a in args if not a.startswith("--")]
        if len(rest) >= 2:
            res.append((rest[:-1], rest[-1], flags))
    return res


def installed_packages(instrs):
    pk = []
    for ins in instrs:
        if not ins.upper().startswith("RUN"):
            continue
        for part in re.split(r"&&|;|\|\|", ins):
            t = part.split()
            for i, w in enumerate(t):
                if w in ("install", "in") and any(x.endswith("zypper") for x in t[:i]):
                    pk += [x for x in t[i + 1:] if not x.startswith("-")]
                    break
    return pk


DOCKERFILES = sorted(f for f in os.listdir(CONT) if f.startswith("Dockerfile"))
check("recipes: container/Dockerfile and Dockerfile.base exist",
      {"Dockerfile", "Dockerfile.base"} <= set(DOCKERFILES))
ALL = {f: instructions(os.path.join(CONT, f)) for f in DOCKERFILES}

for f, ins in ALL.items():
    pk = installed_packages(ins)
    bad = [p for p in pk if re.fullmatch(r"sudo(-.*)?|doas|opendoas|polkit|pkexec", p)]
    check(f"{f}: no sudo/doas/polkit package installed", not bad, " ".join(bad))
    cp = copies(ins)
    srcs = [s for c in cp for s in c[0]]
    bad = [s for s in srcs if s.rstrip("/") == "sudo" or s.startswith("sudo/")
           or os.path.basename(s.rstrip("/")) in ("sudoers", "sudo.conf", "sudo_gate.py")]
    check(f"{f}: no sudoers, sudo.conf or gate plugin copied in", not bad, " ".join(bad))
    dests = [c[1] for c in cp]
    bad = [d for d in dests if d.startswith(("/etc/sudo", "/usr/lib/pam.d/sudo", "/etc/pam.d/sudo"))
           or d.endswith("sudo_gate.py")]
    check(f"{f}: nothing installed as sudoers, sudo.conf, sudo PAM or gate plugin", not bad, " ".join(bad))
    text = " ".join(ins)
    check(f"{f}: no visudo (no sudoers to check)", "visudo" not in text)

# the replacement: COPY/ADD <file> <PATH dir>/sudo in Dockerfile.base (task image = base,
# dev image is FROM it); the dev recipe must not replace it again with something else.
stub = None
for srcs, dest, flags in copies(ALL.get("Dockerfile.base", [])):
    d = dest.rstrip("/")
    if os.path.basename(d) == "sudo" and os.path.dirname(d) in PATH_DIRS and len(srcs) == 1:
        stub = (srcs[0], d, flags)
check("Dockerfile.base: a `sudo` replacement is copied into a PATH directory", stub is not None)
for srcs, dest, flags in copies(ALL.get("Dockerfile", [])):
    d = dest.rstrip("/")
    check("Dockerfile (dev): does not install another `sudo` over the base one",
          not (os.path.basename(d) == "sudo" and os.path.dirname(d) in PATH_DIRS), d)

if stub:
    src = os.path.join(CONT, stub[0])
    check("sudo replacement: its source is a file in container/", os.path.isfile(src), stub[0])
    modes = [f for f in stub[2] if f.startswith("--chmod=")]
    execok = (bool(modes) and all(int(m.split("=", 1)[1], 8) & 0o001 for m in modes if m.split("=", 1)[1].isdigit())
              ) or (os.path.isfile(src) and os.stat(src).st_mode & 0o001)
    check("sudo replacement: executable for every user (dev)", bool(execok), " ".join(stub[2]))
    owner = [f for f in stub[2] if f.startswith("--chown=")]
    check("sudo replacement: root-owned (--chown=root:root)", owner == ["--chown=root:root"], " ".join(owner))
    if os.path.isfile(src):
        raw = open(src, "rb").read()
        check("sudo replacement: setuid not set by --chmod",
              not any(m.split("=", 1)[1].isdigit() and int(m.split("=", 1)[1], 8) & 0o6000 for m in modes))
        bindir = os.path.join(TOP, "stubbin")
        os.makedirs(bindir)
        exe = os.path.join(bindir, "sudo")
        shutil.copyfile(src, exe)
        os.chmod(exe, 0o755)
        home = os.path.join(TOP, "home-sudo")
        os.makedirs(home)
        env = {"PATH": bindir + ":" + SYS_PATH, "HOME": home, "USER": "dev", "LOGNAME": "dev",
               "LANG": "C.UTF-8", "TMPDIR": TOP, "TERM": "dumb"}
        cases = [[], ["true"], ["id", "-u"], ["-s"], ["-i"], ["-n", "true"], ["-v"], ["-l"], ["-k"],
                 ["-A", "true"], ["-S", "true"], ["-u", "root", "zypper", "in", "-y", "htop"],
                 ["-h"], ["-V"], ["--", "true"], ["sh", "-c", "echo hi"]]
        for argv in cases:
            name = "sudo " + " ".join(argv) if argv else "sudo"
            p = subprocess.Popen([exe] + argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, env=env, cwd=home, start_new_session=True)
            try:
                out, _ = p.communicate(timeout=10)  # stdin stays open until the end: a prompt hangs
                hung = False
            except subprocess.TimeoutExpired:
                p.kill()
                out, _ = p.communicate()
                hung = True
            text = out.decode("utf-8", "replace")
            body = text.rstrip("\n")
            check(f"`{name}`: returns without asking (no read of stdin, no prompt)", not hung)
            check(f"`{name}`: exits non-zero", not hung and p.returncode != 0, f"rc {p.returncode}")
            check(f"`{name}`: prints exactly one line", body != "" and "\n" not in body, repr(text[:200]))
            check(f"`{name}`: the line names no root command (G-0d)", not ROOT_CMD.search(body), repr(body[:200]))  # req: G-0d
            check(f"`{name}`: the line says to ask the user", re.search(r"\bask\b", body, re.I)
                  and re.search(r"\buser\b", body, re.I), repr(body[:200]))  # req: G-0d
            check(f"`{name}`: the line names the package and the image recipe (G-0d)",
                  re.search(r"\bpackages?\b", body, re.I) and re.search(r"\bimage\b", body, re.I)
                  and re.search(r"\brecipe\b", body, re.I), repr(body[:200]))  # req: G-0d
            check(f"`{name}`: printable ASCII", all(32 <= b < 127 or b == 10 for b in out), repr(text[:200]))
        check("sudo replacement: left nothing in HOME", os.listdir(home) == [], str(os.listdir(home)))

# beyond the literal row (host decides): the container side sources of the gate are gone
for f in ("sudo/sudo_gate.py", "sudo/sudoers", "sudo/sudo.conf"):
    check(f"repo: container/{f} is gone (no image part left to copy)",
          not os.path.exists(os.path.join(CONT, f)))


# ---------------------------------------------------------------- stub commands
def make_stubs(d, extra=None):
    """Stub commands in dir d. extra: name -> bash body."""
    os.makedirs(d, exist_ok=True)
    log = os.path.join(d, "calls.log")
    std = {
        # offline: nothing goes to the network
        "curl": "exit 7", "wget": "exit 4", "getent": "exit 2", "nc": "exit 1", "ping": "exit 1",
        "dig": "exit 9", "nslookup": "exit 1", "host": "exit 1", "ssh": "exit 255",
        "podman": "exit 125", "docker": "exit 125",
        "ip": 'echo "default via 10.255.255.1 dev eth0"',
        "capsh": 'echo "0x0=cap_chown"',
        "gpg-connect-agent": "exit 1", "git": "exit 0",
        "vulkaninfo": "exit 1", "perf": "exit 1", "opencode": "exit 1", "agnt-snbx-capture": "exit 1",
        "pactl": "exit 1", "pacat": "exit 1", "weston": "exit 1", "Xvfb": "exit 1",
        "rpm": 'case "$*" in *-qa*) echo bash-5.3;; *) exit 0;; esac',
        "zypper": "exit 0",
        # the real timeout, but a TCP probe (bash -c ...dev/tcp...) never connects
        "timeout": ('for a in "$@"; do [[ $a == *"/dev/tcp/"* ]] && exit 1; done\n'
                    f'exec {shlex.quote(REAL_TIMEOUT)} "$@"'),
    }
    std.update(extra or {})
    for name, body in std.items():
        p = os.path.join(d, name)
        with open(p, "w") as f:
            f.write("#!/bin/bash\n" + f'printf "%s\\n" "{name} $*" >> {shlex.quote(log)}\n' + body + "\n")
        os.chmod(p, 0o755)
    return log


# find stub: a simulated set of setuid files (STATE); `-exec` (strip) clears them except the ones
# excluded with `! -path X` / `-not -path X` and the ones listed in STUCK (cannot be stripped).
FIND_STUB = r'''
st="$FAKE_SETUID"; stuck="$FAKE_STUCK"
starts=(); args=("$@"); i=0
while (( i < ${#args[@]} )) && [[ ${args[i]} != -* && ${args[i]} != "!" && ${args[i]} != "(" ]]; do
    starts+=("${args[i]}"); i=$((i+1)); done
[[ " $* " == *" -perm "* ]] || exit 0
under() { local s; for s in "${starts[@]}"; do [[ $s == / || $1 == "${s%/}"/* || $1 == "$s" ]] && return 0; done; return 1; }
if [[ " $* " == *" -exec "* ]]; then
    excl=(); for ((j=0; j<${#args[@]}; j++)); do
        if [[ ${args[j]} == "!" || ${args[j]} == -not ]] && [[ ${args[j+1]} == -path || ${args[j+1]} == -wholename ]]; then excl+=("${args[j+2]}"); fi; done
    keep=""
    while IFS= read -r f; do [[ -z $f ]] && continue
        k=0; for e in "${excl[@]}"; do [[ $f == $e ]] && k=1; done
        grep -qxF -- "$f" "$stuck" 2>/dev/null && k=1
        (( k )) && keep+="$f"$'\n'
    done < "$st"
    printf '%s' "$keep" > "$st"; exit 0
fi
while IFS= read -r f; do [[ -n $f ]] && under "$f" && printf '%s\n' "$f"; done < "$st"
exit 0
'''


def run_script(src, stubdir, env_extra, share):
    """Run a container script as sandbox.sh does (bash -s < script), its reference dir moved."""
    body = read(src).replace("/usr/share/agnt-snbx", share)
    home = os.path.join(stubdir, "home")
    tmp = os.path.join(stubdir, "tmp")
    run = os.path.join(stubdir, "run")
    for d in (home, tmp, run):
        os.makedirs(d, exist_ok=True)
    env = {"PATH": stubdir + ":" + SYS_PATH, "HOME": home, "TMPDIR": tmp, "XDG_RUNTIME_DIR": run,
           "USER": "dev", "LOGNAME": "dev", "LANG": "C.UTF-8", "TERM": "dumb", "CHECK_AUTH": "none"}
    env.update(env_extra)
    try:
        r = subprocess.run(["bash", "-s"], input=body.encode(), stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, env=env, cwd=home, timeout=180, start_new_session=True)
        return r.returncode, r.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return None, "<timeout>"


ANSI = re.compile(r"\x1b\[[0-9;]*m")


def fail_lines(out, top):
    res = set()
    for line in ANSI.sub("", out).splitlines():
        if "FAIL" in line:
            res.add(re.sub(re.escape(top) + r"\S*", "<tmp>", line).strip())
    return res


# ---------------------------------------------------------------- harden.sh
HINT = "sudo: no root in this sandbox: ask the user to add the package to the image recipe"
OLD_HINT = "sudo: no root in this sandbox; root work is done from the host by the user: ask the user to run agnt-snbx root -- CMD"
SUDO_VARIANTS = {
    "good": f'echo "{HINT}" >&2; exit 1',
    "works (exit 0, nothing printed)": "exit 0",
    "the hint but exit 0": f'echo "{HINT}" >&2; exit 0',
    "another denial text, no hint": 'echo "sudo: sudo is not available in this container (no gate connected)" >&2; exit 1',
    "the old hint naming agnt-snbx root -- CMD (G-0d)": f'echo "{OLD_HINT}" >&2; exit 1',
    "the hint and then a password prompt": f'echo "{HINT}" >&2; echo "[sudo] password for dev:" >&2; read -r -t 1 x; exit 1',
}

if os.geteuid() == 0:
    check("harden.sh/check-root.sh runs: not as root (the scripts are run for real with stubs)", False)
else:
    # req: G-0a N-4
    harden = os.path.join(CONT, "harden.sh")
    start = [f"/usr/bin/{n}" for n in RUNNERS] + ["/usr/bin/fusermount3", "/usr/bin/newgrp"]
    for label, stuck, want_ok in (
            ("all setuid strippable", [], True),
            ("setuid /usr/bin/sudo cannot be stripped", ["/usr/bin/sudo"], False),
            ("setuid /usr/bin/pkexec cannot be stripped", ["/usr/bin/pkexec"], False),
            ("setuid /usr/bin/su cannot be stripped", ["/usr/bin/su"], False)):
        d = tempfile.mkdtemp(dir=TOP, prefix="harden-")
        share = os.path.join(d, "share")
        os.makedirs(share)
        st = os.path.join(d, "setuid.state")
        with open(st, "w") as f:
            f.write("\n".join(start) + "\n")
        sk = os.path.join(d, "stuck")
        with open(sk, "w") as f:
            f.write("".join(s + "\n" for s in stuck))
        sha = os.path.join(d, "sha.args")
        log = make_stubs(os.path.join(d, "bin"), {
            "find": FIND_STUB, "getcap": "exit 0",
            "sha256sum": f'printf "%s\\n" "$@" >> {shlex.quote(sha)}; for a in "$@"; do [[ $a == -* ]] || echo "0000  $a"; done',
            # nothing outside the temp dir is changed for real
            "chmod": "exit 0", "chown": "exit 0", "setcap": "exit 0", "rm": "exit 0", "mv": "exit 0",
            "ln": "exit 0", "install": "exit 0", "cp": "exit 0", "chattr": "exit 0"})
        rc, out = run_script(harden, os.path.join(d, "bin"), {"FAKE_SETUID": st, "FAKE_STUCK": sk}, share)
        if want_ok:
            check(f"harden.sh ({label}): succeeds", rc == 0, out[-300:])
            left = [x for x in read(st).split()]
            check(f"harden.sh ({label}): no setuid/setgid file is left", left == [], " ".join(left))
            calls = read(log) if os.path.exists(log) else ""
            excl = [r for r in RUNNERS if re.search(r"find .*(!|-not) -(path|wholename) \S*/" + r + r"\b", calls)]
            check(f"harden.sh ({label}): the setuid strip excludes nothing ({', '.join(RUNNERS)} included)",
                  not excl, " ".join(excl))
            written = sorted(os.listdir(share))
            check(f"harden.sh ({label}): writes no reference file (setuid.txt, reference.sha256)",
                  not {"setuid.txt", "reference.sha256"} & set(written), " ".join(written))
            check(f"harden.sh ({label}): hashes nothing (no sha256sum comparison reference)",
                  not os.path.exists(sha), read(sha).replace("\n", " ") if os.path.exists(sha) else "")
        else:
            check(f"harden.sh ({label}): fails (the build stops)", rc not in (0, None), f"rc {rc}")

    # a file capability that cannot be removed fails the build
    d = tempfile.mkdtemp(dir=TOP, prefix="harden-caps-")
    share = os.path.join(d, "share")
    os.makedirs(share)
    st = os.path.join(d, "setuid.state")
    open(st, "w").close()
    make_stubs(os.path.join(d, "bin"), {
        "find": FIND_STUB, "getcap": 'echo "/usr/bin/ping cap_net_raw=ep"',
        "chmod": "exit 0", "chown": "exit 0", "setcap": "exit 0", "rm": "exit 0", "mv": "exit 0",
        "ln": "exit 0", "install": "exit 0", "cp": "exit 0", "chattr": "exit 0", "sha256sum": "exit 0"})
    rc, out = run_script(harden, os.path.join(d, "bin"), {"FAKE_SETUID": st, "FAKE_STUCK": "/dev/null"}, share)
    check("harden.sh (a file capability cannot be removed): fails (the build stops)", rc not in (0, None), f"rc {rc}")

    # ------------------------------------------------------------ check-root.sh
    # req: N-4
    croot = os.path.join(CONT, "check-root.sh")

    def run_root(now, caps=""):
        d = tempfile.mkdtemp(dir=TOP, prefix="croot-")
        share = os.path.join(d, "share")  # empty: no reference exists any more
        os.makedirs(share)
        st = os.path.join(d, "setuid.state")
        with open(st, "w") as f:
            f.write("".join(x + "\n" for x in now))
        getcap = f'echo "{caps}"' if caps else "exit 0"
        make_stubs(os.path.join(d, "bin"), {"find": FIND_STUB, "getcap": getcap,
                                            "sha256sum": "exit 0", "chmod": "exit 0", "rm": "exit 0"})
        rc, out = run_script(croot, os.path.join(d, "bin"), {"FAKE_SETUID": st, "FAKE_STUCK": "/dev/null"}, share)
        calls = read(os.path.join(d, "bin", "calls.log")) if os.path.exists(os.path.join(d, "bin", "calls.log")) else ""
        return rc, out, calls

    rc, gout, gcalls = run_root([])
    check("check-root.sh: runs (no timeout)", rc is not None)
    check("check-root.sh: clean image, no reference files -> success", rc == 0 and "FAIL" not in gout, gout[-300:])
    oks = [l for l in ANSI.sub("", gout).splitlines() if re.match(r"\s*OK\b", l)]
    check("check-root.sh: exactly two checks (setuid/setgid, file capabilities)", len(oks) == 2, str(len(oks)))
    check("check-root.sh: no hash comparison", "sha256sum" not in gcalls, gcalls[:200])
    check("check-root.sh: does not scan the volumes /work and /home/dev",
          not re.search(r"^find .*(/work|/home/dev)", gcalls, re.M), gcalls[:300])
    for label, now in (
            ("setuid /usr/bin/sudo appeared", ["/usr/bin/sudo"]),
            ("setuid /usr/bin/pkexec appeared", ["/usr/bin/pkexec"]),
            ("setuid /usr/bin/su appeared", ["/usr/bin/su"]),
            ("setuid /usr/bin/doas appeared", ["/usr/bin/doas"])):
        rc, out, _ = run_root(now)
        check(f"check-root.sh: `{label}` -> a failure and non-zero exit", "FAIL" in out and rc != 0, f"rc {rc}")
    rc, out, _ = run_root([], "/usr/bin/ping cap_net_raw=ep")
    check("check-root.sh: a file capability -> a failure and non-zero exit", "FAIL" in out and rc != 0, f"rc {rc}")

# N-4: check-root.sh no longer keeps the reference, the volume scan or the list of sudo parts
# (req: N-4)
rtext = read(os.path.join(CONT, "check-root.sh"))
for p in ("reference.sha256", "setuid.txt", "/etc/sudoers", "sudo.conf", "pam.d/sudo", "sudo_gate.py",
          "reset --all", "managed-settings", "AGENTS.md", "/home/dev"):
    check(f"check-root.sh: no longer mentions {p}", p not in rtext)
htext = read(os.path.join(CONT, "harden.sh"))
for p in ("reference.sha256", "setuid.txt", "sha256sum"):
    check(f"harden.sh: no longer mentions {p}", p not in htext)

# ---------------------------------------------------------------- check-sandbox.sh
# req: G-0a G-0d
csb = os.path.join(CONT, "check-sandbox.sh")
for profile in ("dev", "task"):
    res = {}
    for vname, body in SUDO_VARIANTS.items():
        d = tempfile.mkdtemp(dir=TOP, prefix=f"csb-{profile}-")
        make_stubs(os.path.join(d, "bin"), {"sudo": body})
        rc, out = run_script(csb, os.path.join(d, "bin"),
                             {"CHECK_PROFILE": profile, "HOST_PORTS": "22", "DNS_SERVER": "10.255.255.2",
                              "CHECK_NAME": "g0atest"}, os.path.join(d, "share"))
        res[vname] = (rc, fail_lines(out, TOP))
        check(f"check-sandbox.sh ({profile}, sudo {vname}): runs (no timeout)", rc is not None)
    good = res["good"][1]
    for vname, (rc, bad) in res.items():
        if vname == "good":
            continue
        check(f"check-sandbox.sh ({profile}): the G-0a sudo gives no failure that sudo `{vname}` lacks",
              good <= bad, " | ".join(sorted(good - bad))[:400])
        check(f"check-sandbox.sh ({profile}): sudo `{vname}` -> a failure", bool(bad - good))

print("RESULT: " + ("all passed" if fails == 0 else f"{fails} failed"))
sys.exit(1 if fails else 0)
