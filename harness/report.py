"""Win/loss summary from results.jsonl."""
import json
import os
import time
from collections import Counter


def wilson(w, n, z=1.96):
    """95% range for a win rate; honest about small samples."""
    if not n:
        return 0, 0
    p, d = w / n, 1 + z * z / n
    mid, half = p + z * z / (2 * n), z * ((p * (1 - p) + z * z / (4 * n)) / n) ** .5
    return max(0, (mid - half) / d), min(1, (mid + half) / d)


def report(path, since=0):
    rows = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass  # half-written last line after a power cut
    rows = [r for r in rows if time.mktime(time.strptime(r["ended"], "%Y-%m-%d %H:%M:%S")) >= int(since)]
    if not rows:
        return "No finished runs yet."
    groups = {}
    for r in rows:
        groups.setdefault((r["model"], r["label"], r["deck"], r["stake"], bool(r["seeded"])), []).append(r)
    out = []
    for (model, label, deck, stake, seeded), g in groups.items():
        done = [r for r in g if r["outcome"] in ("win", "loss")]
        wins = [r for r in done if r["outcome"] == "win"]
        losses = [r for r in done if r["outcome"] == "loss"]
        out.append("\n%s%s | %s stake %s%s" % (model, " [%s]" % label if label else "", deck, stake,
                                               " | fixed seeds" if seeded else ""))
        if done:
            lo, hi = wilson(len(wins), len(done))
            out.append("  %d wins, %d losses = %.1f%% (likely %.0f-%.0f%%)" % (
                len(wins), len(losses), 100 * len(wins) / len(done), 100 * lo, 100 * hi))
            out.append("  average ante reached %.1f | average run %.0f min" % (
                sum(r["ante"] for r in done) / len(done), sum(r["minutes"] for r in done) / len(done)))
        if len(g) > len(done):
            out.append("  %d aborted, not counted" % (len(g) - len(done)))
        if losses:
            by = Counter(r["ante"] for r in losses)
            out.append("  losses by ante: " + "  ".join("%s:%d" % (a, by[a]) for a in sorted(by)))
            out.append("  lost to: " + ", ".join("%s x%d" % b for b in Counter(r["blind"] for r in losses).most_common(5)))
        ai = [r for r in done if any(k.startswith("j_aijokers_") for k in r["jokers_seen"])]
        if ai:
            rest = len(done) - len(ai)
            out.append("  held an AI Jokers mod card: %d of %d runs, winning %d (without: %d of %d)" % (
                len(ai), len(done), sum(r["outcome"] == "win" for r in ai),
                len(wins) - sum(r["outcome"] == "win" for r in ai), rest))
        moves, calls = sum(r["decisions"] for r in g), sum(r["llm_calls"] for r in g)
        if calls:
            out.append("  %d moves, %.1f%% made by the fallback bot | %d invalid replies in %d calls" % (
                moves, 100 * sum(r["fallbacks"] for r in g) / max(moves, 1), sum(r["invalid"] for r in g), calls))
            out.append("  per call: %.1fs, %d prompt + %d completion tokens" % (
                sum(r["llm_seconds"] for r in g) / calls, sum(r["prompt_tokens"] for r in g) / calls,
                sum(r["completion_tokens"] for r in g) / calls))
    return "\n".join(out)
