#!/usr/bin/python3 -I
# Offline test of the compose side of N-4 (row text, process rule N-15): the dev and task
# containers run with `security_opt: [no-new-privileges]`. No yaml module: the service blocks
# of the compose files are read as text. The overlays (compose.display.yaml, compose.auth.yaml)
# must not take it away (a `security_opt` there must keep it).
# Usage: python3 -I tests/test-no-new-privileges.py
# req: N-4
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
fails = 0


def check(name, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + ("" if cond or not detail else "  [" + detail + "]"))
    fails += not cond


def service(path, name):
    """Text of service `name` (lines indented deeper than the service key), or None."""
    lines = open(os.path.join(ROOT, path), encoding="utf-8").read().splitlines()
    out, inside = [], False
    for ln in lines:
        if re.match(r"^  " + re.escape(name) + r":\s*(#.*)?$", ln):
            inside = True
            continue
        if inside:
            if re.match(r"^\S", ln) or re.match(r"^  \S", ln):
                break
            out.append(ln)
    return "\n".join(out) if inside else None


def security_opts(text):
    """Values of security_opt: flow list or block list; comments dropped."""
    text = "\n".join(re.sub(r"\s#.*$", "", l) for l in text.splitlines())
    m = re.search(r"^    security_opt:\s*\[(.*?)\]", text, re.M)
    if m:
        return [x.strip().strip("\"'") for x in m.group(1).split(",") if x.strip()]
    m = re.search(r"^    security_opt:\s*\n((?:      -.*\n?)+)", text, re.M)
    if m:
        return [l.strip()[1:].strip().strip("\"'") for l in m.group(1).splitlines()]
    return []


NNP = {"no-new-privileges", "no-new-privileges:true", "no-new-privileges=true"}
for path, svc in (("compose.yaml", "dev"), ("compose.task.yaml", "task")):
    text = service(path, svc)
    check(f"{path}: service {svc} exists", text is not None)
    if text is not None:
        opts = security_opts(text)
        check(f"{path}: service {svc} has security_opt no-new-privileges", bool(NNP & set(opts)), repr(opts))

# an overlay that sets security_opt for dev must keep it (compose appends lists, but a
# `!override` tag would replace them)
for path in ("compose.display.yaml", "compose.auth.yaml"):
    text = service(path, "dev")
    if text is not None and "security_opt" in text:
        check(f"{path}: security_opt of dev keeps no-new-privileges", bool(NNP & set(security_opts(text))))
    check(f"{path}: security_opt is not replaced (!override/!reset)",
          not re.search(r"security_opt:\s*!(override|reset)", open(os.path.join(ROOT, path)).read()))

print("RESULT: " + ("all passed" if fails == 0 else f"{fails} failed"))
sys.exit(1 if fails else 0)
