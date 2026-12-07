#!/usr/bin/python3 -I
"""Offline test of tools/req-status.py (N-7): parsing, Left/After rules, order, cycles."""
# req: N-7 N-11
import importlib.util
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("rs", os.path.join(HERE, "..", "tools", "req-status.py"))
rs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rs)

fails = 0


def ok(cond, what):
    global fails
    print(("  PASS " if cond else "  FAIL ") + what)
    fails += 0 if cond else 1


def run(files, cov=None):
    with tempfile.TemporaryDirectory() as d:
        for name, text in files.items():
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write(text)
        rows, errs = rs.load(d)
        cov = {k: [("t.py:1", "offline")] for k in rows} if cov is None else cov
        return rows, rs.check(rows, errs, cov), rs.order(rows)


rows, errs, (seq, cyc) = run({
    "a.md": "| [x] | A-1 | **Done** thing |\n"
            "| [~] | A-2 | **Half** thing. **Left:** live test. **After:** B-1 |\n"
            "| [ ] | A-3 | **New** thing. Left: deferred (open.md) |\n",
    "b.md": "- [ ] B-1: **Base** Left: write code. After: A-1\n"
            "- [x] B-2: text\n",
})
ok(len(rows) == 5, "table and list rows parsed")
ok(errs == [], f"valid set has no problems ({errs})")
ok(rows["A-2"]["left"] == "live test", f"Left text cut before After ({rows['A-2']['left']!r})")
ok(rows["A-3"]["left"] == "deferred (open.md)", f"Left up to row end ({rows['A-3']['left']!r})")
ok(rows["A-2"]["title"] == "Half", "title = first bold text")
ok([k for k, _ in seq] == ["A-3", "B-1", "A-2"], f"order: ready first, done deps ignored ({seq})")
ok(cyc == [], "no cycle")

# Priorities (user 2026-12-06): 1 very high, 2 high, none normal; inherited through After.
rows, errs, (seq, cyc) = run({"a.md": "| [ ] | A-1 | **N** Left: x. |\n"
                                      "| [ ] | A-2 | **Base** Left: y. |\n"
                                      "| [ ] | A-3 | **Top** Left: z. After: A-2. Priority: 1 |\n"
                                      "| [ ] | A-4 | **Host** Left: live run. **Priority:** 2 |\n"
                                      "| [x] | A-5 | **Done** Priority: 1 |\n"})
eff = rs.effective(rows)
ok(errs == [] and rows["A-3"]["prio"] == 1 and rows["A-4"]["prio"] == 2 and rows["A-1"]["prio"] == 3,
   f"Priority: parsed, none = normal ({errs})")
ok(rows["A-3"]["left"] == "z" and rows["A-4"]["left"] == "live run", "Left cut before Priority")
ok(eff["A-2"] == 1 and eff["A-1"] == 3, "priority inherited by the row it waits for (After)")
ok([k for k, _ in seq] == ["A-2", "A-3", "A-4", "A-1"], f"order: priority first, After kept ({seq})")
# Requirements review 2026-12-06: open work written after After:/Priority: was invisible to Left.
rows, errs, _ = run({"a.md": "| [~] | A-1 | **T** Left: x. After: A-2. **Review:** C10 still open. |\n"
                             "| [ ] | A-2 | **U** Left: y. Priority: 2. hidden note |\n"
                             "| [ ] | A-3 | **V** Left: z. After: A-2. Priority: 1. |\n"})
ok(sum("text after the After:/Priority:" in e for e in errs) == 2 and not any("A-3" in e for e in errs),
   f"text after the After:/Priority: fields is a problem ({errs})")
rows, errs, _ = run({"a.md": "| [ ] | A-1 | **T** Left: x. Priority: 5 |\n"})
ok(any("Priority: 5" in e for e in errs), "unknown priority reported")
rows, errs, (seq, cyc) = run({"a.md": "| [ ] | A-1 | **B** Left: x. |\n| [ ] | A-2 | **T** Left: y. After: A-1. Priority: 1 |\n"
                                      "| [ ] | A-3 | **H** Left: z. Priority: 2 |\n| [ ] | A-4 | **N** Left: w. |\n"})
dx = rs.dot(rows, seq)
line = {k: next(l for l in dx.splitlines() if l.strip().startswith(f'"{k}" [')) for k in rows}
ok('color="#d00000", penwidth=4' in line["A-1"] and 'color="#d00000", penwidth=4' in line["A-2"]
   and 'color="#1f5fd0", penwidth=3' in line["A-3"] and "penwidth" not in line["A-4"],
   "dot: border by effective priority (thick red 1, thick blue 2, normal thin)")

rows, errs, _ = run({"a.md": "| [ ] | A-1 | **T** each row gets `Left:` and `After: A-9`. Left: real. |\n"})
ok(rows["A-1"]["left"] == "real" and rows["A-1"]["after"] == [], "Left:/After: in backticks are mentions, not fields")

rows, errs, _ = run({"a.md": "| [~] | A-1 | **No left** |\n| [x] | A-1 | dup |\n"
                             "| [!] | A-2 | Left: x. After: Z-9 |\n"})
ok(any("no 'Left:'" in e for e in errs), "open row without Left reported")
ok(any("duplicate ID A-1" in e for e in errs), "duplicate ID reported")
ok(any("unknown ID Z-9" in e for e in errs), "unknown After ID reported")

rows, errs, (seq, cyc) = run({"a.md": "| [ ] | A-1 | Left: a. After: A-2 |\n"
                                      "| [ ] | A-2 | Left: b. After: A-1 |\n"})
ok(cyc == ["A-1", "A-2"] and any("cycle" in e for e in errs), "cycle reported")

# Coverage (user 2026-12-06): [x]/[~] rows need a `req:` test or `No test:`.
rows, errs, _ = run({"a.md": "| [x] | A-1 | **T** done |\n| [~] | A-2 | **U** half. No test: needs a human. Left: x |\n"
                             "| [ ] | A-3 | **V** Left: y |\n"}, cov={"Z-9": [("tests/t.py:3", "offline")]})
unc = rs.uncovered(rows, {"Z-9": []})
ok(any("A-1 [x] has no test" in e for e in unc), "done row without a test reported")
ok(not any("A-2" in e for e in unc + errs) and rows["A-2"]["notest"] == "needs a human" and rows["A-2"]["left"] == "x",
   f"No test: reason accepted, cut before Left ({rows['A-2']['notest']!r})")
ok(not any("A-3" in e for e in unc), "open [ ] row needs no test")
ok(any("tests/t.py:3: req: unknown ID Z-9" in e for e in errs), "req: tag with an unknown ID reported")
rs.STRICT_COVERAGE = True
rows, errs, _ = run({"a.md": "| [x] | A-1 | **T** done |\n| [x] | A-2 | **W** done |\n"}, cov={"A-2": [("t.py:1", "offline")]})
rs.STRICT_COVERAGE = False
ok(any("A-1 [x] has no test" in e for e in errs) and not any("A-2" in e for e in errs), "STRICT_COVERAGE: --check reports uncovered rows")
rows, errs, _ = run({"a.md": "| [~] | A-1 | **T** x. Left: live run. No test: needs a human |\n"})
ok(rows["A-1"]["left"] == "live run" and rows["A-1"]["notest"] == "needs a human", f"Left cut before No test ({rows['A-1']['left']!r})")
with tempfile.TemporaryDirectory() as d:
    os.makedirs(os.path.join(d, "tests", "manual"))
    os.makedirs(os.path.join(d, "container"))
    for name, text in (("tests/test-a.py", "x = 1\n# req" ": A-1, B-2 \n"), ("tests/manual/README.md", "<!-- req" ": A-2 -->\n"),
                       ("container/check-x.sh", "# req" ": A-3\n"), ("container/other.sh", "# req" ": A-4\n"),
                       ("tests/notes.txt", "# req" ": A-5\n")):
        with open(os.path.join(d, name), "w") as f:
            f.write(text)
    with open(os.path.join(d, "tests", "test-b.py"), "w") as f:
        f.write("# req" ": M-15a\n")
    t = rs.tags(d)
    ok(t.pop("M-15a", None) == [("tests/test-b.py:1", "offline")], "tag with a letter-suffix ID")
    ok(t == {"A-1": [("tests/test-a.py:2", "offline")], "B-2": [("tests/test-a.py:2", "offline")],
             "A-2": [("tests/manual/README.md:1", "live")], "A-3": [("container/check-x.sh:1", "check")]},
       f"tags: by kind, only test files ({t})")

ok(rs.ranges(["S-1", "S-2", "S-3", "S-11", "G-1", "S-12", "M-15a"]) == "S-1..S-3, S-11..S-12, G-1, M-15a",
   "ID ranges compressed")

with tempfile.TemporaryDirectory() as d:
    with open(os.path.join(d, "a.md"), "w") as f:
        f.write("# Alpha things (A-*)\n| [x] | A-1 | t |\n| [~] | A-2 | Left: y |\n| [ ] | A-3 | Left: z |\n"
                "| [x] | A-4 | t |\n| [x] | A-5 | t |\n")
    with open(os.path.join(d, "open.md"), "w") as f:
        f.write("# Open questions\n")
    with open(os.path.join(d, "b.md"), "w") as f:
        f.write("# Beta\n- [x] B-1: t\n")
    with open(os.path.join(d, "README.md"), "w") as f:
        f.write("intro\n" + rs.BEGIN + "\n| old |\n" + rs.END + "\ntail\n")
    rows, errs = rs.load(d)
    cur, exp, prob = rs.index_lines(d, rows)
    ok(prob is None and cur != exp, "stale index detected")
    ok(exp[2:6] == ["| File | Subsystem | Done `[x]` | Open (each listed) |", "|---|---|---|---|",
                    "| [a.md](a.md) | Alpha things | A-1, A-4..A-5 | `[~]` A-2; `[ ]` A-3 |",
                    "| [b.md](b.md) | Beta | B-1 | |".replace("| |", "|  |")], f"index generated from files ({exp[2:6]})")
    ok(exp[6] == "| [open.md](open.md) | Open questions |  |  |" and exp[-3:] == [rs.END, "tail", ""],
       "non-requirement files last, text outside markers kept")
    ok("- `[~]` **A-2** ([a.md](a.md)). Left: y." in exp, f"open list has ID, title, Left")
    with open(os.path.join(d, "README.md"), "w") as f:
        f.write("no markers\n")
    ok(rs.index_lines(d, rows)[2] is not None, "missing markers reported")
    with open(os.path.join(d, "README.md"), "w") as f:
        f.write(rs.BEGIN + "\n" + rs.END + "\n")
    os.makedirs(os.path.join(d, "tests"))
    with open(os.path.join(d, "tests", "t.py"), "w") as f:
        f.write("# req" ": A-1 A-2 A-4 A-5 B-1\n")
    import contextlib, io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc_cov = rs.main(["--root", d, "--coverage", "--dir", d])
    ok(rc_cov == 0 and "A-1    offline" in buf.getvalue() and "0 rows without" in buf.getvalue(),
       f"--coverage: tests by kind, exit 0 when all covered; options in any order ({buf.getvalue()!r})")
    with open(os.path.join(d, "tests", "t.py"), "w") as f:
        f.write("# req" ": A-1 A-4 A-5 B-1\n")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc_cov = rs.main(["--coverage", "--dir", d, "--root", d])
    ok(rc_cov == 1 and "A-2    MISSING" in buf.getvalue(), "--coverage: MISSING row, exit 1")
    with open(os.path.join(d, "tests", "t.py"), "w") as f:
        f.write("# req" ": A-1 A-2 A-4 A-5 B-1\n")
    ok(rs.main(["--write-index", "--dir", d]) == 0 and rs.main(["--check", "--dir", d, "--root", d]) == 0
       and os.path.exists(os.path.join(d, rs.DOT)), "after --write-index, --check passes; deps.dot written")
    r = rs.load(d)[0]
    dotx = rs.dot(r, rs.order(r)[0])
    ok('"A-2" [label=' in dotx and "fillcolor=\"#ffe34d\"" in dotx and '"A-1" [label="A-1\\nt", fillcolor=\"#a8dca8\"' in dotx,
       "dot: all rows, colored by status (done pale green)")
    ok("Requirements: 6, done 4, open 2, deferred 0." in dotx, "dot: label counts")

# req: N-14
# Deferred rows [-] (N-14): Deferred: instead of Left:, hidden unless --all, own index status.
import contextlib, io


def out_of(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = rs.main(list(argv))
    return rc, buf.getvalue()


rows, errs, (seq, cyc) = run({
    "a.md": "# Alpha\n| [ ] | A-1 | **Open** Left: x. Priority: 1 |\n"
            "| [-] | A-2 | **Later** thing. **Deferred:** not before the MVP. **After:** A-1 |\n"
            "| [x] | A-3 | **Done** |\n",
    "b.md": "# Beta\n- [-] B-1: **Park** Deferred: no use yet. No test: decision\n"
            "- [ ] B-2: **Base** Left: y. After: A-1\n",
})
ok(rows["A-2"]["s"] == "-" and rows["B-1"]["s"] == "-", "deferred status parsed in both row syntaxes")
ok(rows["A-2"]["deferred"] == "not before the MVP" and rows["A-2"]["after"] == ["A-1"]
   and rows["B-1"]["deferred"] == "no use yet" and rows["B-1"]["notest"] == "decision",
   f"Deferred: text cut before After:/No test: ({rows['A-2']['deferred']!r}, {rows['B-1']['deferred']!r})")
ok(rows["A-2"]["title"] == "Later" and rows["A-2"]["left"] is None, "deferred row: title, no Left")
ok(errs == [], f"deferred row with Deferred: and After: needs no Left ({errs})")
ok([k for k, _ in seq] == ["A-1", "B-2"], f"default order hides deferred rows ({seq})")
sq = [k for k, _ in rs.order(rows, deferred=True)[0]]
ok(sorted(sq) == ["A-1", "A-2", "B-1", "B-2"] and sq.index("A-1") < sq.index("A-2"),
   f"order(deferred=True) includes them, After kept ({sq})")
ok("A-2" not in rs.effective(rows) and rs.effective(rows)["A-1"] == 1, "deferred rows have no effective priority")
rows, errs, _ = run({"a.md": "| [-] | A-1 | **Later** Left: something. |\n- [-] A-2: **Bare**\n"})
ok(sum("has no 'Deferred:'" in e for e in errs) == 2 and not any("no 'Left:'" in e for e in errs),
   f"deferred row without Deferred: reported, Left: not demanded ({errs})")
rows, errs, _ = run({"a.md": "| [-] | A-1 | **Later** Deferred: why. |\n"
                             "| [ ] | A-2 | **Open** Left: x. After: A-1 |\n"
                             "| [~] | A-3 | **Half** Left: y. After: A-1 |\n"
                             "| [x] | A-4 | **Done** After: A-1 |\n"
                             "| [-] | A-5 | **Also** Deferred: w. After: A-1 |\n"})
ok(any("A-2 [ ] waits for the deferred row A-1" in e for e in errs)
   and any("A-3 [~] waits for the deferred row A-1" in e for e in errs)
   and not any("A-4" in e or "A-5" in e for e in errs),
   f"open row waiting for a deferred row reported; done/deferred rows may ({errs})")
rows, errs, _ = run({"a.md": "| [-] | A-1 | **L** Deferred: a. After: A-2 |\n"
                             "| [-] | A-2 | **M** Deferred: b. After: A-1 |\n"})
ok(any("cycle" in e for e in errs), "cycle among deferred rows reported")
rows, errs, _ = run({"a.md": "| [-] | A-1 | **T** Deferred: why. |\n"}, cov={})
ok(not any("A-1" in e for e in rs.uncovered(rows, {})), "deferred row needs no test (like [ ])")

with tempfile.TemporaryDirectory() as d:
    with open(os.path.join(d, "a.md"), "w") as f:
        f.write("# Alpha\n| [ ] | A-1 | **Open** Left: x |\n"
                "| [-] | A-2 | **Later** Deferred: not before the MVP. After: A-1 |\n"
                "| [x] | A-3 | **Done** |\n- [-] A-4: **Park** Deferred: no use yet\n")
    with open(os.path.join(d, "README.md"), "w") as f:
        f.write(rs.BEGIN + "\n" + rs.END + "\n")
    rc, o = out_of(["--dir", d, "--root", d])
    ok(rc == 0 and "A-1" in o and "A-2" not in o and "A-4" not in o, f"list hides deferred rows ({o!r})")
    rc, o = out_of(["--all", "--dir", d, "--root", d])
    ok(rc == 0 and "[-] A-2" in o and "DEFERRED Later" in o and "Deferred: not before the MVP" in o
       and "[-] A-4" in o, f"--all lists deferred rows, marked ({o!r})")
    rc, o = out_of(["--graph", "--dir", d, "--root", d])
    ok(rc == 0 and "A_1" in o and "A_2" not in o, "--graph hides deferred rows")
    rc, o = out_of(["--graph", "--all", "--dir", d, "--root", d])
    ok(rc == 0 and "A_2[\"A-2 [-] DEFERRED Later\"]" in o and "style A_2 fill:#b39ddb" in o
       and "A_1 --> A_2" in o, f"--graph --all shows them violet, with edges ({o!r})")
    ok(out_of(["--dot", "--all", "--dir", d])[0] == 2, "--all only with the list or --graph")
    r = rs.load(d)[0]
    dotx = rs.dot(r, rs.order(r)[0])
    l2 = next(l for l in dotx.splitlines() if l.strip().startswith('"A-2" ['))
    ok('fillcolor="#b39ddb"' in l2 and 'tooltip="Deferred: not before the MVP"' in l2,
       f"dot: deferred row violet, Deferred text in the tooltip ({l2})")
    ok('"A-1" -> "A-2";' in dotx and '"A-4" [' in dotx and "open 1, deferred 2." in dotx,
       "dot: deferred rows and their edges present, counted")
    rows = rs.load(d)[0]
    _, exp, _ = rs.index_lines(d, rows)
    ok("| [a.md](a.md) | Alpha | A-3 | `[ ]` A-1; `[-]` A-2, A-4 |" in exp, f"index table: deferred as own status ({exp})")
    ok("- `[-]` **A-2** Later ([a.md](a.md)). Deferred: not before the MVP. After: A-1." in exp
       and "- `[-]` **A-4** Park ([a.md](a.md)). Deferred: no use yet." in exp
       and not any(l.startswith("- `[-]`") and "Left:" in l for l in exp),
       "index: deferred rows listed with their Deferred: text, not as open")
    ok(rs.main(["--write-index", "--dir", d]) == 0, "--write-index with deferred rows")
    rc, o = out_of(["--check", "--dir", d, "--root", d])
    ok(rc == 0 and "4 requirements, 1 open, 2 deferred, 0 problems" in o,
       f"--check summary counts deferred rows ({o!r})")
    with open(os.path.join(d, "a.md"), "a") as f:
        f.write("| [ ] | A-5 | **Bad** Left: z. After: A-4 |\n| [-] | A-6 | **NoWhy** |\n")
    rs.main(["--write-index", "--dir", d])
    rc, o = out_of(["--check", "--dir", d, "--root", d])
    ok(rc == 1 and "A-5 [ ] waits for the deferred row A-4" in o and "A-6 [-] has no 'Deferred:'" in o,
       f"--check fails on both deferred rules ({o!r})")
    os.makedirs(os.path.join(d, "tests"))
    with open(os.path.join(d, "tests", "t.py"), "w") as f:
        f.write("# req" ": A-3\n")
    rc, o = out_of(["--coverage", "--dir", d, "--root", d])
    ok(rc == 0 and "A-2" not in o and "A-4" not in o, f"--coverage skips deferred rows ({o!r})")


# N-17: the host-only tests in tests/host/ are tests too: --coverage reads their `req:` tags.
# req: N-17 N-11
with tempfile.TemporaryDirectory() as d:
    os.makedirs(os.path.join(d, "tests", "host"))
    with open(os.path.join(d, "a.md"), "w") as f:
        f.write("# Alpha\n| [x] | A-1 | **Host** only tested on the host |\n| [x] | A-2 | **Box** |\n")
    with open(os.path.join(d, "README.md"), "w") as f:
        f.write(rs.BEGIN + "\n" + rs.END + "\n")
    with open(os.path.join(d, "tests", "host", "test-h.py"), "w") as f:
        f.write("x = 1\n# req" ": A-1\n")
    with open(os.path.join(d, "tests", "test-c.py"), "w") as f:
        f.write("# req" ": A-2\n")
    t = rs.tags(d)
    ok([w for w, _ in t.get("A-1", [])] == ["tests/host/test-h.py:2"], f"N-17: tags read in tests/host/ ({t})")
    ok([w for w, _ in t.get("A-2", [])] == ["tests/test-c.py:1"], f"N-17: tests/ still read ({t})")
    rc, o = out_of(["--coverage", "--dir", d, "--root", d])
    ok(rc == 0 and "A-1" in o and "MISSING" not in o and "0 rows without" in o,
       f"N-17: --coverage: a row tested only in tests/host/ is covered ({o!r})")

print(f"=== Result: {'FAIL' if fails else 'OK'} ({fails} failed)")
sys.exit(1 if fails else 0)
