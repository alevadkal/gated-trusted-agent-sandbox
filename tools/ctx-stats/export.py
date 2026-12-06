#!/usr/bin/env python3
"""Export numeric usage from Claude Code transcripts (no message text) to CSV."""
import csv, glob, hashlib, json, os, sys
out = sys.argv[1]
root = os.path.expanduser("~/.claude/projects")
h = lambda s: hashlib.sha256(s.encode()).hexdigest()[:10]
rows = []
seen = set()
for path in sorted(glob.glob(root + "/**/*.jsonl", recursive=True)):
    rel = os.path.relpath(path, root)
    proj = h(rel.split(os.sep)[0])
    sub = "subagents" in rel
    fid = h(rel)
    for line in open(path, errors="replace"):
        try:
            o = json.loads(line)
        except ValueError:
            continue
        t = o.get("type"); ts = o.get("timestamp", "")
        sid = h(str(o.get("sessionId", "")))
        if t == "assistant":
            m = o.get("message") or {}
            u = m.get("usage")
            if not isinstance(u, dict):
                continue
            rid = o.get("requestId") or m.get("id") or o.get("uuid")
            if rid in seen:
                continue
            seen.add(rid)
            cc = u.get("cache_creation") or {}
            rows.append(dict(kind="request", ts=ts, project=proj, file=fid, session=sid,
                subagent=int(sub or bool(o.get("isSidechain"))), model=m.get("model", ""),
                input=u.get("input_tokens", 0) or 0, cache_read=u.get("cache_read_input_tokens", 0) or 0,
                cache_write=u.get("cache_creation_input_tokens", 0) or 0,
                cache_write_5m=cc.get("ephemeral_5m_input_tokens", 0) or 0,
                cache_write_1h=cc.get("ephemeral_1h_input_tokens", 0) or 0,
                output=u.get("output_tokens", 0) or 0, pre_tokens=""))
        elif t == "user" and not o.get("isSidechain") and not sub:
            c = (o.get("message") or {}).get("content")
            if isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
                continue
            if o.get("isMeta"):
                continue
            if o.get("uuid") in seen:
                continue
            seen.add(o.get("uuid"))
            rows.append(dict(kind="user_prompt", ts=ts, project=proj, file=fid, session=sid, subagent=0))
        elif t == "system" and o.get("subtype") == "compact_boundary":
            md = o.get("compactMetadata") or {}
            rows.append(dict(kind="compact", ts=ts, project=proj, file=fid, session=sid, subagent=int(sub),
                pre_tokens=md.get("preTokens", "")))
cols = ["kind", "ts", "project", "file", "session", "subagent", "model", "input", "cache_read",
        "cache_write", "cache_write_5m", "cache_write_1h", "output", "pre_tokens"]
with open(out, "w", newline="") as f:
    w = csv.DictWriter(f, cols, restval="", lineterminator="\n")
    w.writeheader()
    for r in sorted(rows, key=lambda r: (r["ts"], r["kind"])):
        w.writerow(r)
print(len(rows), "rows")
