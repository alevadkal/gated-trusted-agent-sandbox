#!/usr/bin/python3 -I
# req: D-7
# Tests for host/task/answer-read-hook (D-7 answers, user 2026-12-06): sandbox agent text
# (sandbox-out/agent-*.txt, sandbox-out/fetch-*.txt) is read only by the sandbox-answer-reader
# subagent. HOME is a temporary directory with a registry of sandboxes (symlinks).
# Run: python3 -I tests/test-answer-read-hook.py
import json, os, subprocess, sys, tempfile

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "host", "task", "answer-read-hook")
REASON = "untrusted sandbox agent text: read it via the sandbox-answer-reader subagent"
fails = 0


def run(data, home):
    raw = data if isinstance(data, str) else json.dumps(data)
    r = subprocess.run([sys.executable, "-I", HOOK], input=raw, capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "HOME": home})
    out = r.stdout.strip()
    if not out:
        return None, r.returncode
    h = json.loads(out)["hookSpecificOutput"]
    assert h["hookEventName"] == "PreToolUse"
    if h["permissionDecision"] == "deny":
        assert h["permissionDecisionReason"] == REASON, h
    return h["permissionDecision"], r.returncode


def expect(want, what, tool=None, ti=None, raw=None, **extra):
    global fails
    data = raw if raw is not None else dict({"tool_name": tool, "tool_input": ti, "cwd": CWD}, **extra)
    got, rc = run(data, HOME)
    good = got == want and rc == 0
    fails += not good
    print(("OK  " if good else "FAIL"), f"{want or 'none':5} <- {what}" + ("" if good else f" (got {got}, rc {rc})"))


READER = {"agent_id": "a1b2c3", "agent_type": "sandbox-answer-reader"}

with tempfile.TemporaryDirectory() as T:
    T = os.path.realpath(T)
    HOME = os.path.join(T, "home")
    CWD = os.path.join(T, "proj")
    reg = os.path.join(HOME, ".config", "agnt-snbx", "sandboxes")
    os.makedirs(reg)
    os.makedirs(CWD)
    sb = os.path.join(T, "sb")                    # registered sandbox (symlink in the registry)
    os.makedirs(os.path.join(sb, "sandbox-out"))
    os.symlink(sb, os.path.join(reg, "alpha"))
    # a registered sandbox whose sandbox-out is a link to a directory with another name
    sb2, store = os.path.join(T, "sb2"), os.path.join(T, "store")
    os.makedirs(sb2)
    os.makedirs(store)
    os.symlink(store, os.path.join(sb2, "sandbox-out"))
    os.symlink(sb2, os.path.join(reg, "beta"))
    ans = os.path.join(sb, "sandbox-out", "agent-t1-20261206-120000.txt")
    rep = os.path.join(sb, "sandbox-out", "fetch-20261206-120000.txt")
    for p in (ans, rep, os.path.join(store, "agent-x.txt")):
        open(p, "w").close()
    # a link to the sandbox dir from elsewhere (an alias path without "sandbox-out/agent-" in it)
    os.symlink(os.path.join(sb, "sandbox-out"), os.path.join(T, "alias"))
    other = os.path.join(T, "copy", "sandbox-out", "agent-z.txt")   # unregistered copy: pattern

    # Read: the reader subagent is allowed, everyone else denied
    expect("allow", "reader reads an answer", "Read", {"file_path": ans}, **READER)
    expect("allow", "reader reads a fetch report", "Read", {"file_path": rep}, **READER)
    expect("allow", "reader reads an unregistered copy", "Read", {"file_path": other}, **READER)
    expect("deny", "main agent reads an answer", "Read", {"file_path": ans})
    expect("deny", "main agent reads a fetch report", "Read", {"file_path": rep})
    expect("deny", "main agent reads an unregistered copy (pattern)", "Read", {"file_path": other})
    expect("deny", "main agent via a symlinked path", "Read", {"file_path": os.path.join(T, "alias", "agent-t1-20261206-120000.txt")})
    expect("deny", "main agent via a symlinked sandbox-out (registered, resolved)", "Read",
           {"file_path": os.path.join(store, "agent-x.txt")})
    expect("allow", "reader via a symlinked sandbox-out", "Read", {"file_path": os.path.join(store, "agent-x.txt")}, **READER)
    expect("deny", "main agent with a relative path", "Read", {"file_path": "../sb/sandbox-out/agent-t1-20261206-120000.txt"})
    expect("deny", "path with .. components", "Read", {"file_path": os.path.join(sb, "x", "..", "sandbox-out", "fetch-1.txt")})
    expect("deny", "other subagent", "Read", {"file_path": ans}, agent_id="a9", agent_type="general-purpose")
    expect("deny", "Explore subagent", "Read", {"file_path": ans}, agent_id="a9", agent_type="Explore")
    expect("deny", "reader type without agent_id (main session --agent)", "Read", {"file_path": ans},
           agent_type="sandbox-answer-reader")
    expect("deny", "reader type with empty agent_id", "Read", {"file_path": ans}, agent_id="",
           agent_type="sandbox-answer-reader")
    expect("deny", "reader type with non-string agent_id", "Read", {"file_path": ans}, agent_id=1,
           agent_type="sandbox-answer-reader")
    expect("deny", "agent_id without type", "Read", {"file_path": ans}, agent_id="a1")
    # other files: no decision, also for the reader
    for p in (os.path.join(sb, "agnt-snbx.conf"), os.path.join(sb, "sandbox-out", "notes.txt"),
              os.path.join(sb, "sandbox-out", "agent-x.log"), os.path.join(T, "agent-x.txt"),
              os.path.join(sb, "my-sandbox-out", "agent-x.txt"), "/etc/passwd"):
        expect(None, f"main agent reads {p}", "Read", {"file_path": p})
    expect(None, "reader reads another file", "Read", {"file_path": "/etc/hostname"}, **READER)

    # Grep/Glob: denied for everyone when they reach the files
    expect("deny", "Grep on an answer", "Grep", {"pattern": "x", "path": ans})
    expect("deny", "Grep on an answer by the reader", "Grep", {"pattern": "x", "path": ans}, **READER)
    expect("deny", "Grep on sandbox-out", "Grep", {"pattern": "x", "path": os.path.join(sb, "sandbox-out")})
    expect("deny", "Grep on a registered sandbox dir", "Grep", {"pattern": "x", "path": sb})
    expect("deny", "Grep on the alias of sandbox-out", "Grep", {"pattern": "x", "path": os.path.join(T, "alias")})
    expect("deny", "Grep with a glob into sandbox-out", "Grep", {"pattern": "x", "path": CWD, "glob": "**/sandbox-out/*.txt"})
    expect("deny", "Glob with a pattern into sandbox-out", "Glob", {"pattern": "sandbox-out/agent-*.txt", "path": sb})
    expect("deny", "Glob with an absolute pattern", "Glob", {"pattern": ans})
    expect("deny", "Glob in sandbox-out (path)", "Glob", {"pattern": "*.txt", "path": os.path.join(sb, "sandbox-out")})
    expect("deny", "Glob from cwd inside sandbox-out", raw={"tool_name": "Glob", "tool_input": {"pattern": "*"},
                                                             "cwd": os.path.join(sb, "sandbox-out")})
    # review F1: a path containing a registered sandbox-out, file patterns naming the files
    expect("deny", "Grep on the parent of a registered sandbox", "Grep", {"pattern": "x", "path": T})
    expect("deny", "Grep on / (contains everything)", "Grep", {"pattern": "x", "path": "/"})
    expect("deny", "Grep on the parent with a trailing slash", "Grep", {"pattern": "x", "path": T + "/"})
    expect("deny", "Grep on the parent of a linked sandbox-out target", "Grep", {"pattern": "x", "path": os.path.dirname(store)})
    expect("deny", "Grep without path, cwd = parent", raw={"tool_name": "Grep", "tool_input": {"pattern": "x"}, "cwd": T})
    expect("deny", "Glob in the parent", "Glob", {"pattern": "**/*.txt", "path": T})
    for g in ("**/agent-*.txt", "**/fetch-*.txt", "agent-*.txt", "**/{agent,fetch}-*.txt", "**/agent*",
              "**/agent-x.tx?", "**/fetch-*.{txt,log}", "**/sandbox-out/**"):
        expect("deny", f"Glob pattern {g} in the project", "Glob", {"pattern": g, "path": CWD})
        expect("deny", f"Grep glob {g} in the project", "Grep", {"pattern": "x", "path": CWD, "glob": g})
    for g in ("**/agent-*.py", "**/*.txt", "agents/*.md", "**/fetch.py"):
        expect(None, f"Glob pattern {g} in the project", "Glob", {"pattern": g, "path": CWD})
    expect(None, "Grep in a sibling of the sandbox", "Grep", {"pattern": "x", "path": CWD})
    expect(None, "Grep in a dir with a similar name prefix", "Grep", {"pattern": "x", "path": sb[:-1]})
    expect(None, "Grep for the text 'sandbox-out' in the project", "Grep", {"pattern": "sandbox-out/agent-", "path": CWD})
    expect(None, "Glob in the project", "Glob", {"pattern": "**/*.py", "path": CWD})

    # other tools and malformed input: no decision
    expect(None, "Bash (task-hook's job)", "Bash", {"command": "cat " + ans})
    expect(None, "Edit of an answer", "Edit", {"file_path": ans})
    expect(None, "not JSON", raw="{nope")
    expect(None, "JSON list", raw="[1]")
    expect(None, "Read without tool_input", raw={"tool_name": "Read"})
    expect(None, "Read with a non-string path", "Read", {"file_path": 5})
    expect("deny", "Read of a matching path with garbage agent fields", "Read", {"file_path": ans},
           agent_id=None, agent_type=["sandbox-answer-reader"])

print("passed" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
