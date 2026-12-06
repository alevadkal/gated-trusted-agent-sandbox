#!/usr/bin/python3 -I
"""Offline test of install.sh (M-2, H-1, H-3): the whole engine is copied (tracked files only),
the CLI and host components run from the copy, repo edits do not reach it, `check` warns when
the copy differs. HOME is a temporary directory; systemctl and podman are stubs (calls logged),
so no real unit is touched. The engine under test is a scratch git repo made from this tree."""
# req: M-2
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
T = os.path.realpath(tempfile.mkdtemp(prefix="install-test-"))
HOME, STUB, LOG, REPO = (os.path.join(T, x) for x in ("home", "bin", "calls.log", "repo"))
os.makedirs(HOME)
os.makedirs(STUB)
for tool in ("systemctl", "podman"):
    with open(os.path.join(STUB, tool), "w") as f:
        f.write('#!/bin/sh\necho "%s $*" >> "%s"\n' % (tool, LOG))
    os.chmod(os.path.join(STUB, tool), 0o755)
ENV = {"PATH": STUB + ":/usr/bin:/bin", "HOME": HOME, "XDG_RUNTIME_DIR": T, "LANG": "C",
       "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
INST = os.path.join(HOME, ".agnt-snbx")
fails = 0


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
with open(os.path.join(REPO, "README.md"), "a") as f:
    f.write("uncommitted edit\n")

rc, out = run(os.path.join(REPO, "install.sh"))
ok(rc == 0, "install.sh copies the engine", out)
ok(os.path.isfile(os.path.join(INST, "sandbox.sh")) and os.path.isfile(os.path.join(INST, "compose.yaml"))
   and os.access(os.path.join(INST, "host", "sudo-gate", "agnt-snbx-sudo-gate"), os.X_OK)
   and os.path.isfile(os.path.join(INST, "container", "check-sandbox.sh")), "the whole engine is copied, not only host/")
ok(not os.path.exists(os.path.join(INST, ".git")) and not os.path.exists(os.path.join(INST, "untracked.txt")),
   "no .git and no untracked files in the copy")
with open(os.path.join(INST, "README.md")) as f:
    ok(f.read().endswith("uncommitted edit\n"), "tracked files as they are in the working tree")
with open(os.path.join(INST, ".agnt-snbx-source")) as f:
    src = f.read().split("\n")
ok(src[0] == REPO and src[1].endswith("-dirty"), f"source repo and commit recorded ({src})")
ok(os.readlink(os.path.join(HOME, ".local", "bin", "agnt-snbx")) == os.path.join(INST, "sandbox.sh"),
   "agnt-snbx -> the installed sandbox.sh (not the repo)")
ok(os.readlink(os.path.join(HOME, ".local", "bin", "sandbox-task")) == os.path.join(INST, "host", "task", "sandbox-task")
   and os.readlink(os.path.join(HOME, ".claude", "skills", "sandbox-task")) == os.path.join(INST, "host", "skills", "sandbox-task"),
   "sandbox-task and the skill from the copy")
with open(os.path.join(HOME, ".claude", "settings.json")) as f:
    cmds = [h["command"] for e in json.load(f)["hooks"]["PreToolUse"] for h in e["hooks"]]
ok(sorted(cmds) == sorted(os.path.join(INST, "host", "task", n) for n in ("task-hook", "edit-scope-hook")),
   f"hooks from the copy ({cmds})")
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
rc, out = run(os.path.join(HOME, ".local", "bin", "agnt-snbx"), "check", cwd=SB)
ok("OK   installed engine matches " + REPO in out, "check: OK after install.sh", out)
rc, out = run(os.path.join(REPO, "sandbox.sh"), "check", cwd=SB)
ok(f"INFO running the engine from {REPO}" in out, "check: INFO when ./sandbox.sh of a repo runs", out)

rc, out = run(os.path.join(INST, "install.sh"))
ok(rc != 0 and "not from" in out, "install.sh of the copy refuses to install itself", out)

rc, out = run(os.path.join(REPO, "install.sh"), "--link")
ok(rc == 0 and os.readlink(INST) == REPO, "--link: ~/.agnt-snbx -> the repo", out)
rc, out = run(os.path.join(HOME, ".local", "bin", "agnt-snbx"), "check", cwd=SB)
ok("is a link to the repo" in out, "check: OK link", out)
rc, out = run(os.path.join(REPO, "install.sh"))
ok(rc == 0 and not os.path.islink(INST) and os.path.isfile(os.path.join(INST, "sandbox.sh")), "copy replaces the link", out)

shutil.rmtree(T)
print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
