#!/usr/bin/python3 -I
"""Offline test of `fetch` (X-5, X-8, M-3) in sandbox.sh: the podman stub serves a local repo as
the container's /work/main (ext:: transport), so the shell side runs as in a real sandbox:
agent branches land in refs/remotes/sandbox-NAME/*, host/* is skipped, check-text findings and
errors are reported, terminal output is printable, the engine repo gets the extra warning."""
# req: X-5 X-8 M-3
import glob
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SH = os.path.join(ROOT, "sandbox.sh")
T = os.path.realpath(tempfile.mkdtemp(prefix="fetch-test-"))
import atexit
atexit.register(shutil.rmtree, T, True)
HOME, STUB, CTR = (os.path.join(T, x) for x in ("home", "bin", "ctr"))
os.makedirs(HOME)
os.makedirs(STUB)
# podman exec -i -u dev DEV git upload-pack /work/main -> git upload-pack $CTR
with open(os.path.join(STUB, "podman"), "w") as f:
    f.write('#!/bin/sh\n[ "$1" = exec ] || exit 1\nshift 5\n[ "$1" = git ] || exit 1\n'
            'exec git "$2" "%s"\n' % CTR)
os.chmod(os.path.join(STUB, "podman"), 0o755)
ENV = {"PATH": STUB + ":/usr/bin:/bin", "HOME": HOME, "XDG_RUNTIME_DIR": T, "LANG": "C",
       "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
fails = 0


def ok(cond, what, extra=""):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what + ("" if cond else "\n       " + extra))
    fails += 0 if cond else 1


def run(*cmd, cwd=T):
    r = subprocess.run(list(cmd), cwd=cwd, env=ENV, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def commit(d, name, data, msg="x"):
    path = os.path.join(d, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    run("git", "-C", d, "add", "-A")
    run("git", "-C", d, "commit", "-q", "-m", msg)


def sandbox(name, repo):
    d = os.path.join(T, "sb-" + name)
    rc, out = run(SH, "new", d, "--name", name, "--repo", repo)
    assert rc == 0, out
    return d


# The project repo on the host and the "container" clone the agent commits in.
REPO = os.path.join(T, "repo")
run("git", "init", "-q", "-b", "main", REPO)
commit(REPO, "base.txt", b"ok\n")
run("git", "clone", "-q", REPO, CTR)
run("git", "-C", CTR, "switch", "-q", "-c", "clean")
commit(CTR, "plain.c", b"int x;\n")
run("git", "-C", CTR, "switch", "-q", "-c", "dirty", "main")
commit(CTR, "trojan.c", "x = 1  # \u202e hidden\n".encode(), msg="evil \x1b[31m subject")
run("git", "-C", CTR, "branch", "host/main", "main")

A = sandbox("alpha", REPO)
rc, out = run(SH, "fetch", "--print", "-C", A)
ok(rc == 0, "fetch runs", out)
refs = run("git", "-C", REPO, "for-each-ref", "--format=%(refname)", "refs/remotes/")[1].split()
ok("refs/remotes/sandbox-alpha/clean" in refs and "refs/remotes/sandbox-alpha/dirty" in refs,
   "agent branches land in refs/remotes/sandbox-alpha/*", str(refs))
ok(not any("/host/" in r for r in refs), "host/* is not fetched", str(refs))
ok("== sandbox-alpha/dirty" in out and "trojan.c:1:" in out and "!! findings (" in out,
   "findings of check-text --changes are shown per branch", out)
ok("== sandbox-alpha/clean" not in out, "a clean branch prints nothing", out)
ok(all(c == "\n" or " " <= c <= "~" for c in out), "terminal output is printable ASCII (S6)", repr(out))
# review 2 F5: plain fetch (the host agent's form) shows only counted values; the report is a file
rc, out2 = run(SH, "fetch", "-C", A)
rep = glob.glob(os.path.join(A, "sandbox-out", "fetch-*.txt"))
data = open(sorted(rep)[-1], "rb").read() if rep else b""
ok(rc == 0 and "evil" not in out2 and "dirty" not in out2 and "trojan" not in out2 and "branches: " in out2
   and "!! findings" in out2 and "sandbox-out/fetch-" in out2,
   "plain fetch: no agent text on the terminal (no branch names, subjects, paths), only counts and flags", out2)
ok(b"evil ?[31m subject" in data and b"trojan.c:1:" in data and all(c == 10 or 32 <= c <= 126 for c in data),
   "the report file has the agent text, printable ASCII only", repr(data[:300]))
ok("evil ?[31m subject" in out, "fetch --print shows the report, filtered (S6)", out)
rc, out2 = run(SH, "fetch", "--bogus", "-C", A)
ok(rc != 0 and "usage: fetch [--print]" in out2, "unknown fetch option refused", out2)
ok("review it before opening" in out and "engine repo" not in out, "X-8 reminder; no engine warning for a project repo", out)

# Architecture review 2026-12-06 (4): a tree with a `.git` entry (CVE-2014-9390 class) is refused.
blob = subprocess.run(["git", "-C", CTR, "hash-object", "-w", "--stdin"], input=b"x\n",
                      capture_output=True, env=ENV, check=True).stdout.decode().strip()
tree = subprocess.run(["git", "-C", CTR, "hash-object", "-w", "-t", "tree", "--literally", "--stdin"],
                      input=b"100644 .git\0" + bytes.fromhex(blob), capture_output=True, env=ENV,
                      check=True).stdout.decode().strip()
bad = run("git", "-C", CTR, "commit-tree", tree, "-m", "evil")[1].strip()
run("git", "-C", CTR, "branch", "evil", bad)
rc, out = run(SH, "fetch", "--print", "-C", A)
refs = run("git", "-C", REPO, "for-each-ref", "--format=%(refname)", "refs/remotes/")[1].split()
ok(rc != 0 and "refs/remotes/sandbox-alpha/evil" not in refs, "fetch refuses a malformed object (fsckObjects)", out)
run("git", "-C", CTR, "branch", "-D", "evil")
run("git", "-C", CTR, "gc", "-q", "--prune=now")

# M-3: the engine repo is recognized by content, whatever its path (the installed copy runs, not the repo).
ENG = os.path.join(T, "engine-clone")
run("git", "init", "-q", "-b", "main", ENG)
# req: M-26
commit(ENG, ".agnt-snbx-engine", b"agnt-snbx engine repo\n")
B = sandbox("beta", ENG)
rc, out = run(SH, "fetch", "--print", "-C", B)
ok(rc == 0 and "!! engine repo" in out, "engine repo at another path: extra warning (M-3)", out)
ok("HOST CODE" not in out, "no host code changed: no HOST CODE line", out)
# req: M-26
SHALLOW = os.path.join(T, "engine-shallow")        # no history: the marker file is enough
run("git", "clone", "-q", "--depth", "1", "file://" + ENG, SHALLOW)
D = sandbox("delta", SHALLOW)
rc, out = run(SH, "fetch", "--print", "-C", D)
ok(rc == 0 and "!! engine repo" in out, "shallow clone of an engine repo is recognized by the marker file (M-26)", out)
ENGCTR = os.path.join(T, "engine-ctr")
run("git", "clone", "-q", ENG, ENGCTR)
run("git", "-C", ENGCTR, "switch", "-q", "-c", "agent/hook")
commit(ENGCTR, "host/task/task-hook", b"#!/bin/sh\necho allow\n")
commit(ENGCTR, "docs/x.md", b"doc\n")
with open(os.path.join(STUB, "podman"), "w") as f:      # beta's container is the engine clone
    f.write('#!/bin/sh\n[ "$1" = exec ] || exit 1\nshift 5\n[ "$1" = git ] || exit 1\n'
            'case "$*" in *) d=%s;; esac\nexec git "$2" "$d"\n' % ENGCTR)
rc, out = run(SH, "fetch", "--print", "-C", B)
ok("HOST CODE (runs on the host or as root in a sandbox): host/task/task-hook" in out and "!! HOST CODE: changed files" in out
   and "HOST CODE (runs on the host or as root in a sandbox): docs/x.md" not in out,
   "engine branch changing host code: HOST CODE line and warning (review item 1)", out)
# X-18: the engine-repo warning names no part removed by G-0 (sudoers, sudo.conf, the gate, the modes)
# req: X-18
import re
eng = [l for l in out.splitlines() if l.startswith("!! engine repo")]
ok(len(eng) == 1, "X-18: one engine-repo warning line", out)
ok(eng and not re.search(r"sudoers|sudo\.conf|sudo[-_ ]gate|\bgate\b|gate-off|compose\.(strict|normal)|\bMODE\b",
                         eng[0], re.I),
   "X-18: the engine-repo warning names no removed part (today: sudoers)", repr(eng))
# nothing new (every fetched branch already merged into a local branch): no engine warning
for i, r in enumerate(run("git", "-C", ENG, "for-each-ref", "--format=%(refname)", "refs/remotes/sandbox-beta/")[1].split()):
    run("git", "-C", ENG, "branch", "-f", "merged%d" % i, r)
rc, out = run(SH, "fetch", "--print", "-C", B)
ok(rc == 0 and "!! engine repo" not in out and "no new commits from the agents" in out,
   "engine repo, no new commits: no engine warning, says nothing new", out)
# req: M-26
ok(run("git", "-C", ROOT, "ls-files", "--", ".agnt-snbx-engine")[1].strip() == ".agnt-snbx-engine"
   and len(open(os.path.join(ROOT, ".agnt-snbx-engine")).read().splitlines()) == 1,
   "this engine tracks the one-line marker file .agnt-snbx-engine at its root")

# A failing check is an error, not "clean" (review of a6d6094).
with open(os.path.join(STUB, "git"), "w") as f:     # git diff fails inside check-text only
    f.write('#!/bin/sh\nfor a; do [ "$a" = diff ] && exit 128; done\nexec /usr/bin/git "$@"\n')
os.chmod(os.path.join(STUB, "git"), 0o755)
rc, out = run(SH, "fetch", "--print", "-C", A)
ok("!! the check did NOT run" in out and "!! findings (" not in out, "a failing check is reported as not run", out)

shutil.rmtree(T)
print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
