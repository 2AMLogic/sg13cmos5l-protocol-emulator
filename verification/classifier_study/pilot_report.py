"""Intervals, go/no-go, table and plot for the #910 pilot (see PILOT_PLAN.md)."""

from __future__ import annotations

import math
import random

# Fixed in PILOT_PLAN.md before the test split was scored.
DELTA = 0.02  # smallest difference in test error rate worth a full study
ALPHA = 0.05 / 4  # Bonferroni over the four primary comparisons
PRIMARY = ("distilled", "compressed")
POWER = 0.80


def _t_cdf(x: float, df: int) -> float:
    """Student t CDF by Simpson integration (symmetric about 0)."""
    norm = math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(df * math.pi)
    n = 2000
    h = abs(x) / n
    total = 0.0
    for i in range(n + 1):
        weight = 1 if i in (0, n) else (4 if i % 2 else 2)
        total += weight * (1 + (i * h) ** 2 / df) ** (-(df + 1) / 2)
    area = norm * total * h / 3
    return 0.5 + area if x >= 0 else 0.5 - area


def t_quantile(p: float, df: int) -> float:
    lo, hi = -1000.0, 1000.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if _t_cdf(mid, df) < p else (lo, mid)
    return (lo + hi) / 2


def seeds_needed(sd: float, delta: float = DELTA, alpha: float = ALPHA, power: float = POWER, cap: int = 200):
    """Smallest paired-t sample size that detects `delta`; `None` above `cap`."""
    for n in range(2, cap + 1):
        if (t_quantile(1 - alpha / 2, n - 1) + t_quantile(power, n - 1)) * sd / math.sqrt(n) <= delta:
            return n
    return None


def bootstrap(diffs, reps: int, alpha: float, label: str):
    """Two-way percentile bootstrap over seeds and test traces.

    `diffs[s][i]` is arm error minus baseline error for seed `s`, trace `i`.
    """
    rng = random.Random(f"pilot-bootstrap:{label}")
    n_seeds, n_traces = len(diffs), len(diffs[0])
    means = []
    for _ in range(reps):
        picked = [diffs[rng.randrange(n_seeds)] for _ in range(n_seeds)]
        per_trace = [sum(column) for column in zip(*picked)]
        means.append(sum(rng.choices(per_trace, k=n_traces)) / (n_seeds * n_traces))
    means.sort()
    cut = int(reps * alpha / 2)
    return means[cut], means[reps - 1 - cut]


def verdict(mean: float, lo: float, hi: float) -> str:
    if (lo > 0 or hi < 0) and abs(mean) >= DELTA:
        return "effect"
    if -DELTA < lo and hi < DELTA:
        return "no worthwhile effect"
    return "unresolved"


def compare(rows, arm: str, base: str, budget: int, reps: int):
    def errors_by_seed(name):
        return {r["seed"]: r["errors"] for r in rows if r["arm"] == name and r["budget"] == budget}

    a, b = errors_by_seed(arm), errors_by_seed(base)
    diffs = [[int(x) - int(y) for x, y in zip(a[s], b[s])] for s in sorted(a)]
    per_seed = [sum(d) / len(d) for d in diffs]
    n = len(per_seed)
    mean = sum(per_seed) / n
    lo, hi = bootstrap(diffs, reps, ALPHA, f"{arm}-{base}-{budget}")
    out = {
        "arm": arm,
        "baseline": base,
        "budget": budget,
        "mean_difference": mean,
        "bootstrap_ci": [lo, hi],
        "verdict": verdict(mean, lo, hi),
        "per_seed_difference": per_seed,
    }
    if n > 1:
        sd = math.sqrt(sum((x - mean) ** 2 for x in per_seed) / (n - 1))
        half = t_quantile(1 - ALPHA / 2, n - 1) * sd / math.sqrt(n)
        per_trace = [sum(column) / n for column in zip(*diffs)]
        trace_mean = sum(per_trace) / len(per_trace)
        trace_sd = math.sqrt(sum((x - trace_mean) ** 2 for x in per_trace) / (len(per_trace) - 1))
        z = 2.498 + 0.842  # normal quantiles for ALPHA two-sided and POWER
        out.update(
            seed_sd=sd,
            seed_t_ci=[mean - half, mean + half],
            seeds_needed=seeds_needed(sd),
            test_traces_needed=math.ceil((z * trace_sd / DELTA) ** 2),
        )
    return out


def analyse(rows, arms, budgets, reps: int):
    primary = [compare(rows, arm, "direct", b, reps) for b in budgets for arm in PRIMARY]
    control = [compare(rows, "compressed", "direct_rules", b, reps) for b in budgets]
    by_budget = {c["budget"]: c for c in control}
    counted = [
        c
        for c in primary
        # A compressed-vs-direct effect that the rules alone explain does not count.
        if c["verdict"] == "effect"
        and not (c["arm"] == "compressed" and by_budget[c["budget"]]["verdict"] == "no worthwhile effect")
    ]
    return {
        "delta": DELTA,
        "alpha_per_comparison": ALPHA,
        "primary": primary,
        "rules_control": control,
        "decision": "go" if counted else "no-go",
        "counted_effects": [f"{c['arm']}@{c['budget']}" for c in counted],
    }


def _summary(results):
    groups = {}
    for r in results["runs"]:
        groups.setdefault((r["budget"], r["arm"]), []).append(r)
    return groups


def table(results) -> str:
    n = results["splits"]["test"]["count"]
    lines = [
        f"Test split: {n} traces. Errors = wrong + unknown. Mean over seeds [min, max].",
        "",
        "| word budget | arm | most words used | wrong | unknown | error % | median time to decision, µs |",
        "|---|---|---|---|---|---|---|",
    ]

    def cell(values, fmt="{:.1f}"):
        values = [v for v in values if v is not None]
        if not values:
            return "n/a"
        mean = sum(values) / len(values)
        return f"{fmt.format(mean)} [{fmt.format(min(values))}, {fmt.format(max(values))}]"

    for (budget, arm), rows in sorted(_summary(results).items()):
        lines.append(
            f"| {budget} | {arm} | {max(r['words'] for r in rows)} | {cell([r['test_wrong'] for r in rows])} "
            f"| {cell([r['test_unknown'] for r in rows])} "
            f"| {cell([100 * r['test_errors'] / n for r in rows])} | {cell([r['median_us'] for r in rows])} |"
        )
    analysis = results["analysis"]
    lines += [
        "",
        f"Differences in error rate, percentage points (negative: the first arm is better). "
        f"Interval level {100 * (1 - analysis['alpha_per_comparison']):.2f} %; "
        f"smallest difference of interest {100 * analysis['delta']:.0f}.",
        "",
        "| words | comparison | mean | bootstrap (seeds and traces) | t (seeds only) | seed SD | seeds needed | traces needed | verdict |",
        "|---|---|---|---|---|---|---|---|---|",
    ]

    def interval(pair):
        return "n/a" if pair is None else f"[{100 * pair[0]:+.2f}, {100 * pair[1]:+.2f}]"

    for c in analysis["primary"] + analysis["rules_control"]:
        sd = c.get("seed_sd")
        lines.append(
            f"| {c['budget']} | {c['arm']} - {c['baseline']} | {100 * c['mean_difference']:+.2f} "
            f"| {interval(c['bootstrap_ci'])} | {interval(c.get('seed_t_ci'))} "
            f"| {'n/a' if sd is None else f'{100 * sd:.2f}'} | {c.get('seeds_needed') or '>200'} "
            f"| {c.get('test_traces_needed', 'n/a')} | {c['verdict']} |"
        )
    lines += ["", f"Decision: **{analysis['decision']}** (counted effects: {analysis['counted_effects'] or 'none'}).", ""]
    return "\n".join(lines)


COLOURS = {"direct": "#1f77b4", "distilled": "#d62728", "compressed": "#2ca02c", "direct_rules": "#9467bd"}


def plot(results) -> str:
    """Errors against median time to decision: one dot per seed, a ring at the mean."""
    n = results["splits"]["test"]["count"]
    runs = [r for r in results["runs"] if r["median_us"] is not None]
    budgets = sorted({r["budget"] for r in results["runs"]})
    xs = [r["median_us"] for r in runs] or [0.0, 1.0]
    ys = [100 * r["test_errors"] / n for r in runs] or [0.0, 1.0]
    x0, x1 = 0.0, max(xs) * 1.05 or 1.0
    y0, y1 = max(0.0, min(ys) - 2), max(ys) + 2
    width, panel, height = 460 * len(budgets) + 40, 460, 420

    def num(v):
        return f"{v:.1f}"

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" font-family="sans-serif" font-size="12">',
        f'<rect width="{width}" height="{height}" fill="white"/>',
    ]
    for p, budget in enumerate(budgets):
        left = 60 + p * panel

        def px(x):
            return left + (x - x0) / (x1 - x0) * 380

        def py(y):
            return 340 - (y - y0) / (y1 - y0) * 300

        out.append(f'<rect x="{left}" y="40" width="380" height="300" fill="none" stroke="#888"/>')
        out.append(f'<text x="{left + 190}" y="28" text-anchor="middle">{budget} instruction words</text>')
        for i in range(5):
            x, y = x0 + i * (x1 - x0) / 4, y0 + i * (y1 - y0) / 4
            out.append(f'<text x="{num(px(x))}" y="356" text-anchor="middle">{num(x)}</text>')
            out.append(f'<text x="{left - 6}" y="{num(py(y) + 4)}" text-anchor="end">{num(y)}</text>')
        out.append(f'<text x="{left + 190}" y="374" text-anchor="middle">median time to decision, µs</text>')
        for arm, colour in COLOURS.items():
            pts = [(r["median_us"], 100 * r["test_errors"] / n) for r in runs if r["budget"] == budget and r["arm"] == arm]
            if not pts:
                continue
            for x, y in pts:
                out.append(f'<circle cx="{num(px(x))}" cy="{num(py(y))}" r="3" fill="{colour}" fill-opacity="0.55"/>')
            mx = sum(x for x, _ in pts) / len(pts)
            my = sum(y for _, y in pts) / len(pts)
            lo_x, hi_x = min(x for x, _ in pts), max(x for x, _ in pts)
            lo_y, hi_y = min(y for _, y in pts), max(y for _, y in pts)
            out.append(f'<path d="M{num(px(lo_x))} {num(py(my))}H{num(px(hi_x))}M{num(px(mx))} {num(py(lo_y))}V{num(py(hi_y))}" stroke="{colour}"/>')
            out.append(f'<circle cx="{num(px(mx))}" cy="{num(py(my))}" r="7" fill="none" stroke="{colour}" stroke-width="2"/>')
    out.append('<text transform="translate(16 190) rotate(-90)" text-anchor="middle">test errors (wrong + unknown), %</text>')
    for i, (arm, colour) in enumerate(COLOURS.items()):
        out.append(f'<circle cx="{70 + i * 130}" cy="398" r="5" fill="{colour}"/>')
        out.append(f'<text x="{80 + i * 130}" y="402">{arm}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"
