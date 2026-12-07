#!/usr/bin/python3 -I
"""Open requirements and their dependency graph (N-7).

Rows in docs/requirements/*.md: table `| [s] | ID | text |` or list `- [s] ID: text`,
s = x (done), ~ (partial / not verified), space (not done), ! (blocked/contradictory),
- (deferred: consciously put off, not worked on now; N-14).
Every row that is not [x] or [-] (an open row) must say in its text:
  Left: what exactly is missing, up to `After:` or the row end;
  After: ID, ID   (optional) open requirements this one waits for; an open row must not wait
                  for a deferred row (--check).
A deferred row [-] says instead of Left:
  Deferred: why it is put off (and until when), up to `After:` or the row end; After: allowed.
  Deferred rows are hidden from the list and the Mermaid graph unless --all, listed in the index
  as their own status, violet in --dot, and need no test (like [ ]).
  Priority: 1 | 2  (optional, user 2026-12-06) 1 = very high: needed to run a single agent in a
                   sandbox; 2 = high: needs the host to be done (live runs, host setup); none =
                   normal. A row an open row of higher priority waits for (After:) gets that
                   priority too (effective priority); lists are ordered by it, then by After.
Coverage (user 2026-12-06): every [x] and [~] row is covered by a test or says why not:
  a test marks what it checks with a comment `# req: ID ID ...` right before those checks (it
  covers them up to the next tag; only for the row's main claim, not a side clause, because
  coverage is per row, yes or no) (`<!-- req: ... -->` in
  tests/manual/README.md for scripts that must not change, N-6) - tests/*.py: offline,
  tests/manual/*: live, container/check-*.sh: `check`;
  a row without a test says `No test: why` (decision/process, needs a human, ...).

Usage:
  req-status.py [--all] [--dir DIR]   list of open rows in dependency order (ready first);
                                      --all: deferred rows too, marked DEFERRED
  req-status.py --graph [--all] [--dir DIR]   the same as a Mermaid graph (open rows, After edges;
                                      --all: deferred rows too, violet, label [-] DEFERRED)
  req-status.py --dot [--dir DIR]     all rows for Graphviz (clusters = files, color = status,
                                      done rows pale green, deferred violet, tooltip = Left or
                                      Deferred): req-status.py --dot | dot -Tsvg > g.svg
  req-status.py --check [--dir DIR] [--root REPO]   exit 1 on: open row without Left:, deferred
                                      row without Deferred:, open row whose After: names a
                                      deferred row, duplicate ID,
                                      After: naming an unknown ID, a dependency cycle, a `req:`
                                      tag naming an unknown ID (uncovered rows: --coverage;
                                      an error here too with STRICT_COVERAGE, N-11), and an
                                      index (README.md table between the markers) that differs
                                      from the files
  req-status.py --coverage [--dir DIR] [--root REPO]  every [x]/[~] row: its tests by kind, or its No test: reason
  req-status.py --write-index [--dir DIR]  regenerate the index table (every *.md file,
                                      subsystem = its `# ` heading,
                                      done IDs as ranges, every open or deferred ID listed
                                      with its status; deferred rows also listed with their
                                      Deferred: text below the open ones)
                                      and the local graph deps.dot (not tracked in git)
"""
import math
import os
import re
import sys

ROW = re.compile(r"^(?:\| \[(?P<s1>[x~ !-])\] \| (?P<i1>[A-Z]+-\d+[a-z]?) \|(?P<t1>.*)"
                 r"|- \[(?P<s2>[x~ !-])\] (?P<i2>[A-Z]+-\d+[a-z]?): (?P<t2>.*))$")
ID = re.compile(r"\b[A-Z]{1,2}-\d+[a-z]?\b")
LEFT = re.compile(r"(?<!`)\*{0,2}Left:\*{0,2}\s*(.*?)\s*(?:\*{0,2}(?:After|No test|Priority|Deferred):|\|\s*$|$)")
DEFER = re.compile(r"(?<!`)\*{0,2}Deferred:\*{0,2}\s*(.*?)\s*(?:\*{0,2}(?:After|No test|Priority|Left):|\|\s*$|$)")
AFTER = re.compile(r"(?<!`)\*{0,2}After:\*{0,2}\s*([A-Z0-9a-z, -]+)")
TITLE = re.compile(r"\*\*(.+?)\*\*")
NOTEST = re.compile(r"(?<!`)\*{0,2}No test:\*{0,2}\s*(.*?)\s*(?:\*{0,2}(?:Left|After|Priority|Deferred):|\|\s*$|$)")
PRIO = re.compile(r"(?<!`)\*{0,2}Priority:\*{0,2}\s*(\S+?)[.;|]?(?:\s|$)")
NORMAL = 3
TAG = re.compile(r"(?:#|<!--)\s*req:\s*((?:[A-Z]{1,2}-\d+[a-z]?[ ,]*)+)")
KINDS = (("tests", lambda f: f.endswith(".py"), "offline"),
         ("tests/host", lambda f: f.endswith(".py"), "offline"),
         ("tests/manual", lambda f: True, "live"),
         ("container", lambda f: f.startswith("check-") and f.endswith(".sh"), "check"))


def tags(root):
    """{ID: [(file:line, kind)]} from `req:` comments in the tests; files are read as text."""
    out = {}
    for sub, want, kind in KINDS:
        d = os.path.join(root, sub)
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            path = os.path.join(d, f)
            if not os.path.isfile(path) or not want(f):
                continue
            with open(path, encoding="utf-8", errors="replace") as fh:
                for n, line in enumerate(fh, 1):
                    m = TAG.search(line)
                    if m:
                        for rid in ID.findall(m[1]):
                            out.setdefault(rid, []).append((f"{sub}/{f}:{n}", kind))
    return out


def load(d):
    rows, errs = {}, []
    for f in sorted(os.listdir(d)):
        if not f.endswith(".md"):
            continue
        with open(os.path.join(d, f), encoding="utf-8") as fh:
            for n, line in enumerate(fh, 1):
                m = ROW.match(line.rstrip("\n"))
                if not m:
                    continue
                s = m["s1"] or m["s2"]
                rid = m["i1"] or m["i2"]
                text = m["t1"] if m["t1"] is not None else m["t2"]
                where = f"{f}:{n}"
                if rid in rows:
                    errs.append(f"{where}: duplicate ID {rid} (first at {rows[rid]['where']})")
                    continue
                lm = LEFT.search(text)
                dm = DEFER.search(text)
                nm = NOTEST.search(text)
                am = AFTER.search(text)
                pm = PRIO.search(text)
                # The fields close the row: text after After:/Priority: is invisible to Left
                # (requirements review 2026-12-06: open work hidden behind After:).
                for fm in (am, pm):
                    rest = text[fm.end():] if fm else ""
                    rest = re.sub(r"\*{0,2}(?:After|Priority|No test):\*{0,2}[^|]*?(?=\*{0,2}(?:After|Priority|No test):|\|\s*$|$)", "", rest)
                    if re.sub(r"[\s.*|;]", "", rest):
                        errs.append(f"{where}: {rid} text after the After:/Priority: fields (move it before them): {rest.strip()[:50]}")
                if pm and pm[1] not in ("1", "2"):
                    errs.append(f"{where}: {rid} Priority: {pm[1]} (1 = very high, 2 = high, none = normal)")
                tm = TITLE.match(text.strip())
                rows[rid] = {
                    "id": rid, "s": s, "where": where,
                    "title": (tm[1] if tm and not tm[1].startswith("[") else
                              re.sub(r"[*`]", "", re.split(r"\*{0,2}(?:Left|Deferred):", text)[0]).strip())[:60].rstrip(" .:|"),
                    "left": lm[1].strip(" .*") if lm else None,
                    "deferred": dm[1].strip(" .*") if dm else None,
                    "after": ID.findall(am[1]) if am else [],
                    "notest": nm[1].strip(" .*") if nm else None,
                    "prio": int(pm[1]) if pm and pm[1] in ("1", "2") else NORMAL,
                }
    return rows, errs


def effective(rows):
    """Priority of each open row: its own, or the highest of the open rows waiting for it.
    Deferred rows have no priority (not worked on) and pass none on."""
    op = {k: r for k, r in rows.items() if r["s"] not in "x-"}
    eff = {k: r["prio"] for k, r in op.items()}
    changed = True
    while changed:                          # few rows: a fixed point is cheap; cycles terminate
        changed = False
        for k, r in op.items():
            for a in r["after"]:
                if a in eff and eff[k] < eff[a]:
                    eff[a], changed = eff[k], True
    return eff


def order(rows, deferred=False):
    """Open rows, Kahn order by After (only open dependencies count); among the ready rows the
    highest effective priority first. deferred=True: deferred rows [-] too (they count as
    open dependencies then). Returns (list, cycle)."""
    op = {k: r for k, r in rows.items() if r["s"] != "x" and (deferred or r["s"] != "-")}
    deps = {k: [a for a in r["after"] if a in op] for k, r in op.items()}
    eff = effective(rows)
    eff = {k: eff.get(k, NORMAL) for k in op}
    out, done = [], set()
    while len(done) < len(op):
        ready = sorted((k for k in op if k not in done and all(a in done for a in deps[k])),
                       key=lambda k: (eff[k], k))
        if not ready:
            return out, sorted(k for k in op if k not in done)
        k = ready[0]
        out.append((k, [a for a in deps[k]]))
        done.add(k)
    return out, []


# N-11: coverage becomes an error of --check once the existing tests are tagged (tech debt).
STRICT_COVERAGE = False


def uncovered(rows, cov):
    return [f"{r['where']}: {k} [{r['s']}] has no test (`# req: {k}`) and no 'No test:'"
            for k, r in rows.items() if r["s"] in "x~" and k not in cov and not r["notest"]]


def check(rows, errs, cov):
    for rid, where in sorted(cov.items()):
        if rid not in rows:
            errs.append(f"{where[0][0]}: req: unknown ID {rid}")
    if STRICT_COVERAGE:
        errs += uncovered(rows, cov)
    for k, r in rows.items():
        if r["s"] == "-":
            if not r["deferred"]:
                errs.append(f"{r['where']}: {k} [-] has no 'Deferred:' (why it is put off)")
        elif r["s"] != "x" and not r["left"]:
            errs.append(f"{r['where']}: {k} [{r['s']}] has no 'Left:'")
        for a in r["after"]:
            if a not in rows:
                errs.append(f"{r['where']}: {k} After: unknown ID {a}")
            elif r["s"] not in "x-" and rows[a]["s"] == "-":
                errs.append(f"{r['where']}: {k} [{r['s']}] waits for the deferred row {a} (After:)")
    _, cyc = order(rows, deferred=True)
    if cyc:
        errs.append("dependency cycle among: " + ", ".join(cyc))
    return errs


BEGIN = "<!-- index: generated by tools/req-status.py --write-index, do not edit -->"
END = "<!-- /index -->"
TAIL = ["history.md", "open.md"]          # non-requirement files, listed last


def ranges(ids):
    """['S-1','S-2','S-3','S-11','G-1'] -> 'S-1..S-3, S-11, G-1' (prefix order of first use)."""
    by = {}
    for i in ids:
        p, n = i.split("-")
        by.setdefault(p, []).append(n)
    out = []
    for p, ns in by.items():
        nums = sorted(int(n) for n in ns if n.isdigit())
        out += [f"{p}-{n}" for n in ns if not n.isdigit()]
        k = 0
        while k < len(nums):
            j = k
            while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
                j += 1
            out.append(f"{p}-{nums[k]}" + (f"..{p}-{nums[j]}" if j > k else ""))
            k = j + 1
    return ", ".join(out)


def table(d, rows):
    """The index table: one row per *.md file except README.md, subsystem = its `# ` heading."""
    files = {}
    for r in rows.values():
        files.setdefault(r["where"].split(":")[0], []).append(r)
    names = sorted(f for f in os.listdir(d) if f.endswith(".md") and f != "README.md")
    names = [f for f in names if f not in TAIL] + [f for f in TAIL if f in names]
    out = ["| File | Subsystem | Done `[x]` | Open (each listed) |", "|---|---|---|---|"]
    for f in names:
        with open(os.path.join(d, f), encoding="utf-8") as fh:
            head = re.sub(r"\s*\([A-Z][^)]*\)$", "", fh.readline().lstrip("# ").strip())
        rs_ = files.get(f, [])
        done = ranges([r["id"] for r in rs_ if r["s"] == "x"])
        opn = "; ".join(f"`[{c}]` " + ", ".join(r["id"] for r in rs_ if r["s"] == c)
                        for c in "!~ -" if any(r["s"] == c for r in rs_))
        out.append(f"| [{f}]({f}) | {head} | {done} | {opn} |")
    eff = effective(rows)
    out += ["", "**Priorities** (user 2026-12-06; `Priority:` in the row, inherited through `After:`; work order:",
            "`tools/req-status.py`): 1 very high - to run a single agent in a sandbox; 2 high - needs the host.", ""]
    for p, name in ((1, "very high"), (2, "high")):
        ids = [k for k, _ in order(rows)[0] if eff[k] == p]
        out.append(f"- {p} {name}: " + (", ".join(f"{k}" + ("" if rows[k]["prio"] == p else " (via After)") for k in ids) or "none"))
    out += ["", "**Open requirements** (ID, what it is, what is left; dependency order and graph:",
            "`tools/req-status.py`; local Graphviz graph: `tools/req-status.py --dot`):", ""]
    for f in names:
        for r in files.get(f, []):
            if r["s"] not in "x-":
                pr = f" Priority: {eff[r['id']]}." if eff[r["id"]] < NORMAL else ""
                out.append(f"- `[{r['s']}]` **{r['id']}** " + (r["title"] + " " if r["title"] else "") + f"([{f}]({f})). "
                           f"Left: {r['left'] or '?'}." + (f" After: {', '.join(r['after'])}." if r["after"] else "") + pr)
    dfr = [(f, r) for f in names for r in files.get(f, []) if r["s"] == "-"]
    if dfr:                                 # N-14: only when there are any (index unchanged otherwise)
        out += ["", "**Deferred requirements** (`[-]`, put off on purpose; ID, what it is, why deferred):", ""]
        for f, r in dfr:
            out.append(f"- `[-]` **{r['id']}** " + (r["title"] + " " if r["title"] else "") + f"([{f}]({f})). "
                       f"Deferred: {r['deferred'] or '?'}." + (f" After: {', '.join(r['after'])}." if r["after"] else ""))
    return out


def index_lines(d, rows):
    """README.md lines now and with the block between BEGIN and END regenerated.
    Returns (current, expected, problem) - problem is a text if the markers are missing."""
    with open(os.path.join(d, "README.md"), encoding="utf-8") as fh:
        cur = fh.read().split("\n")
    if BEGIN not in cur or END not in cur or cur.index(BEGIN) > cur.index(END):
        return cur, cur, f"README.md: index markers missing ({BEGIN} ... {END})"
    b, e = cur.index(BEGIN), cur.index(END)
    return cur, cur[:b + 1] + table(d, rows) + cur[e:], None


COLS = 3                                  # --dot: clusters per row
DOT = "deps.dot"                          # local Graphviz graph (gitignored, user 2026-12-05)
COLOR = {"x": "\"#a8dca8\"", "~": "\"#ffe34d\"", " ": "gray90", "!": "salmon", "-": "\"#b39ddb\""}


def dot(rows, seq):
    """Graphviz text: all rows grouped by file (open ones in dependency order first),
    edge = prerequisite -> dependent."""
    def q(*lines):                          # quoted dot string, lines joined by \n
        return '"' + "\\n".join(t.replace("\\", "/").replace('"', "'") for t in lines) + '"'

    def wrap(t, n=30):
        out, cur = [], ""
        for w in t.split():
            if cur and len(cur) + 1 + len(w) > n:
                out.append(cur)
                cur = w
            else:
                cur = (cur + " " + w).strip()
        return out + [cur] if cur else out

    nd = sum(1 for r in rows.values() if r["s"] == "x")
    nf = sum(1 for r in rows.values() if r["s"] == "-")
    out = ["digraph req {",
           '  rankdir=LR; node [shape=box, style="rounded,filled", fontsize=10];',
           "  label=" + q(f"Requirements: {len(rows)}, done {nd}, open {len(rows) - nd - nf}, deferred {nf}.",
                          "Green [x] done, yellow [~] partial, gray [ ] not done, red [!] blocked,",
                          "violet [-] deferred.",
                          "Border by effective priority: thick red 1 very high (single agent in a sandbox),",
                          "thick blue 2 high (needs the host), thin black normal.",
                          "Arrow A -> B: A must be done first. Hover a box: what is left.") + ";"]
    eff = effective(rows)
    keys = [k for k, _ in seq]
    keys += sorted(k for k in rows if rows[k]["s"] == "-" and k not in keys)
    keys += sorted(k for k in rows if rows[k]["s"] == "x")
    files = {}
    for k in keys:
        files.setdefault(rows[k]["where"].split(":")[0], []).append(k)
    linked = {k for k in keys for a in rows[k]["after"] if a in rows} | \
             {a for k in keys for a in rows[k]["after"] if a in rows}
    ends = []
    for n, (f, ks) in enumerate(sorted(files.items())):
        out.append(f"  subgraph cluster_{n} {{ label={q(f)}; style=dashed;")
        for k in ks:
            r = rows[k]
            tip = ("done" if r["s"] == "x" else "Deferred: " + (r["deferred"] or "?") if r["s"] == "-"
                   else "Left: " + (r["left"] or "?"))
            border = {1: ', color="#d00000", penwidth=4', 2: ', color="#1f5fd0", penwidth=3'}.get(eff.get(k), "")
            out.append(f"    {q(k)} [label={q(k, *wrap(r['title']))}, fillcolor={COLOR[r['s']]}{border}, "
                       f"tooltip={q(tip)}];")
        # Rows without any After edge all get rank 0 and stand in one long line; invisible
        # edges i -> i+w lay them out as a grid w high instead (user 2026-12-07).
        lone = [k for k in ks if k not in linked]
        w = max(1, math.ceil(math.sqrt(len(lone) / 2)))
        out += [f"    {q(a)} -> {q(b)} [style=invis];" for a, b in zip(lone, lone[w:])]
        out.append("  }")
        ends.append((ks[0], (lone or ks)[-1]))
    # Clusters would stack in one tall column: invisible edges from cluster i to cluster i+per
    # put them in COLS columns side by side (user 2026-12-07).
    per = math.ceil(len(ends) / COLS)
    out += [f"  {q(a[1])} -> {q(b[0])} [style=invis];" for a, b in zip(ends, ends[per:])]
    for k in keys:
        out += [f"  {q(a)} -> {q(k)};" for a in rows[k]["after"] if a in rows]
    out.append("}")
    return "\n".join(out)


def main(argv):
    opt = {"--dir": "docs/requirements", "--root": None}
    for o in opt:
        if o in argv:
            i = argv.index(o)
            if i + 1 >= len(argv):
                print(__doc__)
                return 2
            opt[o] = argv[i + 1]
            del argv[i:i + 2]
    show_all = "--all" in argv
    argv = [a for a in argv if a != "--all"]
    d = opt["--dir"]
    root = opt["--root"] or os.path.join(d, "..", "..")     # the repo: tests/, container/
    mode = argv[0] if argv else "list"
    if mode not in ("list", "--graph", "--dot", "--check", "--coverage", "--write-index") or len(argv) > 1 \
            or (show_all and mode not in ("list", "--graph")):
        print(__doc__)
        return 2
    rows, errs = load(d)
    seq, cyc = order(rows)
    cov = tags(root)
    vis = order(rows, deferred=True)[0] if show_all else seq     # --all: deferred rows too
    if mode == "--write-index":
        cur, exp, prob = index_lines(d, rows)
        if prob:
            print(prob)
            return 1
        with open(os.path.join(d, "README.md"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(exp))
        with open(os.path.join(d, DOT), "w", encoding="utf-8") as fh:
            fh.write(dot(rows, seq) + "\n")
        return 0
    if mode == "--check":
        errs = check(rows, errs, cov)
        cur, exp, prob = index_lines(d, rows)
        if prob:
            errs.append(prob)
        elif cur != exp:
            errs.append("README.md: index is stale (run tools/req-status.py --write-index)")
        for e in errs:
            print(e)
        n = sum(1 for r in rows.values() if r["s"] not in "x-")
        nf = sum(1 for r in rows.values() if r["s"] == "-")
        print(f"{len(rows)} requirements, {n} open, {nf} deferred, {len(errs)} problems")
        return 1 if errs else 0
    if mode == "--coverage":
        miss = 0
        for k in sorted(rows, key=lambda k: rows[k]["where"]):
            r = rows[k]
            if r["s"] not in "x~":
                continue
            if k in cov:
                kinds = sorted({kd for _, kd in cov[k]})
                files = sorted({w.rsplit(":", 1)[0] for w, _ in cov[k]})
                print(f"[{r['s']}] {k:6} {'+'.join(kinds):18} {', '.join(files)}")
            elif r["notest"]:
                print(f"[{r['s']}] {k:6} {'no test':18} {r['notest']}")
            else:
                miss += 1
                print(f"[{r['s']}] {k:6} {'MISSING':18} {r['title']}")
        print(f"{miss} rows without a test or a No test: reason")
        return 1 if miss else 0
    if mode == "--dot":
        print(dot(rows, seq))
        return 0
    if mode == "--graph":
        print("graph TD")
        for k, deps in vis:
            r = rows[k]
            label = f"{k} [{r['s']}] {'DEFERRED ' if r['s'] == '-' else ''}{r['title']}".replace('"', "'")
            print(f'  {k.replace("-", "_")}["{label}"]')
            if r["s"] == "-":
                print(f'  style {k.replace("-", "_")} fill:#b39ddb')
            for a in deps:
                print(f'  {a.replace("-", "_")} --> {k.replace("-", "_")}')
        return 0
    eff = effective(rows)
    for k, deps in vis:
        r = rows[k]
        tail = f"  after {', '.join(deps)}" if deps else "  (ready)"
        if r["s"] == "-":
            print(f"   [-] {k:6} {r['where']:24} DEFERRED {r['title']}{tail}")
            print(f"         Deferred: {r['deferred'] or '(missing)'}")
            continue
        pr = {1: "P1", 2: "P2"}.get(eff[k], "  ")
        print(f"{pr} [{r['s']}] {k:6} {r['where']:24} {r['title']}{tail}")
        print(f"         Left: {r['left'] or '(missing)'}")
    if cyc:
        print("CYCLE: " + ", ".join(cyc))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
