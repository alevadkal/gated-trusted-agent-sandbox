#!/usr/bin/env python3
"""Analyze Claude Code context usage exported by export.py (requirement O-9).

Usage: analyze.py USAGE_CSV OUT_DIR

Input CSV columns: kind,ts,project,file,session,subagent,model,input,
cache_read,cache_write,cache_write_5m,cache_write_1h,output,pre_tokens
  kind = request | user_prompt | compact; numbers only, ids are hashes.
  Context size of a request = input + cache_read + cache_write.
  subagent=1 rows are separate contexts (one per file).

Produces PNG charts and summary.md in OUT_DIR:
  1. context size vs request index per main session, one line per segment
     between compacts; overlay of all segments aligned at segment start
  2. tokens added per request vs context size (growth rate, smoothed)
  3. API cost per request vs context size, split by price component
  4. compact model: cost per user prompt vs compact threshold C, optimum
     and its sensitivity
  plus subagent vs main cost share and the effect of time gaps (cache expiry).

Needs matplotlib and numpy (pip install --user matplotlib numpy, or a venv).
"""

import bisect
import csv
import math
import os
import statistics
import sys
from collections import defaultdict
from datetime import datetime

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

# --- Prices -----------------------------------------------------------------
# Official Anthropic API prices, USD per million tokens.
# Source: https://platform.claude.com/docs/en/about-claude/pricing
#   (redirect from https://docs.claude.com/en/docs/about-claude/pricing),
#   fetched 2026-12-06.
# Opus 5.5 / Sonnet 5.5: full 1M context at standard price (no long tier).
# Haiku 5.5: higher tier when the prompt (input + cache read + cache write)
#   exceeds 100,000 tokens; the whole request is priced at that tier.
# Columns: input, cache_write_5m, cache_write_1h, cache_read, output.
PRICES_URL = "https://platform.claude.com/docs/en/about-claude/pricing"
PRICES_DATE = "2026-12-06"
PRICES = {
    # model: [(prompt_tokens_upper_bound, (in, w5m, w1h, read, out)), ...]
    "claude-opus-5-5": [(math.inf, (4.00, 5.00, 8.00, 0.20, 20.00))],
    "claude-sonnet-5-5": [(math.inf, (2.00, 2.50, 4.00, 0.10, 10.00))],
    "claude-haiku-5-5": [
        (100_000, (0.10, 0.125, 0.20, 0.01, 0.50)),
        (math.inf, (0.50, 0.625, 1.00, 0.05, 2.50)),
    ],
}
COMPONENTS = ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output")
MAIN_MODEL = "claude-opus-5-5"


def price_row(model, prompt_tokens):
    tiers = PRICES.get(model)
    if tiers is None:
        return None
    for bound, row in tiers:
        if prompt_tokens <= bound:
            return row
    return tiers[-1][1]


def cost_parts(model, inp, w5, w1, rd, out):
    """Return dict component -> USD for one request (None if model unknown)."""
    row = price_row(model, inp + w5 + w1 + rd)
    if row is None:
        return None
    toks = (inp, w5, w1, rd, out)
    return {c: t * p / 1e6 for c, t, p in zip(COMPONENTS, toks, row)}


# --- Loading ----------------------------------------------------------------
def ival(s):
    return int(s) if s not in ("", None) else 0


def parse_ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


class Req:
    __slots__ = ("ts", "model", "inp", "rd", "w", "w5", "w1", "out", "ctx", "cost", "parts", "gap")

    def __init__(self, row):
        self.ts = parse_ts(row["ts"])
        self.model = row["model"]
        self.inp = ival(row["input"])
        self.rd = ival(row["cache_read"])
        self.w = ival(row["cache_write"])
        self.w5 = ival(row["cache_write_5m"])
        self.w1 = ival(row["cache_write_1h"])
        # If the 5m/1h split is missing, count the write as 5m.
        if self.w and not (self.w5 or self.w1):
            self.w5 = self.w
        self.out = ival(row["output"])
        self.ctx = self.inp + self.rd + self.w
        self.parts = cost_parts(self.model, self.inp, self.w5, self.w1, self.rd, self.out)
        self.cost = sum(self.parts.values()) if self.parts else 0.0
        self.gap = None


def load(path):
    rows = list(csv.DictReader(open(path, newline="")))
    main = defaultdict(list)  # (session, file) -> list of events
    subs = defaultdict(list)  # file -> list of Req
    prompts = defaultdict(set)  # session -> set of ts (dedup)
    unknown = defaultdict(int)
    for row in rows:
        kind = row["kind"]
        sub = row["subagent"] == "1"
        if kind == "request":
            if row["model"] == "<synthetic>" or not row["model"]:
                continue
            r = Req(row)
            if r.parts is None:
                unknown[row["model"]] += 1
            if sub:
                subs[row["file"]].append(r)
            else:
                main[(row["session"], row["file"])].append(("request", r))
        elif kind == "compact" and not sub:
            main[(row["session"], row["file"])].append(
                ("compact", (parse_ts(row["ts"]), ival(row["pre_tokens"])))
            )
        elif kind == "user_prompt" and not sub:
            main[(row["session"], row["file"])].append(("user_prompt", parse_ts(row["ts"])))
    for k in main:
        main[k].sort(key=lambda e: e[1].ts if e[0] == "request" else (e[1][0] if e[0] == "compact" else e[1]))
    for k in subs:
        subs[k].sort(key=lambda r: r.ts)
    return main, subs, unknown


class Segment:
    def __init__(self, key, idx):
        self.key = key
        self.idx = idx
        self.reqs = []
        self.prompts = 0
        self.ends_with_compact = None  # pre_tokens if ended by a compact


def segments_of(main):
    """Split each main context into segments at compacts.

    user_prompt rows with the same ts are counted once; user_prompt rows
    within 2 s of a compact are the compact command / injected summary and
    are not counted as prompts.
    """
    segs = []
    for key, events in main.items():
        cts = [e[1][0] for e in events if e[0] == "compact"]
        seg = Segment(key, 0)
        seen = set()
        for kind, val in events:
            if kind == "request":
                seg.reqs.append(val)
            elif kind == "user_prompt":
                if val in seen or any(abs(val - c) < 2.0 for c in cts):
                    continue
                seen.add(val)
                seg.prompts += 1
            else:
                seg.ends_with_compact = val[1]
                segs.append(seg)
                seg = Segment(key, seg.idx + 1)
        segs.append(seg)
    segs = [s for s in segs if s.reqs]
    for s in segs:
        prev = None
        for r in s.reqs:
            r.gap = None if prev is None else r.ts - prev
            prev = r.ts
    return segs


# --- Helpers ----------------------------------------------------------------
def binned(xs, ys, edges, fn=np.median, min_n=5):
    xs = np.asarray(xs, float)
    ys = np.asarray(ys, float)
    cx, cy, cn = [], [], []
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (xs >= lo) & (xs < hi)
        if m.sum() >= min_n:
            cx.append((lo + hi) / 2)
            cy.append(fn(ys[m]))
            cn.append(int(m.sum()))
    return np.array(cx), np.array(cy), np.array(cn)


def kt(x):
    return "%.0fK" % (x / 1000)


def usd(x):
    return "$%.2f" % x


# --- Analysis ---------------------------------------------------------------
def chart_sessions(segs, out):
    files = []
    by_key = defaultdict(list)
    for s in segs:
        by_key[s.key].append(s)
    for n, (key, ss) in enumerate(sorted(by_key.items(), key=lambda kv: -sum(len(s.reqs) for s in kv[1]))):
        fig, ax = plt.subplots(figsize=(11, 5))
        base = 0
        for s in ss:
            x = np.arange(base, base + len(s.reqs))
            ax.plot(x, [r.ctx / 1000 for r in s.reqs], lw=1)
            if s.ends_with_compact:
                ax.axvline(base + len(s.reqs) - 0.5, color="0.6", ls=":", lw=0.8)
            base += len(s.reqs)
        ax.set_xlabel("main-context request index (dotted = compact)")
        ax.set_ylabel("context size, K tokens")
        ax.set_title("Session %s: context size per request, %d segments" % (key[0], len(ss)))
        ax.grid(alpha=0.3)
        fn = "1-session-%d-%s.png" % (n + 1, key[0])
        fig.tight_layout()
        fig.savefig(os.path.join(out, fn), dpi=110)
        plt.close(fig)
        files.append(fn)

    fig, ax = plt.subplots(figsize=(11, 6))
    for s in segs:
        if len(s.reqs) < 5:
            continue
        ax.plot(range(len(s.reqs)), [r.ctx / 1000 for r in s.reqs], lw=0.8, alpha=0.6)
    ax.set_xlabel("request index within segment")
    ax.set_ylabel("context size, K tokens")
    ax.set_title("All main-context segments aligned at segment start")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "1-overlay.png"), dpi=110)
    plt.close(fig)
    files.append("1-overlay.png")
    return files


def growth_data(segs):
    """(ctx_before, tokens added by the next request) within segments."""
    xs, ys = [], []
    for s in segs:
        for a, b in zip(s.reqs, s.reqs[1:]):
            xs.append(a.ctx)
            ys.append(b.ctx - a.ctx)
    return np.array(xs, float), np.array(ys, float)


def growth_curve(xs, ys, step=10_000):
    """Smoothed growth: trimmed mean per bin (drop top/bottom 5%), rolling over 3 bins."""
    edges = np.arange(0, max(xs.max(), step) + step, step)

    def tmean(v):
        v = np.sort(v)
        k = int(len(v) * 0.05)
        return v[k:len(v) - k].mean() if len(v) > 2 * k else v.mean()

    cx, cy, cn = binned(xs, ys, edges, fn=tmean, min_n=8)
    cm = cy.copy()
    for i in range(len(cy)):
        lo, hi = max(0, i - 1), min(len(cy), i + 2)
        cm[i] = np.average(cy[lo:hi], weights=cn[lo:hi])
    return cx, cm, cn, edges


def chart_growth(xs, ys, out):
    cx, cm, cn, edges = growth_curve(xs, ys)
    _, med, _ = binned(xs, ys, edges, min_n=8)
    fig, ax = plt.subplots(figsize=(11, 6))
    ax.scatter(xs / 1000, ys / 1000, s=4, alpha=0.25, color="0.4", label="request pairs")
    ax.plot(cx / 1000, cm / 1000, color="C3", lw=2, label="trimmed mean, 10K bins, smoothed")
    ax.plot(cx / 1000, med / 1000, color="C0", lw=1.5, ls="--", label="median per bin")
    ax.set_ylim(-5, max(10, np.percentile(ys, 99) / 1000))
    ax.set_xlabel("context size before the request, K tokens")
    ax.set_ylabel("tokens added by next request, K")
    ax.set_title("Context growth rate vs context size (main contexts)")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig(os.path.join(out, "2-growth.png"), dpi=110)
    plt.close(fig)
    return cx, cm, cn, med


def chart_cost(segs, out):
    reqs = [r for s in segs for r in s.reqs if r.parts]
    xs = np.array([r.ctx for r in reqs], float)
    edges = np.arange(0, xs.max() + 20_000, 20_000)
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(14, 6))
    a1.scatter(xs / 1000, [r.cost for r in reqs], s=4, alpha=0.3, color="0.4")
    cx, cy, _ = binned(xs, [r.cost for r in reqs], edges, fn=np.mean)
    a1.plot(cx / 1000, cy, color="C3", lw=2, label="mean per 20K bin")
    a1.set_xlabel("context size, K tokens")
    a1.set_ylabel("USD per request")
    a1.set_title("Cost per request vs context size (main)")
    a1.set_ylim(0, np.percentile([r.cost for r in reqs], 99.5))
    a1.grid(alpha=0.3)
    a1.legend()
    bottom = None
    for c in COMPONENTS:
        bx, by, _ = binned(xs, [r.parts[c] for r in reqs], edges, fn=np.mean)
        if bottom is None:
            bottom = np.zeros_like(by)
        a2.bar(bx / 1000, by, width=18, bottom=bottom, label=c)
        bottom = bottom + by
    a2.set_xlabel("context size, K tokens")
    a2.set_ylabel("mean USD per request")
    a2.set_title("Mean cost per request by price component")
    a2.legend()
    a2.grid(alpha=0.3, axis="y")
    fig.tight_layout()
    fig.savefig(os.path.join(out, "3-cost.png"), dpi=110)
    plt.close(fig)
    return cx, cy


# --- Compact model ----------------------------------------------------------
class Model:
    """Simulate one long stream of main-context work with compacts at C.

    Each request: reads the previous context from cache, writes the tokens
    added since then (1h cache write, as observed), pays output tokens.
    Growth per request g(c) comes from the data (smoothed curve); the work
    done by a request is assumed independent of context size, so the cost
    per user prompt = cost per request * requests per prompt.
    Compact at C: one request reading C from cache and writing a summary of
    `summary_out` output tokens; then the context restarts at `post` tokens,
    of which `prefix` (system prompt/tools) is read from cache and the rest
    written again (1h).
    """

    def __init__(self, gx, gy, prefix, post, summary_out, out_per_req,
                 reqs_per_prompt, prices, write_col=2):
        self.gx, self.gy = gx, gy
        self.prefix, self.post = prefix, post
        self.summary_out = summary_out
        self.out_per_req = out_per_req
        self.rpp = reqs_per_prompt
        self.p = prices  # (in, w5, w1, read, out) per MTok
        self.wc = write_col

    def g(self, c):
        return float(np.interp(c, self.gx, self.gy))

    def run(self, C, n_req=20_000):
        p = self.p
        rd, wr, ou = p[3] / 1e6, p[self.wc] / 1e6, p[4] / 1e6
        cost = 0.0
        ctx = self.post
        cost += self.prefix * rd + (self.post - self.prefix) * wr + self.out_per_req * ou
        compacts = 0
        for _ in range(n_req - 1):
            if ctx >= C:
                cost += ctx * rd + self.summary_out * ou  # the compact request
                ctx = self.post
                cost += self.prefix * rd + (self.post - self.prefix) * wr + self.out_per_req * ou
                compacts += 1
                continue
            add = max(self.g(ctx), 0.0)
            cost += ctx * rd + add * wr + self.out_per_req * ou
            ctx += add
        return cost / n_req * self.rpp, compacts

    def best(self, grid):
        vals = [self.run(C)[0] for C in grid]
        i = int(np.argmin(vals))
        return grid[i], vals[i], vals


def flat_range(grid, vals, tol=0.05):
    m = min(vals)
    ok = [C for C, v in zip(grid, vals) if v <= m * (1 + tol)]
    return min(ok), max(ok)


def chart_model(grid, curves, out):
    fig, ax = plt.subplots(figsize=(11, 6))
    for label, vals in curves:
        ax.plot(np.array(grid) / 1000, vals, label=label, lw=2 if label == "base" else 1)
    ax.set_xlabel("compact threshold C, K tokens")
    ax.set_ylabel("model USD per user prompt (main context)")
    ax.set_title("Compact threshold model: cost per user prompt vs C")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "4-compact-model.png"), dpi=110)
    plt.close(fig)


# --- Gaps / cache expiry ----------------------------------------------------
GAP_BINS = [(0, 300, "<5m"), (300, 3600, "5m-1h"), (3600, math.inf, ">1h")]


def gap_stats(segs):
    """Per gap bin: count, share of 'cache miss' requests (cache write >= 50%
    of context), mean cost, and extra cost vs reading the missed part."""
    res = []
    for lo, hi, name in GAP_BINS:
        rs = [r for s in segs for r in s.reqs if r.gap is not None and lo <= r.gap < hi and r.parts]
        if not rs:
            res.append((name, 0, 0.0, 0.0, 0.0))
            continue
        miss = [r for r in rs if r.w >= 0.5 * r.ctx]
        extra = 0.0
        for r in miss:
            row = price_row(r.model, r.ctx)
            # what the write would have cost as a cache read
            extra += r.w5 * (row[1] - row[3]) / 1e6 + r.w1 * (row[2] - row[3]) / 1e6
        res.append((name, len(rs), len(miss) / len(rs), statistics.mean(r.cost for r in rs), extra))
    return res


def chart_gaps(segs, out):
    rs = [r for s in segs for r in s.reqs if r.gap is not None and r.gap > 0]
    fig, ax = plt.subplots(figsize=(11, 6))
    ax.scatter([r.gap / 60 for r in rs], [r.w / max(r.ctx, 1) for r in rs], s=5, alpha=0.4)
    ax.set_xscale("log")
    for x, lab in ((5, "5m"), (60, "1h")):
        ax.axvline(x, color="C3", ls=":")
        ax.text(x, 1.02, lab, color="C3")
    ax.set_xlabel("pause before request, minutes (log)")
    ax.set_ylabel("cache write / context size")
    ax.set_title("Cache rewrite after pauses (main contexts)")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "5-gaps.png"), dpi=110)
    plt.close(fig)


# --- Main -------------------------------------------------------------------
def main(argv):
    if len(argv) != 3:
        sys.stderr.write(__doc__)
        return 2
    path, out = argv[1], argv[2]
    os.makedirs(out, exist_ok=True)
    main_ctx, subs, unknown = load(path)
    segs = segments_of(main_ctx)
    L = []  # summary lines

    all_main = [r for s in segs for r in s.reqs]
    all_sub = [r for rs in subs.values() for r in rs]
    cost_main = sum(r.cost for r in all_main)
    cost_sub = sum(r.cost for r in all_sub)
    prompts = sum(s.prompts for s in segs)
    compacts = [s.ends_with_compact for s in segs if s.ends_with_compact]

    L.append("# Context usage analysis (O-9)")
    L.append("")
    L.append("Input: `%s`. Prices: %s (fetched %s), see PRICES in analyze.py."
             % (os.path.basename(path), PRICES_URL, PRICES_DATE))
    if unknown:
        L.append("Requests with unpriced models (cost 0): %s" % dict(unknown))
    L.append("")
    L.append("## Totals")
    L.append("")
    L.append("- main contexts: %d, segments: %d, compacts: %d, requests: %d, user prompts: %d"
             % (len(main_ctx), len(segs), len(compacts), len(all_main), prompts))
    L.append("- subagent contexts: %d, requests: %d" % (len(subs), len(all_sub)))
    tot = cost_main + cost_sub
    L.append("- API-equivalent cost: total %s; main %s (%.0f%%), subagents %s (%.0f%%)"
             % (usd(tot), usd(cost_main), 100 * cost_main / tot, usd(cost_sub), 100 * cost_sub / tot))
    by_model = defaultdict(float)
    for r in all_sub:
        by_model[r.model] += r.cost
    L.append("- subagent cost by model: " + ", ".join("%s %s" % (m, usd(c)) for m, c in sorted(by_model.items())))
    comp = defaultdict(float)
    for r in all_main + all_sub:
        if r.parts:
            for c, v in r.parts.items():
                comp[c] += v
    L.append("- cost by component: " + ", ".join("%s %.0f%%" % (c, 100 * comp[c] / tot) for c in COMPONENTS))
    if prompts:
        L.append("- main cost per user prompt: %s; requests per prompt: %.1f"
                 % (usd(cost_main / prompts), len(all_main) / prompts))
    if compacts:
        L.append("- context at compact: median %s, range %s..%s"
                 % (kt(statistics.median(compacts)), kt(min(compacts)), kt(max(compacts))))
    L.append("")

    # 1. charts per session
    files = chart_sessions(segs, out)

    # 2. growth
    gx_raw, gy_raw = growth_data(segs)
    gx, gy, gn, gmed = chart_growth(gx_raw, gy_raw, out)
    L.append("## Growth rate (tokens added per request, main contexts; 2-growth.png)")
    L.append("")
    L.append("| context | requests | smoothed mean added | median added |")
    L.append("|---|---|---|---|")
    for x, y, n, md in zip(gx, gy, gn, gmed):
        if int(x) % 20_000 == 5_000 or x < 100_000:
            L.append("| %s | %d | %.1fK | %.1fK |" % (kt(x), n, y / 1000, md / 1000))
    bands = [(0, 60_000), (60_000, 110_000), (110_000, 200_000), (200_000, 400_000)]
    bl = []
    for lo, hi in bands:
        m = (gx_raw >= lo) & (gx_raw < hi)
        if m.sum():
            bl.append("%s-%s: mean %.1fK, median %.1fK (n=%d)"
                      % (kt(lo), kt(hi), gy_raw[m].mean() / 1000, np.median(gy_raw[m]) / 1000, m.sum()))
    L.append("")
    L.append("Bands (raw): " + "; ".join(bl) + ".")
    L.append("")

    # 3. cost vs context
    cx, cy = chart_cost(segs, out)
    L.append("## Cost per request vs context (main; 3-cost.png)")
    L.append("")
    L.append("Mean USD per request by context: " + ", ".join(
        "%s %s" % (kt(x), usd(y)) for x, y in zip(cx, cy) if int(x) % 40_000 == 10_000) + ".")
    L.append("")

    # 4. compact model
    first = [s.reqs[0] for s in segs if s.idx > 0]
    post = statistics.median(r.ctx for r in first) if first else 60_000
    prefix = statistics.median(r.rd for r in first) if first else 24_000
    opus = [r for r in all_main if r.model == MAIN_MODEL]
    out_req = statistics.mean(r.out for r in opus)
    rpp = len(all_main) / prompts if prompts else 1.0
    summary_out = max(post - prefix, 1000)  # upper bound: the whole restored part is generated
    w1 = sum(r.w1 for r in all_main)
    w5 = sum(r.w5 for r in all_main)
    wcol = 2 if w1 >= w5 else 1
    pr = PRICES[MAIN_MODEL][0][1]
    grid = list(range(70_000, 400_001, 10_000))
    base = Model(gx, gy, prefix, post, summary_out, out_req, rpp, pr, wcol)
    bC, bV, bvals = base.best(grid)
    flo, fhi = flat_range(grid, bvals)
    cur = statistics.median(compacts) if compacts else None
    curves = [("base", bvals)]
    sens = []

    def variant(label, **kw):
        args = dict(gx=gx, gy=gy, prefix=prefix, post=post, summary_out=summary_out,
                    out_per_req=out_req, reqs_per_prompt=rpp, prices=pr, write_col=wcol)
        args.update(kw)
        m = Model(**args)
        C, V, vals = m.best(grid)
        curves.append((label, vals))
        sens.append((label, C, V, flat_range(grid, vals)))

    pfirst = sorted(r.ctx for r in first) or [post]
    p25 = pfirst[len(pfirst) // 4]
    p75 = pfirst[(3 * len(pfirst)) // 4]
    variant("post-compact size p25 %s" % kt(p25), post=p25)
    variant("post-compact size p75 %s" % kt(p75), post=p75)
    variant("summary output 10K", summary_out=10_000)
    variant("growth x0.7", gy=gy * 0.7)
    variant("growth x1.3", gy=gy * 1.3)
    gflat = np.where(gx > 110_000, gy[np.searchsorted(gx, 110_000) - 1] if (gx > 110_000).any() else gy, gy)
    variant("growth flat above 110K", gy=gflat)
    variant("cache write 5m price", write_col=1)

    chart_model(grid, curves, out)

    L.append("## Compact threshold model (4-compact-model.png)")
    L.append("")
    L.append("Inputs from data: post-compact context %s (median first request after a compact), "
             "cached prefix %s, output %.0f tokens/request, %.1f requests/user prompt, "
             "summary output %s (upper bound: whole restored part), cache write price %s."
             % (kt(post), kt(prefix), out_req, rpp, kt(summary_out), "1h" if wcol == 2 else "5m"))
    L.append("Model: growth per request from 2-growth.png; each request reads the context from "
             "cache and writes what was added; work per request is assumed not to depend on context size.")
    L.append("")
    L.append("- **optimum C = %s**, %s per user prompt; within 5%% of optimum for C in %s..%s"
             % (kt(bC), usd(bV), kt(flo), kt(fhi)))
    if cur:
        cv = base.run(cur)[0]
        L.append("- current practice (median compact at %s): %s per prompt (%+.0f%% vs optimum)"
                 % (kt(cur), usd(cv), 100 * (cv / bV - 1)))
    for C in (100_000, 150_000, 200_000, 300_000):
        v = base.run(C)[0]
        L.append("- C = %s: %s per prompt (%+.0f%%)" % (kt(C), usd(v), 100 * (v / bV - 1)))
    L.append("")
    L.append("Sensitivity:")
    L.append("")
    L.append("| variant | optimum C | USD/prompt | within 5% |")
    L.append("|---|---|---|---|")
    L.append("| base | %s | %s | %s..%s |" % (kt(bC), usd(bV), kt(flo), kt(fhi)))
    for label, C, V, (a, b) in sens:
        L.append("| %s | %s | %s | %s..%s |" % (label, kt(C), usd(V), kt(a), kt(b)))
    L.append("")
    L.append("The model counts only API cost; it ignores the quality loss of a compact "
             "(lost details, re-reading files), which is partly visible as fast growth right after a compact.")
    L.append("")

    # gaps
    chart_gaps(segs, out)
    L.append("## Pauses and cache expiry (5-gaps.png)")
    L.append("")
    L.append("Cache miss = cache write >= 50% of context.")
    L.append("")
    L.append("| pause | requests | cache-miss share | mean USD/request | extra USD vs cache read |")
    L.append("|---|---|---|---|---|")
    for name, n, share, mc, extra in gap_stats(segs):
        L.append("| %s | %d | %.0f%% | %s | %s |" % (name, n, 100 * share, usd(mc), usd(extra)))
    L.append("")
    L.append("Charts: " + ", ".join(files + ["2-growth.png", "3-cost.png", "4-compact-model.png", "5-gaps.png"]))

    text = "\n".join(L) + "\n"
    with open(os.path.join(out, "summary.md"), "w") as f:
        f.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
