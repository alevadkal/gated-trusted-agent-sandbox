#!/usr/bin/python3 -I
# req: X-13 H-5 D-7 D-12
# Tests for host/task/task-hook (X-13). Run: python3 -I tests/test-task-hook.py
import json, os, subprocess, sys, tempfile

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "host", "task", "task-hook")
fails = 0

def run(cmd, mode="acceptEdits", cwd=None):
    data = {"tool_name": "Bash", "tool_input": {"command": cmd}, "permission_mode": mode, "cwd": cwd}
    out = subprocess.run([sys.executable, "-I", HOOK], input=json.dumps(data),
                         capture_output=True, text=True).stdout.strip()
    return json.loads(out)["hookSpecificOutput"]["permissionDecision"] if out else None

def expect(want, cmd, **kw):
    global fails
    got = run(cmd, **kw)
    ok = got == want
    fails += not ok
    print(("OK  " if ok else "FAIL"), f"{want or 'none':5} <- {cmd!r} {kw.get('mode', '')}")

with tempfile.TemporaryDirectory() as root:
    proj = os.path.join(root, "proj"); os.makedirs(os.path.join(proj, "src"))
    os.makedirs(os.path.join(root, "secret"))
    os.symlink(os.path.join(root, "secret"), os.path.join(proj, "escape"))
    c = dict(cwd=proj)
    # H-5: docker on the host always asks
    for cmd in ("docker ps", "/usr/bin/docker run -v /:/host x", "env docker ps", "bash -c 'docker ps'",
                "ls; docker ps", "docker-compose up", "podman run x", "nerdctl ps",
                "curl --unix-socket /var/run/docker.sock http://x/containers/json",
                "./sandbox.sh up", "cd /x && ./sandbox.sh down", "DOCKER_HOST=x docker ps",
                "agnt-snbx check", "cd /x && agnt-snbx up -C /y", "~/.local/bin/agnt-snbx shell", "bash -c 'agnt-snbx rm a'"):
        expect("ask", cmd, mode="auto", **c)
    expect(None, "cat container/Dockerfile", mode="auto", **c)
    # H-6: root escalation on the host always asks
    for cmd in ("sudo -k -A -- id -u", "/usr/bin/sudo id", "bash -c 'sudo id'", "ls; sudo id",
                "sudo -k -A -- true; sudo id", "su -", "pkexec id", "doas id", "run0 id", "sudoedit /etc/x",
                "echo x | sudo tee /etc/y", "env sudo id"):
        expect("ask", cmd, mode="auto", **c)
    for cmd in ("cat container/sudo/sudo_gate.py", "ls host/sudo-gate", "grep -n sudo_gate x.py",
                "journalctl --user -u agnt-snbx-sudo-gate", "ls ~/.agnt-snbx/task", "cat ~/sandboxes/a/agnt-snbx.conf",
                "grep x agnt-snbx-capture"):
        expect(None, cmd, mode="auto", **c)
    expect(None, "sandbox-task run -- sudo id", mode="auto", **c)    # inside the task container
    expect(None, "ls -la", mode="auto", **c)
    expect(None, "sandbox-task run -- docker ps", mode="auto", **c)   # inside the task container
    # run
    expect("ask", "sandbox-task run -- ls -la /work", mode="default", **c)  # review 2 F2: not auto -> ask
    expect(None, "sandbox-task run --cwd /work/inbox --timeout 60 -- sh -c 'cat x | grep y; echo $HOME'", mode="auto", **c)
    expect("ask", "sandbox-task run -- ls", mode="acceptEdits", **c)
    expect("ask", "sandbox-task run -- ls", mode="bypassPermissions", **c)
    expect("ask", "sandbox-task run -- ls", mode="plan", **c)
    expect("ask", "sandbox-task run ls", mode="auto", **c)                            # no --
    expect("ask", "sandbox-task run -- echo $(cat ~/.ssh/id_rsa)", mode="auto", **c)  # host expansion
    expect("ask", "sandbox-task run -- echo `id`", mode="auto", **c)
    expect("ask", 'sandbox-task run -- echo "$HOME"', **c)
    expect("ask", "sandbox-task run -- cat ~/.ssh/id_rsa", mode="auto", **c)          # tilde
    expect("ask", "sandbox-task run -- ls > /tmp/x", mode="auto", **c)                # redirection on host
    expect("ask", "sandbox-task run -- ls; rm -rf ~", mode="auto", **c)
    expect("ask", "sandbox-task run -- ls && curl x", mode="auto", **c)
    expect("ask", "sandbox-task run -- ls | sh", mode="auto", **c)
    expect("ask", "sandbox-task run -- ls &", mode="auto", **c)
    expect("ask", "sandbox-task run -- ls\nrm x", mode="auto", **c)
    expect("ask", "FOO=1 sandbox-task run -- ls", **c)
    expect("ask", "sandbox-task run -- cat /etc/pass*", mode="auto", **c)             # glob
    expect("ask", "sandbox-task run --evil -- ls", mode="auto", **c)
    expect(None, "./sandbox-task run -- ls", **c)                       # other program
    # put
    expect("allow", "sandbox-task put src", **c)
    expect("allow", "sandbox-task put --force ./src mysrc", **c)
    expect("allow", "sandbox-task put .", **c)
    expect("allow", "sandbox-task put src", mode="bypassPermissions", **c)
    expect("ask", "sandbox-task put src", mode="default", **c)
    expect("ask", "sandbox-task put ../secret", **c)
    expect("ask", "sandbox-task put src/../../secret", **c)
    expect("ask", "sandbox-task put escape", **c)                        # symlink outside
    expect("ask", f"sandbox-task put {root}/secret", **c)
    expect("ask", "sandbox-task put /etc", **c)
    expect("ask", "sandbox-task put ~/.ssh", **c)
    expect("ask", "sandbox-task put --all src", **c)
    expect("ask", "sandbox-task put .git", **c)
    expect("ask", "sandbox-task put src/.env.local", **c)
    expect("ask", "sandbox-task put src x y", **c)
    expect("ask", "sandbox-task put src", cwd="relative")
    # pull
    expect("allow", "sandbox-task pull main/build out1", **c)
    expect("allow", "sandbox-task pull --force inbox/x", **c)
    expect("ask", "sandbox-task pull main/build", mode="default", **c)
    os.symlink(os.path.join(root, "secret"), os.path.join(proj, "sandbox-out"))
    expect("ask", "sandbox-task pull main/build", **c)                   # sandbox-out -> outside
    # cold review 2026-12-02 (X-14)
    expect("ask", "\x1csandbox-task run -- ls", mode="auto", **c)                    # strip() differs from bash
    expect("ask", "sandbox-task run -- echo '\u00e9'", mode="auto", **c)              # non-ASCII anywhere
    expect("ask", "sandbox-task run --timeout 0 -- ls", mode="auto", **c)              # 0 = no limit in coreutils
    expect("ask", "sandbox-task run --timeout -5 -- ls", mode="auto", **c)
    expect("ask", "sandbox-task run --timeout 99999 -- ls", mode="auto", **c)
    expect(None, "sandbox-task run --timeout 3600 -- ls", mode="auto", **c)
    expect("ask", "sandbox-task put src/.aws", **c)
    expect("ask", "sandbox-task put src/server.key", **c)
    expect("ask", "sandbox-task put src/.password-store", **c)
    expect("ask", "sandbox-task pull --all x", **c)
    expect("ask", "sandbox-task put src", cwd=os.path.expanduser("~"))  # cwd too broad
    expect("ask", "sandbox-task put etc", cwd="/")
    # live test 2026-12-02: no decision in auto mode = classifier, so explicit ask
    expect("ask", "sandbox-task put /usr/share/agnt-snbx hooktest", mode="auto", **c)
    expect("ask", "cd /tmp && sandbox-task put x", mode="auto", **c)
    expect(None, "grep -n sandbox-task README.md", mode="auto", **c)
    expect("allow", "sandbox-task help", mode="default", **c)
    # D-7: exactly `agnt-snbx agent run [--model M] TOPIC TASK [-C DIR]` and `agnt-snbx fetch [-C DIR]`
    # D-12: agent run only into a sandbox whose AGENT is claude (unset = claude)
    def conf(d, text):
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "agnt-snbx.conf"), "w") as f:
            f.write("NAME=x\n" + text)
    sb_c, sb_o, sb_n = (os.path.join(root, x) for x in ("sb-claude", "sb-oc", "sb-none"))
    conf(sb_c, "AGENT=claude\n"); conf(sb_o, "AGENT=opencode\n"); os.makedirs(sb_n)
    conf(proj, "PROFILE=headless\n")
    expect("allow", "agnt-snbx agent run docs-fix 'fix the typo in README; run the tests'", mode="auto", **c)
    expect("allow", "agnt-snbx agent run docs-fix x", mode="auto", cwd=os.path.join(proj, "src"))
    expect("allow", 'agnt-snbx agent run t1 "do x" -C ' + sb_c, mode="default", **c)
    expect("allow", "agnt-snbx agent run t1 x -C ../sb-claude", mode="auto", **c)
    expect("deny", "agnt-snbx agent run t1 x -C " + sb_o, mode="auto", **c)
    expect("deny", "agnt-snbx agent run t1 x", mode="auto", cwd=sb_o)
    expect("ask", "agnt-snbx agent run t1 x -C " + sb_n, mode="auto", **c)
    expect("ask", "agnt-snbx agent run t1 x", mode="auto", cwd=root)
    # G-0d: no root rule (agnt-snbx root is gone): the word root is an ordinary topic or task word
    # req: G-0d
    expect("allow", "agnt-snbx agent run root x", mode="auto", **c)
    expect("allow", "agnt-snbx agent run t1 'why does the build need root'", mode="auto", **c)
    expect("allow", "agnt-snbx agent run t1 root -C " + sb_c, mode="default", **c)
    # --model M (user 2026-12-06): the same rules, M checked as in sandbox.sh
    expect("allow", "agnt-snbx agent run --model haiku t1 x", mode="auto", **c)
    expect("allow", "agnt-snbx agent run --model claude-sonnet-5-5 t1 'do x' -C " + sb_c, mode="default", **c)
    expect("deny", "agnt-snbx agent run --model sonnet t1 x -C " + sb_o, mode="auto", **c)
    expect("ask", "agnt-snbx agent run --model sonnet t1 x -C " + sb_n, mode="auto", **c)
    expect("ask", "agnt-snbx agent run --model sonnet t1 x", mode="plan", **c)
    for cmd in ("agnt-snbx agent run --model Sonnet t1 x", "agnt-snbx agent run --model 'a b' t1 x",
                "agnt-snbx agent run --model -x t1 x", "agnt-snbx agent run --model '' t1 x",
                "agnt-snbx agent run --model sonnet t1", "agnt-snbx agent run --model sonnet t1 a b",
                "agnt-snbx agent run --model sonnet --model haiku t1 x", "agnt-snbx agent run t1 x --model sonnet",
                "agnt-snbx agent run --model=sonnet t1 x", "agnt-snbx agent run --model sonnet t1 -C",
                "agnt-snbx agent run --model " + "a" * 65 + " t1 x", "agnt-snbx agent run --model x/y t1 x"):
        expect("ask", cmd, mode="auto", **c)
    expect("allow", "agnt-snbx fetch", mode="auto", **c)
    expect("allow", "agnt-snbx fetch -C /home/u/sandboxes/ourgame", mode="auto", **c)
    expect("ask", "agnt-snbx agent run t1 'x'", mode="plan", **c)
    for cmd in ("agnt-snbx agent run Bad 'x'", "agnt-snbx agent run t1 \"$(id)\"", "agnt-snbx agent run t1 x; id",
                "agnt-snbx agent run t1 a b", "agnt-snbx agent run t1 ''", "agnt-snbx agent run t1 -C",
                "agnt-snbx agent run t1 x -C ~/s", "agnt-snbx fetch --env", "agnt-snbx freeze", "agnt-snbx up",
                "agnt-snbx agent run t1 x | sh", "env agnt-snbx fetch", "agnt-snbx -C /x fetch"):
        expect("ask", cmd, mode="auto", **c)
    expect(None, "sandbox-task help x", **c)
    # D-7 answers (user 2026-12-06): sandbox agent text only via the sandbox-answer-reader subagent
    for cmd in ("cat sandbox-out/agent-t1-20261206-120000.txt", "head -5 ~/sb/sandbox-out/fetch-1.txt",
                "grep -r x /home/u/sb/sandbox-out/agent-x.txt", "less sandbox-out/agent-*",
                "cd /x && cat sandbox-out/fetch-2.txt", "sudo cat sandbox-out/agent-a.txt",
                "docker cp sandbox-out/agent-a.txt c:/", "sandbox-task put sandbox-out/agent-a.txt",
                "agnt-snbx fetch; cat sandbox-out/fetch-1.txt", "agnt-snbx pull-files sandbox-out/agent-x",
                "python3 -c 'print(open(\"sandbox-out/agent-a.txt\").read())'"):
        for mode in ("auto", "default", "bypassPermissions"):
            expect("deny", cmd, mode=mode, **c)
    expect("allow", "agnt-snbx agent run t1 'summarize sandbox-out/agent-old.txt'", mode="auto", **c)
    expect("deny", "agnt-snbx agent run t1 'see sandbox-out/agent-old.txt'", mode="plan", **c)  # not decided above
    expect(None, "ls sandbox-out", mode="auto", **c)
    expect(None, "ls -la sandbox-out/", mode="auto", **c)
    # review F4: any mention of sandbox-out is denied, except agnt-snbx (decided) and a plain ls
    for cmd in ("cat sandbox-out/./agent-x.txt", "cat 'sandbox-out'/agent-x.txt", 'cat "sandbox-out"/agent-x.txt',
                "cat sandbox-out/ag*", "cd sandbox-out && cat agent-x.txt", "cd sandbox-out; cat agent-x.txt",
                "cp -r sandbox-out /tmp/so", "cp -r ~/sandboxes/x/sandbox-out /tmp/so", "tar c sandbox-out",
                "ls sandbox-out; cat sandbox-out/agent-x.txt", "ls sandbox-out | xargs cat",
                "ls sandbox-out/ag*", "ls $HOME/sb/sandbox-out", "ls `pwd`/sandbox-out",
                "ls sandbox-out > /tmp/l", "ls 'sandbox-out'", "ls sandbox-out other",
                "grep -n sandbox-out README.md", "agnt-snbx put-files sandbox-out"):
        expect("deny", cmd, mode="auto", **c)
    expect("deny", "cat agent-x.txt", mode="auto", cwd=os.path.join(proj, "sandbox-out"))
    expect("deny", "cat ../x", mode="auto", cwd=os.path.join(proj, "sandbox-out", "sub"))
    expect(None, "ls -la", mode="auto", cwd=os.path.join(proj, "sandbox-out"))
    expect(None, "ls -t ~/sandboxes/x/sandbox-out", mode="auto", **c)
    expect(None, "ls -l -t --color=never /home/u/sb/sandbox-out/", mode="auto", **c)
    expect(None, "ls sandbox-out/agent-x.txt", mode="auto", **c)
    expect("allow", "agnt-snbx fetch", mode="auto", cwd=os.path.join(proj, "sandbox-out"))
    expect("allow", "agnt-snbx fetch -C /home/u/sandboxes/x/sandbox-out/..", mode="auto", **c)
    expect("deny", "agnt-snbx fetch -C ~/sandboxes/x/sandbox-out/..", mode="auto", **c)   # ~: not decided
    expect(None, "cat agent-x.txt", mode="auto", cwd=os.path.join(proj, "my-sandbox-out"))
    # other tools / garbage
    expect(None, "ls -la", **c)
    expect(None, "sandbox-task", **c)
    expect(None, "sandbox-task rm x", **c)
    expect("ask", "sandbox-task run -- echo 'unterminated", mode="auto", **c)

print("passed" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
