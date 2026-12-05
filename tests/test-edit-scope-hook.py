#!/usr/bin/python3 -I
# Tests for host/task/edit-scope-hook (H-4). Run: python3 -I tests/test-edit-scope-hook.py
import json, os, subprocess, sys, tempfile

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "host", "task", "edit-scope-hook")
fails = 0

def run(tool, ti, project, cwd=None):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    if project:
        env["CLAUDE_PROJECT_DIR"] = project
    data = {"tool_name": tool, "tool_input": ti, "cwd": cwd or project}
    out = subprocess.run([sys.executable, "-I", HOOK], input=json.dumps(data), env=env,
                         capture_output=True, text=True).stdout.strip()
    return json.loads(out)["hookSpecificOutput"]["permissionDecision"] if out else None

def expect(want, tool, ti, project, **kw):
    global fails
    got = run(tool, ti, project, **kw)
    fails += got != want
    print(("OK  " if got == want else "FAIL"), f"{want or 'none':4} <- {tool} {ti}")

with tempfile.TemporaryDirectory(dir=os.path.expanduser("~")) as root:
    proj = os.path.join(root, "proj"); os.makedirs(proj)
    os.symlink(os.path.expanduser("~"), os.path.join(proj, "home"))
    expect(None, "Edit", {"file_path": f"{proj}/a.c"}, proj)
    expect(None, "Write", {"file_path": f"{proj}/new/dir/b.c"}, proj)
    expect(None, "NotebookEdit", {"notebook_path": f"{proj}/n.ipynb"}, proj)
    expect(None, "Write", {"file_path": f"/tmp/claude-{os.getuid()}/x"}, proj)
    expect("ask", "Edit", {"file_path": os.path.expanduser("~/.bashrc")}, proj)
    expect("ask", "Write", {"file_path": os.path.expanduser("~/.claude/settings.json")}, proj)
    expect("ask", "Edit", {"file_path": f"{proj}/../x"}, proj)
    expect("ask", "Edit", {"file_path": f"{proj}/home/.bashrc"}, proj)     # symlink out
    expect("ask", "Edit", {"file_path": "/etc/hosts"}, proj)
    expect("ask", "Edit", {"file_path": "rel.txt"}, proj)                 # relative
    expect("ask", "Edit", {}, proj)                                       # no path
    expect("ask", "Edit", {"file_path": f"{proj}/a"}, "")                 # no project
    expect("ask", "Edit", {"file_path": f"{proj}x/a"}, proj)              # prefix trick
    expect(None, "Bash", {"command": "echo"}, proj)
    expect(None, "Read", {"file_path": "/etc/passwd"}, proj)

print("passed" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
