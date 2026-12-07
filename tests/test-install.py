#!/usr/bin/python3 -I
"""Offline test of install.sh (M-2, H-1, H-3): the whole engine is copied (tracked files only),
the CLI and host components run from the copy, repo edits do not reach it, `check` warns when
the copy differs. HOME is a temporary directory; systemctl and podman are stubs (calls logged),
so no real unit is touched. The engine under test is a scratch git repo made from this tree."""
# req: M-2 D-7 H-7 D-13b
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
T = os.path.realpath(tempfile.mkdtemp(prefix="install-test-"))
import atexit
atexit.register(shutil.rmtree, T, True)
HOME, STUB, LOG, REPO = (os.path.join(T, x) for x in ("home", "bin", "calls.log", "repo"))
os.makedirs(HOME)
os.makedirs(STUB)
EXEC = os.path.join(T, "execstart")          # what `systemctl show -p ExecStart` of the gate unit prints
for tool in ("systemctl", "podman", "systemd-run"):
    with open(os.path.join(STUB, tool), "w") as f:
        f.write('#!/bin/sh\necho "%s $*" >> "%s"\n' % (tool, LOG))
        if tool == "podman":
            f.write('[ "$1 $2" = "volume exists" ] && exit 1\n')    # no leftover volumes (M-4c)
        if tool == "systemctl":
            f.write('case "$*" in *"show -p ExecStart"*) cat "%s" 2>/dev/null;;\n'
                    '  *"stop agnt-snbx-alpha-sudo-gate"*) touch "%s.stopped";;\n'
                    '  *"is-active -q agnt-snbx-alpha-sudo-gate"*) [ ! -e "%s.stopped" ];; esac\n' % (EXEC, EXEC, EXEC))
    os.chmod(os.path.join(STUB, tool), 0o755)
ENV = {"PATH": STUB + ":/usr/bin:/bin", "HOME": HOME, "XDG_RUNTIME_DIR": T, "LANG": "C",
       "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
INST = os.path.join(HOME, ".agnt-snbx")
fails = 0
DENY = "Read(~/.local/share/containers/storage/volumes/**)"     # H-7
AUTH_DENY = "Read(~/.local/share/agnt-snbx/claude-auth/**)"    # D-13b (4)
DENIES = [DENY, AUTH_DENY]


def deny_list():
    with open(os.path.join(HOME, ".claude", "settings.json")) as f:
        return json.load(f).get("permissions", {}).get("deny")


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + extra))
    fails += 0 if cond else 1


def run(*cmd, cwd=T):
    r = subprocess.run(list(cmd), cwd=cwd, env=ENV, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


# the engine repo under test: this tree's tracked files, committed in a scratch repo
files = subprocess.run(["git", "-C", ROOT, "ls-files", "-z"], capture_output=True, check=True).stdout
subprocess.run(["rsync", "-a", "--from0", "--ignore-missing-args", "--files-from=-", ROOT + "/", REPO + "/"],
               input=files, check=True)
run("git", "init", "-q", REPO)
run("git", "-C", REPO, "add", "-A")
run("git", "-C", REPO, "commit", "-q", "-m", "engine")
with open(os.path.join(REPO, "untracked.txt"), "w") as f:
    f.write("not copied\n")

# the old layout (before M-2: ~/.agnt-snbx/{task,sudo-gate}); running sessions call its hooks
os.makedirs(os.path.join(INST, "task"))
with open(os.path.join(INST, "task", "edit-scope-hook"), "w") as f:
    f.write("old\n")
rc, out = run(os.path.join(REPO, "install.sh"))
ok(rc == 0, "install.sh copies the engine", out)
ok(os.path.isfile(os.path.join(INST, "task", "edit-scope-hook"))
   and os.path.realpath(os.path.join(INST, "task")) == os.path.join(INST, "host", "task"),
   "old hook path ~/.agnt-snbx/task/* still works (running sessions keep the edit guard)")
ok(os.path.isfile(os.path.join(INST, "sandbox.sh")) and os.path.isfile(os.path.join(INST, "compose.yaml"))
   and os.access(os.path.join(INST, "host", "sudo-gate", "agnt-snbx-sudo-gate"), os.X_OK)
   and os.path.isfile(os.path.join(INST, "container", "check-sandbox.sh")), "the whole engine is copied, not only host/")
ok(not os.path.exists(os.path.join(INST, ".git")) and not os.path.exists(os.path.join(INST, "untracked.txt")),
   "no .git and no untracked files in the copy")
ok(os.path.isfile(os.path.join(INST, "README.md")), "tracked files are copied")
with open(os.path.join(INST, ".agnt-snbx-source")) as f:
    src = f.read().split("\n")
ok(src[0] == REPO and len(src[1]) >= 7 and not src[1].endswith("-dirty"), f"source repo and commit recorded ({src})")
ok(os.readlink(os.path.join(HOME, ".local", "bin", "agnt-snbx")) == os.path.join(INST, "sandbox.sh"),
   "agnt-snbx -> the installed sandbox.sh (not the repo)")
ok(os.readlink(os.path.join(HOME, ".local", "bin", "sandbox-task")) == os.path.join(INST, "host", "task", "sandbox-task")
   and os.readlink(os.path.join(HOME, ".claude", "skills", "sandbox-task")) == os.path.join(INST, "host", "skills", "sandbox-task"),
   "sandbox-task and the skill from the copy")
with open(os.path.join(HOME, ".claude", "settings.json")) as f:
    pre = json.load(f)["hooks"]["PreToolUse"]
cmds = [h["command"] for e in pre for h in e["hooks"]]
ok(sorted(cmds) == sorted(os.path.join(INST, "host", "task", n)
                          for n in ("task-hook", "edit-scope-hook", "answer-read-hook")),
   f"hooks from the copy ({cmds})")
ok({"matcher": "Read|Grep|Glob", "hooks": [{"type": "command", "command":
    os.path.join(INST, "host", "task", "answer-read-hook")}]} in pre
   and os.access(os.path.join(INST, "host", "task", "answer-read-hook"), os.X_OK),
   "answer-read-hook registered for Read|Grep|Glob (D-7)", str(pre))
ok(deny_list() == DENIES, "H-7, D-13b: permissions.deny created with the volumes and the login store Read rules",
   str(deny_list()))
with open(LOG) as f:
    ok("systemctl --user stop" in f.read(), "host units stopped (stub)")

# M-2: repo edits and branch switches do not reach the installed engine
with open(os.path.join(REPO, "sandbox.sh"), "a") as f:
    f.write("# agent edit\n")
with open(os.path.join(INST, "sandbox.sh")) as f:
    ok("# agent edit" not in f.read(), "a repo edit does not change the installed engine")

# check: which engine runs and whether the copy is current (stub podman: the rest of check is noise)
SB = os.path.join(T, "sb")
run(os.path.join(INST, "sandbox.sh"), "new", SB, "--name", "alpha")
rc, out = run(os.path.join(HOME, ".local", "bin", "agnt-snbx"), "check", cwd=SB)
ok("WARN installed engine differs from " + REPO in out, "check: WARN when the repo differs from the copy", out)
run("git", "-C", REPO, "checkout", "-q", "--", "sandbox.sh", "README.md")
rc, out = run(os.path.join(REPO, "install.sh"))
ok(rc == 0 and deny_list() == DENIES, "H-7, D-13b: a second install does not duplicate the deny rules", out + str(deny_list()))
rc, out = run(os.path.join(HOME, ".local", "bin", "agnt-snbx"), "check", cwd=SB)
ok("OK   installed engine matches " + REPO in out, "check: OK after install.sh", out)
ok("INFO images: agnt-snbx-*:latest" in out, "installed engine uses the :latest images", out)
rc, out = run(os.path.join(REPO, "sandbox.sh"), "check", cwd=SB)
ok(f"INFO running the engine from {REPO}" in out, "check: INFO when ./sandbox.sh of a repo runs", out)
ok("INFO images: agnt-snbx-*:repo" in out, "a repo engine uses its own :repo images (agent branches never replace :latest)", out)

# review of de2c114, finding 5: a file left in the copy (git rm in the repo) or an exec bit is a difference
with open(os.path.join(INST, "container", "left-over"), "w") as f:
    f.write("x\n")
rc, out = run(os.path.join(HOME, ".local", "bin", "agnt-snbx"), "check", cwd=SB)
ok("WARN installed engine differs" in out, "check: WARN for a file only in the copy", out)
os.remove(os.path.join(INST, "container", "left-over"))
os.chmod(os.path.join(INST, "README.md"), 0o755)
rc, out = run(os.path.join(HOME, ".local", "bin", "agnt-snbx"), "check", cwd=SB)
ok("WARN installed engine differs" in out, "check: WARN for a changed mode", out)
os.chmod(os.path.join(INST, "README.md"), 0o644)

# finding 1: a gate daemon of another engine (./sandbox.sh of a repo) is detected and replaced
# (strict mode: the only mode with a gate, README section 0 "Two modes")
with open(os.path.join(SB, "agnt-snbx.conf")) as f:
    c = re.sub(r"(?m)^MODE=.*$", "MODE=strict", f.read())
with open(os.path.join(SB, "agnt-snbx.conf"), "w") as f:
    f.write(c)
GATE = os.path.join(INST, "host", "sudo-gate", "agnt-snbx-sudo-gate")
with open(EXEC, "w") as f:
    f.write(f"ExecStart={{ path={GATE} ; argv[]={GATE} ; }}\n")
rc, out = run(os.path.join(HOME, ".local", "bin", "agnt-snbx"), "check", cwd=SB)
ok(f"OK   gate daemon is running ({INST}/host)" in out, "check: gate daemon of the installed engine", out)
with open(EXEC, "w") as f:
    f.write(f"ExecStart={{ path={REPO}/host/sudo-gate/agnt-snbx-sudo-gate ; }}\n")
rc, out = run(os.path.join(HOME, ".local", "bin", "agnt-snbx"), "check", cwd=SB)
ok("FAIL gate daemon runs another engine's code" in out, "check: FAIL for a gate daemon of a repo engine", out)
open(LOG, "w").close()
rc, out = run(os.path.join(HOME, ".local", "bin", "agnt-snbx"), "up", cwd=SB)
with open(LOG) as f:
    calls = f.read()
ok("runs another engine's code - restarting" in out and "systemctl --user stop agnt-snbx-alpha-sudo-gate.service" in calls
   and "systemd-run" in calls and GATE in calls.split("systemd-run", 1)[-1],
   "up: the foreign gate daemon is stopped, the installed one started", out + calls)
gl = [l for l in calls.splitlines() if "systemd-run" in l and GATE in l]
ok(gl and "DISPLAY=" not in gl[0] and "XAUTHORITY=" not in gl[0],
   "the gate unit gets no host DISPLAY/XAUTHORITY (review 2 F15)", "\n".join(gl))

# Two modes (user 2026-12-06): MODE=normal has no gate - no daemon, the gate-off overlay instead
with open(os.path.join(SB, "agnt-snbx.conf")) as f:
    c = re.sub(r"(?m)^MODE=.*$", "MODE=normal", f.read())
with open(os.path.join(SB, "agnt-snbx.conf"), "w") as f:
    f.write(c)
os.remove(EXEC + ".stopped")
open(LOG, "w").close()
rc, out = run(os.path.join(HOME, ".local", "bin", "agnt-snbx"), "up", cwd=SB)
with open(LOG) as f:
    calls = f.read()
with open(os.path.join(SB, "compose.vars")) as f:
    cv = f.read()
ok("systemctl --user stop agnt-snbx-alpha-sudo-gate.service" in calls and GATE not in calls
   and "compose.normal.yaml" in cv and "compose.strict.yaml" not in cv,
   "MODE=normal: the gate daemon is stopped, not started; the gate-off overlay is used", out + calls + cv)
rc, out = run(os.path.join(HOME, ".local", "bin", "agnt-snbx"), "check", cwd=SB)
ok("INFO MODE=normal: no sudo gate" in out and "FAIL a gate daemon runs" not in out, "check (normal): INFO, no gate FAIL", out)
os.remove(EXEC + ".stopped")                  # the stub's gate unit is active again
rc, out = run(os.path.join(HOME, ".local", "bin", "agnt-snbx"), "check", cwd=SB)
ok("FAIL a gate daemon runs in normal mode" in out,
   "check (normal): a still running gate daemon is a FAIL", out)

rc, out = run(os.path.join(INST, "install.sh"))
ok(rc != 0 and "not from" in out, "install.sh of the copy refuses to install itself", out)

# review 2 F3: no --link; refuse a dirty tree and a detached HEAD
rc, out = run(os.path.join(REPO, "install.sh"), "--link")
ok(rc != 0 and "--link was removed" in out, "--link is refused", out)
shutil.rmtree(INST)
os.symlink(REPO, INST)                        # an old --link install
rc, out = run(os.path.join(HOME, ".local", "bin", "agnt-snbx"), "check", cwd=SB)
ok("WARN" in out and "old --link install" in out, "check: an old link install is a WARN", out)
rc, out = run(os.path.join(REPO, "install.sh"))
ok(rc == 0 and not os.path.islink(INST) and os.path.isfile(os.path.join(INST, "sandbox.sh")), "copy replaces an old link", out)
with open(os.path.join(REPO, "sandbox.sh"), "a") as f:
    f.write("# uncommitted\n")
rc, out = run(os.path.join(REPO, "install.sh"))
ok(rc != 0 and "uncommitted changes" in out, "install refuses a tree with uncommitted changes", out)
run("git", "-C", REPO, "checkout", "-q", "--", "sandbox.sh")
run("git", "-C", REPO, "checkout", "-q", "--detach")
rc, out = run(os.path.join(REPO, "install.sh"))
ok(rc != 0 and "detached HEAD" in out, "install refuses a detached HEAD (a checked-out agent branch)", out)

# uninstall: our three hooks go, a foreign hook stays
run("git", "-C", REPO, "checkout", "-q", "-")
SET = os.path.join(HOME, ".claude", "settings.json")
with open(SET) as f:
    cfg = json.load(f)
foreign = {"matcher": "Read", "hooks": [{"type": "command", "command": "/opt/other-hook"}]}
cfg["hooks"]["PreToolUse"].append(foreign)
cfg["permissions"]["deny"] = ["Read(/opt/secret/**)"] + cfg["permissions"]["deny"] + ["Bash(rm -rf:*)"]
cfg["permissions"]["allow"] = ["Bash(ls:*)"]
with open(SET, "w") as f:
    json.dump(cfg, f)
rc, out = run(os.path.join(REPO, "install.sh"))
ok(rc == 0 and deny_list() == ["Read(/opt/secret/**)", DENY, AUTH_DENY, "Bash(rm -rf:*)"],
   "H-7, D-13b: install keeps the user's deny entries and adds ours once", out + str(deny_list()))
for n in os.listdir(os.path.join(HOME, ".config", "agnt-snbx", "sandboxes")):
    os.remove(os.path.join(HOME, ".config", "agnt-snbx", "sandboxes", n))   # as agnt-snbx rm would
rc, out = run(os.path.join(REPO, "install.sh"), "--uninstall")
with open(SET) as f:
    pre = json.load(f)["hooks"]["PreToolUse"]
ok(rc == 0 and pre == [foreign] and not os.path.exists(INST),
   "uninstall removes task-hook, edit-scope-hook and answer-read-hook, keeps a foreign hook", out + str(pre))
with open(SET) as f:
    perms = json.load(f)["permissions"]
ok(perms == {"deny": ["Read(/opt/secret/**)", "Bash(rm -rf:*)"], "allow": ["Bash(ls:*)"]},
   "H-7, D-13b: uninstall removes exactly our deny entries, keeps the user's permissions", str(perms))

# req: D-13b
# (4) install adds the deny Read(~/.local/share/agnt-snbx/claude-auth/**) once; uninstall removes
# exactly this entry: similar user entries (another path, glob or tool, a trailing space) stay.
NEAR = ["Read(~/.local/share/agnt-snbx/claude-auth/*)", "Read(~/.local/share/agnt-snbx/**)",
        "Edit(~/.local/share/agnt-snbx/claude-auth/**)", AUTH_DENY + " ",
        "Read(~/.local/share/agnt-snbx/claude-auth/store/**)"]
with open(SET) as f:
    cfg = json.load(f)
cfg.setdefault("permissions", {})["deny"] = NEAR[:2] + [AUTH_DENY] + NEAR[2:]
with open(SET, "w") as f:
    json.dump(cfg, f)
rc, out = run(os.path.join(REPO, "install.sh"))
d = deny_list()
ok(rc == 0 and d.count(AUTH_DENY) == 1 and d.count(DENY) == 1 and all(n in d for n in NEAR) and len(d) == len(NEAR) + 2,
   "D-13b: install with the store entry already present adds it no second time, keeps similar entries", out + str(d))
rc, out = run(os.path.join(REPO, "install.sh"), "--uninstall")
ok(rc == 0 and deny_list() == NEAR, "D-13b: uninstall removes exactly the store entry (and H-7's), similar entries stay in order",
   out + str(deny_list()))
with open(SET) as f:
    cfg = json.load(f)
cfg["permissions"]["deny"] = []
with open(SET, "w") as f:
    json.dump(cfg, f)
rc, out = run(os.path.join(REPO, "install.sh"))
ok(rc == 0 and AUTH_DENY in deny_list(), "D-13b: install into an empty deny list adds the store entry", out + str(deny_list()))
rc, out = run(os.path.join(REPO, "install.sh"), "--uninstall")
ok(rc == 0 and deny_list() == [], "D-13b: uninstall leaves an empty deny list", out + str(deny_list()))

shutil.rmtree(T)
print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
