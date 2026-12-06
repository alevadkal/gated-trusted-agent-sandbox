# ctx-stats -- context size and cost analysis (O-9)

Two steps: export usage numbers from Claude Code transcripts on the host,
then analyze them (in the sandbox or anywhere with Python 3).

## 1. Export (on the host)

`export.py` reads Claude Code transcripts (`~/.claude/projects/**/*.jsonl`)
and writes one CSV with numbers only; project, file and session ids are
hashed, no message text leaves the host. Run it on the host and hand the
CSV to the sandbox inbox:

    mkdir -p /tmp/ctx-usage
    python3 -I tools/ctx-stats/export.py /tmp/ctx-usage/usage.csv
    agnt-snbx put-files /tmp/ctx-usage ctx-usage    # -> /work/inbox/ctx-usage/usage.csv

CSV columns:

    kind,ts,project,file,session,subagent,model,input,cache_read,
    cache_write,cache_write_5m,cache_write_1h,output,pre_tokens

- `kind`: `request` (one API call), `user_prompt`, `compact`
  (`pre_tokens` = context size before the compact)
- context size of a request = `input + cache_read + cache_write`
- `subagent=1` rows are separate contexts (one per `file`)

## 2. Analyze

Needs `matplotlib` and `numpy`. Without root, use a venv in `$HOME`:

    python3 -m venv ~/.local/venv-ctx
    ~/.local/venv-ctx/bin/pip install matplotlib numpy
    ~/.local/venv-ctx/bin/python tools/ctx-stats/analyze.py \
        /work/inbox/ctx-usage/usage.csv /work/ctx-out

Output in the output dir:

- `1-session-*.png`: context size per request, one line per segment
  between compacts; `1-overlay.png`: all segments aligned at their start
- `2-growth.png`: tokens added per request vs context size (smoothed)
- `3-cost.png`: API cost per request vs context size, by price component
- `4-compact-model.png`: modeled cost per user prompt vs compact threshold
  C, with sensitivity variants
- `5-gaps.png`: cache rewrite after pauses (5m / 1h cache expiry)
- `summary.md`: the numbers, the recommended C and its sensitivity

Prices are official Anthropic API prices kept in one table (`PRICES` in
`analyze.py`, with source URL and fetch date). Update that table when
prices change or new models appear in the data; requests of unknown
models are reported and counted at zero cost.

The output (PNGs, summary) and the CSV are data, not committed.
