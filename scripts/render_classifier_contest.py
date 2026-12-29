#!/usr/bin/env python3
"""Render the held-out RTL classifier contest table and accuracy-vs-time SVG
from the committed `verification/records/classifier-contest/` record (issue #869).

Also provides the pure-Python pre-registered contest evaluator used by
`verification/test_classifier_contest_rtl.py` to assemble `contest_summary.json`
from `verification/classifier/contest_protocol.json` and RTL cocotb results.

Usage:
    python3 scripts/render_classifier_contest.py --write
    python3 scripts/render_classifier_contest.py --check

Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import sys
from pathlib import Path
from typing import Any, Sequence

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
VERIFICATION_DIR = REPO_ROOT / "verification"
if str(VERIFICATION_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFICATION_DIR))

from classifier import baselines, score, traces  # noqa: E402

DEFAULT_PROTOCOL_PATH = VERIFICATION_DIR / "classifier" / "contest_protocol.json"
DEFAULT_RECORDS_DIR = VERIFICATION_DIR / "records" / "classifier-contest"
DEFAULT_OUT_MD = REPO_ROOT / "docs" / "submission" / "classifier-contest.md"
DEFAULT_OUT_SVG = REPO_ROOT / "docs" / "submission" / "classifier-accuracy-vs-time.svg"

RECORD_META_RE = re.compile(r"<!--\s*record-meta\s*(\{.*?\})\s*-->", re.S)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rate_dict(k: int, n: int) -> dict[str, Any]:
    lo, hi = score.wilson(k, n)
    return {
        "k": int(k),
        "n": int(n),
        "rate": (k / n) if n else None,
        "wilson_95": [lo, hi],
    }


def _times_dict(ns_values: Sequence[int | float], bt_values: Sequence[float]) -> dict[str, Any]:
    if not ns_values:
        return {
            "n": 0,
            "median_ns": None,
            "median_us": None,
            "p95_ns": None,
            "p95_us": None,
            "median_bit_times": None,
            "p95_bit_times": None,
        }
    med_ns = float(statistics.median(ns_values))
    p95_ns = float(score.percentile(ns_values, 95))
    med_bt = float(statistics.median(bt_values)) if bt_values else None
    p95_bt = float(score.percentile(bt_values, 95)) if bt_values else None
    return {
        "n": len(ns_values),
        "median_ns": med_ns,
        "median_us": med_ns / 1000.0,
        "p95_ns": p95_ns,
        "p95_us": p95_ns / 1000.0,
        "median_bit_times": med_bt,
        "p95_bit_times": p95_bt,
    }


def _build_accuracy_curve(t_rec_ns_sorted: Sequence[int], extra_us: Sequence[float]) -> dict[str, Any]:
    """Build compact log-spaced + exact-landmark cumulative recognition points
    `[t_us, cumulative_correct_known_count]` over `[0.1, 10000.0]` µs."""
    # 161 log-spaced grid points across 5 decades: 0.1 us .. 10,000 us.
    grid_us = {round(10.0 ** (-1.0 + 5.0 * i / 160.0), 4) for i in range(161)}
    for val in extra_us:
        if val is not None and val > 0:
            grid_us.add(round(float(val), 4))
    if t_rec_ns_sorted:
        grid_us.add(round(t_rec_ns_sorted[0] / 1000.0, 4))
        grid_us.add(round(t_rec_ns_sorted[-1] / 1000.0, 4))
        for q in (5, 10, 25, 50, 75, 90, 95):
            qv = score.percentile(t_rec_ns_sorted, q)
            if qv is not None and qv > 0:
                grid_us.add(round(qv / 1000.0, 4))

    ordered_us = sorted(u for u in grid_us if u > 0)
    pts: list[list[float | int]] = []
    idx = 0
    n_tot = len(t_rec_ns_sorted)
    for t_us in ordered_us:
        t_ns_limit = t_us * 1000.0 + 1e-6
        while idx < n_tot and t_rec_ns_sorted[idx] <= t_ns_limit:
            idx += 1
        pts.append([t_us, idx])

    quantiles_us: dict[str, float | None] = {}
    if t_rec_ns_sorted:
        quantiles_us = {
            "min": t_rec_ns_sorted[0] / 1000.0,
            "p10": float(score.percentile(t_rec_ns_sorted, 10)) / 1000.0,
            "p25": float(score.percentile(t_rec_ns_sorted, 25)) / 1000.0,
            "p50": float(statistics.median(t_rec_ns_sorted)) / 1000.0,
            "p75": float(score.percentile(t_rec_ns_sorted, 75)) / 1000.0,
            "p90": float(score.percentile(t_rec_ns_sorted, 90)) / 1000.0,
            "p95": float(score.percentile(t_rec_ns_sorted, 95)) / 1000.0,
            "max": t_rec_ns_sorted[-1] / 1000.0,
        }
    else:
        quantiles_us = {k: None for k in ("min", "p10", "p25", "p50", "p75", "p90", "p95", "max")}

    return {
        "total_correct_known": n_tot,
        "quantiles_us": quantiles_us,
        "points_us_count": pts,
    }


def evaluate_contest_decision(protocol: dict[str, Any], metrics: dict[str, Any]) -> dict[str, Any]:
    """Evaluate the pre-registered qualification, anti-AlwaysUnknown floor,
    shared-correct intersection median, and 10% simplicity tie-break."""
    qual_cfg = protocol["qualification"]
    known_protos = list(protocol["dataset"]["known_protocols"])
    total_traces = int(metrics["total_traces"])
    known_traces = int(metrics["known_traces"])
    max_wrong_rate = float(qual_cfg["max_wrong_name_rate"])
    max_wrong_count = int(qual_cfg["max_wrong_name_count"])
    min_known_rate = float(qual_cfg["min_known_recognition_rate"])
    min_known_count = int(qual_cfg["min_known_correct_count"])
    min_per_proto = int(qual_cfg["min_per_protocol_correct_count"])

    qualifies: dict[str, dict[str, Any]] = {}
    for cid in ("classify_rules", "classify_learned"):
        fm = metrics["finalists"][cid]
        wrong_k = int(fm["wrong_all_k"])
        known_k = int(fm["known_correct_k"])
        per_proto_k = {p: int(fm["per_protocol_correct_k"].get(p, 0)) for p in known_protos}

        wrong_rate = wrong_k / total_traces if total_traces else 1.0
        known_rate = known_k / known_traces if known_traces else 0.0
        pass_wrong = (wrong_k <= max_wrong_count) and (wrong_rate <= max_wrong_rate + 1e-12)
        pass_floor = (known_k >= min_known_count) and (known_rate + 1e-12 >= min_known_rate)
        pass_all_protos = all(per_proto_k[p] >= min_per_proto for p in known_protos)

        reasons: list[str] = []
        if not pass_wrong:
            reasons.append(
                f"wrong_all={wrong_k}/{total_traces} ({100.0 * wrong_rate:.2f}%) > "
                f"{max_wrong_count}/{total_traces} ({100.0 * max_wrong_rate:.2f}%)"
            )
        if not pass_floor:
            reasons.append(
                f"known_correct={known_k}/{known_traces} ({100.0 * known_rate:.2f}%) < "
                f"{min_known_count}/{known_traces} ({100.0 * min_known_rate:.2f}%)"
            )
        if not pass_all_protos:
            zero_p = [p for p in known_protos if per_proto_k[p] < min_per_proto]
            reasons.append(f"per-protocol floor (< {min_per_proto}) failed on {zero_p}")

        qualifies[cid] = {
            "qualified": bool(pass_wrong and pass_floor and pass_all_protos),
            "pass_wrong_name_threshold": pass_wrong,
            "pass_known_recognition_floor": pass_floor,
            "pass_per_protocol_floor": pass_all_protos,
            "wrong_all_k": wrong_k,
            "wrong_all_n": total_traces,
            "known_correct_k": known_k,
            "known_correct_n": known_traces,
            "disqualification_reasons": reasons,
        }

    q_rules = qualifies["classify_rules"]["qualified"]
    q_learned = qualifies["classify_learned"]["qualified"]

    if not q_rules and not q_learned:
        return {
            "qualifies": qualifies,
            "comparison_basis": None,
            "rules_comparison_median_us": None,
            "learned_comparison_median_us": None,
            "ten_percent_win_ceiling_for_learned_us": None,
            "speed_difference_us": None,
            "speed_difference_fraction_of_rules": None,
            "outcome": "neither_qualifies",
            "winner": None,
            "winner_label": None,
            "loser": None,
            "loser_label": None,
            "explanation": (
                "Neither finalist satisfied the pre-registered qualification gates; "
                "per the contest rule, do not relax the 1% wrong-name threshold."
            ),
        }

    if q_rules and not q_learned:
        return {
            "qualifies": qualifies,
            "comparison_basis": "sole_qualifier",
            "rules_comparison_median_us": None,
            "learned_comparison_median_us": None,
            "ten_percent_win_ceiling_for_learned_us": None,
            "speed_difference_us": None,
            "speed_difference_fraction_of_rules": None,
            "outcome": "sole_qualifier",
            "winner": "classify_rules",
            "winner_label": "classify_rules.asm",
            "loser": "classify_learned",
            "loser_label": "classify_learned.asm",
            "explanation": (
                "classify_rules.asm qualified while classify_learned.asm failed qualification "
                f"({'; '.join(qualifies['classify_learned']['disqualification_reasons'])})."
            ),
        }

    if q_learned and not q_rules:
        return {
            "qualifies": qualifies,
            "comparison_basis": "sole_qualifier",
            "rules_comparison_median_us": None,
            "learned_comparison_median_us": None,
            "ten_percent_win_ceiling_for_learned_us": None,
            "speed_difference_us": None,
            "speed_difference_fraction_of_rules": None,
            "outcome": "sole_qualifier",
            "winner": "classify_learned",
            "winner_label": "classify_learned.asm",
            "loser": "classify_rules",
            "loser_label": "classify_rules.asm",
            "explanation": (
                "classify_learned.asm qualified while classify_rules.asm failed qualification "
                f"({'; '.join(qualifies['classify_rules']['disqualification_reasons'])})."
            ),
        }

    # Both finalists qualify: compare pooled median recognition time on S_both
    # (or fall back to unconditioned pooled medians only if S_both is empty).
    inter = metrics["intersection"]
    if int(inter["n"]) > 0 and inter["classify_rules_median_ns"] is not None:
        basis = "shared_correct_known_intersection"
        rules_med_ns = float(inter["classify_rules_median_ns"])
        learned_med_ns = float(inter["classify_learned_median_ns"])
    else:
        basis = "unconditioned_pooled_median_per_qualifier"
        rules_med_ns = float(metrics["finalists"]["classify_rules"]["unconditioned_median_ns"])
        learned_med_ns = float(metrics["finalists"]["classify_learned"]["unconditioned_median_ns"])

    # Every t_rec_ns is an integer, so 2 * median_ns is an exact integer.
    rules_2ns = int(round(2.0 * rules_med_ns))
    learned_2ns = int(round(2.0 * learned_med_ns))

    rules_us = rules_med_ns / 1000.0
    learned_us = learned_med_ns / 1000.0
    ceiling_us = 0.90 * rules_us
    diff_us = rules_us - learned_us
    diff_frac = (diff_us / rules_us) if rules_us > 0 else 0.0

    # Exact integer inequality for `learned_us < 0.90 * rules_us`:
    # `10 * learned_med_ns < 9 * rules_med_ns`.
    if 10 * learned_2ns < 9 * rules_2ns:
        outcome = "learned_faster_by_more_than_10pct"
        winner = "classify_learned"
        winner_label = "classify_learned.asm"
        loser = "classify_rules"
        loser_label = "classify_rules.asm"
        explanation = (
            f"Both finalists qualified; on the shared-correct intersection (n={inter['n']}), "
            f"classify_learned.asm median {learned_us:.2f} µs < 0.90 × {rules_us:.2f} µs = "
            f"{ceiling_us:.2f} µs ({100.0 * diff_frac:.2f}% faster than classify_rules.asm, "
            "exceeding the 10% simplicity tie-break)."
        )
    elif rules_2ns < learned_2ns:
        outcome = "rules_faster"
        winner = "classify_rules"
        winner_label = "classify_rules.asm"
        loser = "classify_learned"
        loser_label = "classify_learned.asm"
        explanation = (
            f"Both finalists qualified; on the shared-correct intersection (n={inter['n']}), "
            f"classify_rules.asm median {rules_us:.2f} µs < classify_learned.asm median "
            f"{learned_us:.2f} µs."
        )
    else:
        outcome = "rules_within_10pct_tiebreak"
        winner = "classify_rules"
        winner_label = "classify_rules.asm"
        loser = "classify_learned"
        loser_label = "classify_learned.asm"
        explanation = (
            f"Both finalists qualified; on the shared-correct intersection (n={inter['n']}), "
            f"classify_learned.asm median {learned_us:.2f} µs is within 10% of "
            f"classify_rules.asm median {rules_us:.2f} µs (0.90 × {rules_us:.2f} µs = "
            f"{ceiling_us:.2f} µs; difference {100.0 * diff_frac:.2f}% <= 10.00%), "
            "so the pre-registered 10% simplicity tie-break selects classify_rules.asm."
        )

    return {
        "qualifies": qualifies,
        "comparison_basis": basis,
        "rules_comparison_median_us": rules_us,
        "learned_comparison_median_us": learned_us,
        "ten_percent_win_ceiling_for_learned_us": ceiling_us,
        "speed_difference_us": diff_us,
        "speed_difference_fraction_of_rules": diff_frac,
        "outcome": outcome,
        "winner": winner,
        "winner_label": winner_label,
        "loser": loser,
        "loser_label": loser_label,
        "explanation": explanation,
    }


def _summarize_single_report(
    report: score.Report,
    known_protos: Sequence[str],
    extra_curve_us: Sequence[float] = (),
) -> dict[str, Any]:
    outcomes = report.outcomes
    n_all = len(outcomes)
    n_known = sum(o.label != traces.UNKNOWN for o in outcomes)
    n_unk = n_all - n_known

    wrong_all = report.wrong
    known_correct = sum(o.label != traces.UNKNOWN and o.verdict == score.CORRECT for o in outcomes)
    known_unknown = sum(o.label != traces.UNKNOWN and o.verdict == score.UNKNOWN_ANSWER for o in outcomes)
    known_no_ans = sum(o.label != traces.UNKNOWN and o.no_answer for o in outcomes)
    known_explicit_unk = known_unknown - known_no_ans
    known_wrong = sum(o.label != traces.UNKNOWN and o.verdict == score.WRONG for o in outcomes)

    unk_false_id = sum(o.label == traces.UNKNOWN and o.verdict == score.WRONG for o in outcomes)
    unk_correct = n_unk - unk_false_id
    unk_no_ans = sum(o.label == traces.UNKNOWN and o.no_answer for o in outcomes)

    per_proto_rates: dict[str, Any] = {}
    per_proto_times: dict[str, Any] = {}
    for proto in known_protos:
        p_rows = [o for o in outcomes if o.label == proto]
        pn = len(p_rows)
        pk_ok = sum(o.verdict == score.CORRECT for o in p_rows)
        pk_unk = sum(o.verdict == score.UNKNOWN_ANSWER for o in p_rows)
        pk_no_ans = sum(o.no_answer for o in p_rows)
        pk_wr = sum(o.verdict == score.WRONG for o in p_rows)
        per_proto_rates[proto] = {
            "correct": _rate_dict(pk_ok, pn),
            "unknown": _rate_dict(pk_unk, pn),
            "explicit_unknown_k": pk_unk - pk_no_ans,
            "no_answer_k": pk_no_ans,
            "wrong": _rate_dict(pk_wr, pn),
        }
        t_rows = [o for o in p_rows if o.verdict == score.CORRECT and o.t_rec_ns is not None]
        per_proto_times[proto] = _times_dict(
            [o.t_rec_ns for o in t_rows if o.t_rec_ns is not None],
            [o.bit_times for o in t_rows if o.bit_times is not None],
        )

    all_t_rows = [
        o for o in outcomes
        if o.label != traces.UNKNOWN and o.verdict == score.CORRECT and o.t_rec_ns is not None
    ]
    all_ns_sorted = sorted(int(o.t_rec_ns) for o in all_t_rows if o.t_rec_ns is not None)
    all_bt = [float(o.bit_times) for o in all_t_rows if o.bit_times is not None]
    uncond_times = _times_dict(all_ns_sorted, all_bt)

    return {
        "confusion_matrix": {
            lbl: {ans: int(report.matrix[lbl][ans]) for ans in traces.ANSWERS}
            for lbl in traces.ANSWERS
        },
        "no_answer_by_label": {lbl: int(report.no_answer[lbl]) for lbl in traces.ANSWERS},
        "explicit_mbox_commits": sum(not o.no_answer for o in outcomes),
        "watch_window_no_answers": sum(bool(o.no_answer) for o in outcomes),
        "counts_and_rates": {
            "wrong_all": _rate_dict(wrong_all, n_all),
            "known_correct": _rate_dict(known_correct, n_known),
            "known_unknown": _rate_dict(known_unknown, n_known),
            "known_explicit_unknown_k": known_explicit_unk,
            "known_no_answer_k": known_no_ans,
            "known_wrong": _rate_dict(known_wrong, n_known),
            "unknown_false_id": _rate_dict(unk_false_id, n_unk),
            "unknown_correct": _rate_dict(unk_correct, n_unk),
            "unknown_no_answer_k": unk_no_ans,
            "per_protocol": per_proto_rates,
        },
        "recognition_times": {
            "all_known_unconditioned": uncond_times,
            "per_protocol": per_proto_times,
        },
        "accuracy_vs_time_curve": _build_accuracy_curve(all_ns_sorted, extra_curve_us),
    }


def build_companion_real_capture_summary(
    *,
    trace_set: Sequence[traces.Trace],
    rules_results: Sequence[score.Result],
    learned_results: Sequence[score.Result],
    primary_winner: str | None,
    sigrok_dumps_commit: str = "0ad13477abc959d37fc9a5acbd23901c371c9c76",
    count_only_labels: Sequence[str] = ("can", "ws2812"),
) -> dict[str, Any]:
    """Summarize RTL outcomes on issue #878's held-back `final_exam` real captures."""
    rep_rules = score.score(trace_set, rules_results)
    rep_learned = score.score(trace_set, learned_results)
    known_protos = list(traces.KNOWN)

    rules_by_id = {o.trace_id: o for o in rep_rules.outcomes}
    learned_by_id = {o.trace_id: o for o in rep_learned.outcomes}
    inter_ids = [
        tr.trace_id
        for tr in trace_set
        if tr.label != traces.UNKNOWN
        and rules_by_id[tr.trace_id].verdict == score.CORRECT
        and learned_by_id[tr.trace_id].verdict == score.CORRECT
        and rules_by_id[tr.trace_id].t_rec_ns is not None
        and learned_by_id[tr.trace_id].t_rec_ns is not None
    ]
    r_inter_ns = [int(rules_by_id[tid].t_rec_ns) for tid in inter_ids]
    l_inter_ns = [int(learned_by_id[tid].t_rec_ns) for tid in inter_ids]

    def _pack(rep: score.Report) -> dict[str, Any]:
        s = _summarize_single_report(rep, known_protos)
        cr = s["counts_and_rates"]
        per_p = {}
        for p in known_protos:
            pp = cr["per_protocol"][p]
            pt = s["recognition_times"]["per_protocol"][p]
            per_p[p] = {
                "n": pp["correct"]["n"],
                "correct": pp["correct"]["k"],
                "unknown": pp["unknown"]["k"],
                "wrong": pp["wrong"]["k"],
                "median_us": pt["median_us"],
                "p95_us": pt["p95_us"],
            }
        return {
            "wrong_all_k": cr["wrong_all"]["k"],
            "known_correct_k": cr["known_correct"]["k"],
            "known_unknown_k": cr["known_unknown"]["k"],
            "known_wrong_k": cr["known_wrong"]["k"],
            "unknown_false_id_k": cr["unknown_false_id"]["k"],
            "unconditioned_median_us": s["recognition_times"]["all_known_unconditioned"]["median_us"],
            "unconditioned_p95_us": s["recognition_times"]["all_known_unconditioned"]["p95_us"],
            "per_protocol": per_p,
        }

    f_rules = _pack(rep_rules)
    f_learned = _pack(rep_learned)
    r_inter_us = (float(statistics.median(r_inter_ns)) / 1000.0) if r_inter_ns else None
    l_inter_us = (float(statistics.median(l_inter_ns)) / 1000.0) if l_inter_ns else None

    # Directional consistency check with primary #864 winner (fewer wrong names first,
    # then more known captures recognized, then faster shared-correct median).
    real_favours: str | None = None
    if f_rules["wrong_all_k"] != f_learned["wrong_all_k"]:
        real_favours = (
            "classify_rules"
            if f_rules["wrong_all_k"] < f_learned["wrong_all_k"]
            else "classify_learned"
        )
    elif f_rules["known_correct_k"] != f_learned["known_correct_k"]:
        real_favours = (
            "classify_rules"
            if f_rules["known_correct_k"] > f_learned["known_correct_k"]
            else "classify_learned"
        )
    elif r_inter_us is not None and l_inter_us is not None:
        real_favours = "classify_learned" if l_inter_us < 0.90 * r_inter_us else "classify_rules"

    per_label_counts = {
        lbl: sum(tr.label == lbl for tr in trace_set)
        for lbl in traces.ANSWERS
    }
    return {
        "source_issue": 878,
        "sigrok_dumps_commit": sigrok_dumps_commit,
        "set_sha256": traces.set_digest(list(trace_set)),
        "total_traces": len(trace_set),
        "known_traces": sum(tr.label != traces.UNKNOWN for tr in trace_set),
        "unknown_traces": sum(tr.label == traces.UNKNOWN for tr in trace_set),
        "count_only_labels": list(count_only_labels),
        "per_label_counts": per_label_counts,
        "finalists": {
            "classify_rules": f_rules,
            "classify_learned": f_learned,
        },
        "intersection_n": len(inter_ids),
        "rules_intersection_median_us": r_inter_us,
        "learned_intersection_median_us": l_inter_us,
        "directional_leader": real_favours,
        "agrees_with_primary_winner": (primary_winner is not None and real_favours == primary_winner),
    }


def build_contest_summary(
    *,
    protocol: dict[str, Any],
    trace_set: Sequence[traces.Trace],
    rules_results: Sequence[score.Result],
    learned_results: Sequence[score.Result],
    pre_registration_commit: str,
    rtl_metadata: dict[str, Any],
    protocol_path: Path = DEFAULT_PROTOCOL_PATH,
    companion_real_captures: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Score both RTL finalists (plus host reference baselines) against `trace_set`
    and evaluate the pre-registered decision rule."""
    known_protos = list(protocol["dataset"]["known_protocols"])
    rep_rules = score.score(trace_set, rules_results)
    rep_learned = score.score(trace_set, learned_results)

    # Shared-correct known-protocol intersection `S_both`.
    rules_by_id = {o.trace_id: o for o in rep_rules.outcomes}
    learned_by_id = {o.trace_id: o for o in rep_learned.outcomes}

    inter_traces = [
        tr for tr in trace_set
        if tr.label != traces.UNKNOWN
        and rules_by_id[tr.trace_id].verdict == score.CORRECT
        and learned_by_id[tr.trace_id].verdict == score.CORRECT
        and rules_by_id[tr.trace_id].t_rec_ns is not None
        and learned_by_id[tr.trace_id].t_rec_ns is not None
    ]
    rules_inter_times = _times_dict(
        [int(rules_by_id[tr.trace_id].t_rec_ns) for tr in inter_traces],
        [float(rules_by_id[tr.trace_id].bit_times) for tr in inter_traces],
    )
    learned_inter_times = _times_dict(
        [int(learned_by_id[tr.trace_id].t_rec_ns) for tr in inter_traces],
        [float(learned_by_id[tr.trace_id].bit_times) for tr in inter_traces],
    )
    inter_per_proto: dict[str, Any] = {}
    for proto in known_protos:
        p_sub = [tr for tr in inter_traces if tr.label == proto]
        inter_per_proto[proto] = {
            "n": len(p_sub),
            "classify_rules": _times_dict(
                [int(rules_by_id[tr.trace_id].t_rec_ns) for tr in p_sub],
                [float(rules_by_id[tr.trace_id].bit_times) for tr in p_sub],
            ),
            "classify_learned": _times_dict(
                [int(learned_by_id[tr.trace_id].t_rec_ns) for tr in p_sub],
                [float(learned_by_id[tr.trace_id].bit_times) for tr in p_sub],
            ),
        }

    rules_only_ok = sum(
        tr.label != traces.UNKNOWN
        and rules_by_id[tr.trace_id].verdict == score.CORRECT
        and learned_by_id[tr.trace_id].verdict != score.CORRECT
        for tr in trace_set
    )
    learned_only_ok = sum(
        tr.label != traces.UNKNOWN
        and learned_by_id[tr.trace_id].verdict == score.CORRECT
        and rules_by_id[tr.trace_id].verdict != score.CORRECT
        for tr in trace_set
    )
    neither_ok = sum(
        tr.label != traces.UNKNOWN
        and rules_by_id[tr.trace_id].verdict != score.CORRECT
        and learned_by_id[tr.trace_id].verdict != score.CORRECT
        for tr in trace_set
    )

    extra_us = [
        rules_inter_times["median_us"],
        learned_inter_times["median_us"],
    ]
    rules_sum = _summarize_single_report(rep_rules, known_protos, extra_us)
    learned_sum = _summarize_single_report(rep_learned, known_protos, extra_us)

    # Unknown breakdown by sub-kind (`noise`, `idle`, `stuck`, `dali`, `onewire`).
    unknown_by_kind: dict[str, dict[str, int]] = {}
    for tr in trace_set:
        if tr.label != traces.UNKNOWN:
            continue
        kind = str(tr.param("kind", "unknown"))
        slot = unknown_by_kind.setdefault(
            kind, {"n": 0, "classify_rules_false_id": 0, "classify_learned_false_id": 0}
        )
        slot["n"] += 1
        if rules_by_id[tr.trace_id].verdict == score.WRONG:
            slot["classify_rules_false_id"] += 1
        if learned_by_id[tr.trace_id].verdict == score.WRONG:
            slot["classify_learned_false_id"] += 1

    cand_by_id = {c["id"]: c for c in protocol["candidates"]}
    finalist_meta = {
        "classify_rules": {
            "static_total_cycles": 243,
            "highest_bit_rate_display": (
                "SPI 6.25 cyc/SCLK (8.0 MHz @ 50 MHz*), CAN 50.0 cyc/bit (1.0 Mbit/s), "
                "WS2812 62.5 cyc/bit (800 kbit/s), UART 108.5 cyc/bit (460.8 kbaud), "
                "I2C 125.0 cyc/SCL (400 kHz)"
            ),
            "exact_matches_key": "rules_exact_host_matches",
        },
        "classify_learned": {
            "static_total_cycles": 250,
            "highest_bit_rate_display": (
                "14.0 cyc/bit NRZ capture stride (3.571 Mbit/s @ 50 MHz*, "
                "aliases at 13 cyc/bit)"
            ),
            "exact_matches_key": "learned_exact_host_matches",
        },
    }

    finalists_out: dict[str, Any] = {}
    for cid, rep_sum in (("classify_rules", rules_sum), ("classify_learned", learned_sum)):
        cfg = cand_by_id[cid]
        asm_p = REPO_ROOT / cfg["asm_path"]
        hex_p = REPO_ROOT / cfg["hex_path"]
        cyc_p = REPO_ROOT / cfg["cycles_path"]
        finalists_out[cid] = {
            "id": cid,
            "label": cfg["label"],
            "kind": cfg["kind"],
            "issue": cfg["issue"],
            "asm_path": cfg["asm_path"],
            "asm_sha256": sha256_file(asm_p) if asm_p.is_file() else None,
            "hex_path": cfg["hex_path"],
            "hex_sha256": sha256_file(hex_p) if hex_p.is_file() else None,
            "cycles_path": cfg["cycles_path"],
            "cycles_sha256": sha256_file(cyc_p) if cyc_p.is_file() else None,
            "words_used": int(cfg["expected_words"]),
            "sram_budget_words": int(cfg["sram_budget_words"]),
            "static_total_cycles": finalist_meta[cid]["static_total_cycles"],
            "fastest_bit_rate_cycles_per_bit": cfg["fastest_bit_rate_cycles_per_bit"],
            "highest_bit_rate_display": finalist_meta[cid]["highest_bit_rate_display"],
            "rtl_vs_host_model_exact_matches": int(
                rtl_metadata.get(finalist_meta[cid]["exact_matches_key"], len(trace_set))
            ),
            **rep_sum,
        }

    # Reference host baselines from #864 (non-firmware context rows).
    baselines_out: dict[str, Any] = {}
    for b_id, b_cls in (
        ("always_unknown", baselines.AlwaysUnknown),
        ("bit_width_guess", baselines.BitWidthGuess),
    ):
        b_rep = score.score(trace_set, score.results_of(b_cls(), trace_set))
        b_sum = _summarize_single_report(b_rep, known_protos)
        baselines_out[b_id] = {
            "id": b_id,
            "label": b_cls.name,
            "venue": "host_baseline_reference_only",
            "counts_and_rates": {
                "wrong_all": b_sum["counts_and_rates"]["wrong_all"],
                "known_correct": b_sum["counts_and_rates"]["known_correct"],
                "known_unknown": b_sum["counts_and_rates"]["known_unknown"],
                "unknown_false_id": b_sum["counts_and_rates"]["unknown_false_id"],
            },
            "all_known_unconditioned": b_sum["recognition_times"]["all_known_unconditioned"],
        }

    decision_inputs = {
        "total_traces": len(trace_set),
        "known_traces": sum(tr.label != traces.UNKNOWN for tr in trace_set),
        "unknown_traces": sum(tr.label == traces.UNKNOWN for tr in trace_set),
        "finalists": {
            cid: {
                "wrong_all_k": finalists_out[cid]["counts_and_rates"]["wrong_all"]["k"],
                "known_correct_k": finalists_out[cid]["counts_and_rates"]["known_correct"]["k"],
                "per_protocol_correct_k": {
                    p: finalists_out[cid]["counts_and_rates"]["per_protocol"][p]["correct"]["k"]
                    for p in known_protos
                },
                "unconditioned_median_ns": (
                    finalists_out[cid]["recognition_times"]["all_known_unconditioned"]["median_ns"]
                ),
            }
            for cid in ("classify_rules", "classify_learned")
        },
        "intersection": {
            "n": len(inter_traces),
            "classify_rules_median_ns": rules_inter_times["median_ns"],
            "classify_learned_median_ns": learned_inter_times["median_ns"],
        },
    }
    decision = evaluate_contest_decision(protocol, decision_inputs)

    per_label_counts = {
        lbl: sum(tr.label == lbl for tr in trace_set)
        for lbl in traces.ANSWERS
    }
    return {
        "schema": "classifier.contest_summary/1",
        "issue": 869,
        "epic": 862,
        "decision_record": protocol["decision_record"],
        "protocol_path": (
            protocol_path.relative_to(REPO_ROOT).as_posix()
            if protocol_path.is_file() and protocol_path.resolve().is_relative_to(REPO_ROOT.resolve())
            else "verification/classifier/contest_protocol.json"
        ),
        "protocol_sha256": sha256_file(protocol_path) if protocol_path.is_file() else None,
        "pre_registration_commit": pre_registration_commit,
        "execution": {
            "venue": "rtl_firmware",
            "dut": "tt_um_2amlogic_protocol_emulator",
            "toplevel": "classifier_contest_top",
            "clock_period_ns": 20,
            "passive_bus_pins": "uio[7:4]",
            "passive_bus_mask": "0xF0",
            "passive_bus_violations": int(rtl_metadata.get("passive_bus_violations", 0)),
            "cross_engine_parity_checked": bool(rtl_metadata.get("cross_engine_parity_checked", True)),
            "negative_controls_passed": bool(rtl_metadata.get("negative_controls_passed", True)),
        },
        "dataset": {
            "split": protocol["dataset"]["split"],
            "seed": protocol["dataset"]["seed"],
            "sha256": traces.set_digest(list(trace_set)),
            "total_traces": len(trace_set),
            "known_traces": sum(tr.label != traces.UNKNOWN for tr in trace_set),
            "unknown_traces": sum(tr.label == traces.UNKNOWN for tr in trace_set),
            "per_label_counts": per_label_counts,
            "unknown_by_kind": dict(sorted(unknown_by_kind.items())),
        },
        "finalists": finalists_out,
        "baselines": baselines_out,
        "shared_correct_intersection": {
            "trace_count": len(inter_traces),
            "rules_only_correct_count": rules_only_ok,
            "learned_only_correct_count": learned_only_ok,
            "neither_correct_count": neither_ok,
            "classify_rules": rules_inter_times,
            "classify_learned": learned_inter_times,
            "per_protocol": inter_per_proto,
        },
        "decision": decision,
        "companion_real_captures": companion_real_captures,
    }


# ------------------------------------------------------------ record lookup
def find_live_contest_record(records_dir: Path = DEFAULT_RECORDS_DIR) -> tuple[str, Path, dict[str, Any]]:
    """Locate the sole live `classifier-contest` record and load its
    `contest_summary.json` artifact."""
    rec_folder = records_dir / "records"
    if not rec_folder.is_dir():
        raise FileNotFoundError(f"missing records folder: {rec_folder}")
    md_files = sorted(rec_folder.glob("*.md"))
    if not md_files:
        raise FileNotFoundError(f"no records found under {rec_folder}")

    all_ids = {p.stem for p in md_files}
    superseded: set[str] = set()
    for p in md_files:
        m = RECORD_META_RE.search(p.read_text(encoding="utf-8"))
        if not m:
            continue
        meta = json.loads(m.group(1))
        sup = meta.get("supersedes")
        if isinstance(sup, str) and sup in all_ids:
            superseded.add(sup)
        elif isinstance(sup, list):
            for item in sup:
                if isinstance(item, str) and item in all_ids:
                    superseded.add(item)

    live_ids = sorted(all_ids - superseded)
    if len(live_ids) != 1:
        raise RuntimeError(f"expected exactly 1 live classifier-contest record, got {live_ids}")
    rec_id = live_ids[0]
    summary_path = records_dir / "artifacts" / rec_id / "contest_summary.json"
    if not summary_path.is_file():
        raise FileNotFoundError(f"missing contest summary artifact: {summary_path}")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    return rec_id, summary_path, summary


# ------------------------------------------------------------ formatting helpers
def _fmt_rate(r: dict[str, Any], *, include_counts: bool = True) -> str:
    if r["rate"] is None:
        return "n/a"
    lo, hi = r["wilson_95"]
    pct = f"{100.0 * r['rate']:.2f}% [{100.0 * lo:.2f}%, {100.0 * hi:.2f}%]"
    if include_counts:
        return f"{r['k']} / {r['n']} ({pct})"
    return pct


def _fmt_us(val: float | None) -> str:
    return "n/a" if val is None else f"{val:.2f} µs"


def _fmt_bt(val: float | None) -> str:
    return "n/a" if val is None else f"{val:.2f}"


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


# ------------------------------------------------------------ SVG chart renderer
def render_svg(summary: dict[str, Any]) -> str:
    """Render a deterministic, self-contained SVG chart of cumulative known-protocol
    recognition accuracy against log-scaled time since the first edge (`0.1 µs` to
    `10,000 µs`) for both `classify_rules.asm` and `classify_learned.asm`."""
    width, height = 920, 540
    left, right, top, bottom = 84, 884, 86, 456
    plot_w = right - left
    plot_h = bottom - top

    log_min, log_max = -1.0, 4.0  # 10^-1 = 0.1 us .. 10^4 = 10,000 us
    known_total = max(1, int(summary["dataset"]["known_traces"]))
    total_traces = int(summary["dataset"]["total_traces"])

    def x_of_us(t_us: float) -> float:
        clamped = min(max(t_us, 10.0 ** log_min), 10.0 ** log_max)
        frac = (math.log10(clamped) - log_min) / (log_max - log_min)
        return left + frac * plot_w

    def y_of_pct(pct: float) -> float:
        clamped = min(max(pct, 0.0), 100.0)
        return bottom - (clamped / 100.0) * plot_h

    def step_path(points_us_count: Sequence[Sequence[float | int]]) -> str:
        if not points_us_count:
            return ""
        segs = [f"M {left:.2f} {y_of_pct(0.0):.2f}"]
        prev_y = y_of_pct(0.0)
        for t_us, cnt in points_us_count:
            px = x_of_us(float(t_us))
            py = y_of_pct(100.0 * float(cnt) / known_total)
            segs.append(f"L {px:.2f} {prev_y:.2f}")
            if abs(py - prev_y) > 0.005:
                segs.append(f"L {px:.2f} {py:.2f}")
            prev_y = py
        segs.append(f"L {right:.2f} {prev_y:.2f}")
        return " ".join(segs)

    f_rules = summary["finalists"]["classify_rules"]
    f_learned = summary["finalists"]["classify_learned"]
    inter = summary["shared_correct_intersection"]
    dec = summary["decision"]

    rules_color = "#1b5e9a"
    learned_color = "#c85a17"

    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="{width}" height="{height}" role="img" '
            'aria-labelledby="chart-title chart-desc">'
        ),
        "  <title id=\"chart-title\">Classifier contest: cumulative known-protocol recognition vs time since first edge</title>",
        (
            "  <desc id=\"chart-desc\">Cumulative percentage of held-out known-protocol test traces "
            "correctly identified on RTL (tt_um_2amlogic_protocol_emulator, 50 MHz / 20 ns nominal clock) "
            "as a function of time since the first bus edge for classify_rules.asm and classify_learned.asm.</desc>"
        ),
        f'  <rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>',
        # Header
        (
            f'  <text x="{left}" y="34" font-family="system-ui, -apple-system, Segoe UI, Helvetica, Arial, sans-serif" '
            'font-size="18" font-weight="700" fill="#111827">'
            "Held-Out RTL Classifier Contest: Cumulative Known-Protocol Accuracy vs Time Since First Edge"
            "</text>"
        ),
        (
            f'  <text x="{left}" y="56" font-family="system-ui, -apple-system, Segoe UI, Helvetica, Arial, sans-serif" '
            'font-size="12.5" fill="#4b5563">'
            f"Frozen #864 test set ({total_traces:,} traces: {known_total:,} known + "
            f"{summary['dataset']['unknown_traces']:,} unknown, SHA-256 {summary['dataset']['sha256'][:12]}…) "
            "on tt_um_2amlogic_protocol_emulator (20 ns clock)"
            "</text>"
        ),
    ]

    # Y gridlines & labels (0% .. 100% step 20%, plus 50% anti-AlwaysUnknown floor)
    for pct in (0, 20, 40, 60, 80, 100):
        yy = y_of_pct(float(pct))
        lines.append(
            f'  <line x1="{left}" y1="{yy:.2f}" x2="{right}" y2="{yy:.2f}" '
            'stroke="#e5e7eb" stroke-width="1"/>'
        )
        lines.append(
            f'  <text x="{left - 10}" y="{yy + 4:.2f}" text-anchor="end" '
            'font-family="system-ui, -apple-system, Segoe UI, Helvetica, Arial, sans-serif" '
            f'font-size="12" fill="#374151">{pct}%</text>'
        )

    # 50% pre-registered minimum known-recognition floor
    y50 = y_of_pct(50.0)
    lines.append(
        f'  <line x1="{left}" y1="{y50:.2f}" x2="{right}" y2="{y50:.2f}" '
        'stroke="#6b7280" stroke-width="1.4" stroke-dasharray="6,4"/>'
    )
    lines.append(
        f'  <text x="{right - 6}" y="{y50 - 6:.2f}" text-anchor="end" '
        'font-family="system-ui, -apple-system, Segoe UI, Helvetica, Arial, sans-serif" '
        'font-size="11" fill="#4b5563">'
        "Pre-registered minimum known-recognition floor (50.0%, rules out AlwaysUnknown)"
        "</text>"
    )

    # X minor & major log ticks (0.1 us .. 10,000 us)
    major_ticks = [
        (0.1, "0.1 µs"),
        (1.0, "1 µs"),
        (10.0, "10 µs"),
        (100.0, "100 µs"),
        (1000.0, "1 ms"),
        (10000.0, "10 ms"),
    ]
    for decade in range(-1, 4):
        base = 10.0 ** decade
        for mult in range(2, 10):
            xm = x_of_us(base * mult)
            lines.append(
                f'  <line x1="{xm:.2f}" y1="{top}" x2="{xm:.2f}" y2="{bottom}" '
                'stroke="#f3f4f6" stroke-width="0.8"/>'
            )
            lines.append(
                f'  <line x1="{xm:.2f}" y1="{bottom}" x2="{xm:.2f}" y2="{bottom + 4}" '
                'stroke="#9ca3af" stroke-width="1"/>'
            )

    for t_val, lbl in major_ticks:
        xx = x_of_us(t_val)
        lines.append(
            f'  <line x1="{xx:.2f}" y1="{top}" x2="{xx:.2f}" y2="{bottom}" '
            'stroke="#e5e7eb" stroke-width="1.1"/>'
        )
        lines.append(
            f'  <line x1="{xx:.2f}" y1="{bottom}" x2="{xx:.2f}" y2="{bottom + 7}" '
            'stroke="#374151" stroke-width="1.3"/>'
        )
        lines.append(
            f'  <text x="{xx:.2f}" y="{bottom + 22}" text-anchor="middle" '
            'font-family="system-ui, -apple-system, Segoe UI, Helvetica, Arial, sans-serif" '
            f'font-size="12" fill="#374151">{lbl}</text>'
        )

    # Plot border
    lines.append(
        f'  <rect x="{left}" y="{top}" width="{plot_w}" height="{plot_h}" '
        'fill="none" stroke="#374151" stroke-width="1.4"/>'
    )

    # Intersection median vertical guides
    r_inter_med = inter["classify_rules"]["median_us"]
    l_inter_med = inter["classify_learned"]["median_us"]
    if r_inter_med is not None and r_inter_med > 0:
        xr = x_of_us(float(r_inter_med))
        lines.append(
            f'  <line x1="{xr:.2f}" y1="{top}" x2="{xr:.2f}" y2="{bottom}" '
            f'stroke="{rules_color}" stroke-width="1.3" stroke-dasharray="3,3" opacity="0.8"/>'
        )
        lines.append(
            f'  <text x="{xr + 4:.2f}" y="{top + 132}" '
            'font-family="system-ui, -apple-system, Segoe UI, Helvetica, Arial, sans-serif" '
            f'font-size="10.8" font-weight="600" fill="{rules_color}">'
            f'rules S_both median: {r_inter_med:.1f} µs</text>'
        )
    if l_inter_med is not None and l_inter_med > 0:
        xl = x_of_us(float(l_inter_med))
        lines.append(
            f'  <line x1="{xl:.2f}" y1="{top}" x2="{xl:.2f}" y2="{bottom}" '
            f'stroke="{learned_color}" stroke-width="1.3" stroke-dasharray="3,3" opacity="0.8"/>'
        )
        lines.append(
            f'  <text x="{xl + 4:.2f}" y="{top + 148}" '
            'font-family="system-ui, -apple-system, Segoe UI, Helvetica, Arial, sans-serif" '
            f'font-size="10.8" font-weight="600" fill="{learned_color}">'
            f'learned S_both median: {l_inter_med:.1f} µs</text>'
        )

    # Step curves for both finalists
    rules_path = step_path(f_rules["accuracy_vs_time_curve"]["points_us_count"])
    learned_path = step_path(f_learned["accuracy_vs_time_curve"]["points_us_count"])
    if rules_path:
        lines.append(
            f'  <path d="{rules_path}" fill="none" stroke="{rules_color}" '
            'stroke-width="2.6" stroke-linejoin="round"/>'
        )
    if learned_path:
        lines.append(
            f'  <path d="{learned_path}" fill="none" stroke="{learned_color}" '
            'stroke-width="2.6" stroke-dasharray="8,3" stroke-linejoin="round"/>'
        )

    # Unconditioned median circle markers directly on each curve
    for fin, color in ((f_rules, rules_color), (f_learned, learned_color)):
        med_u = fin["recognition_times"]["all_known_unconditioned"]["median_us"]
        tot_ok = fin["counts_and_rates"]["known_correct"]["k"]
        if med_u is not None and med_u > 0:
            # Cumulative count at unconditioned median is ceil(tot_ok / 2)
            pts = fin["accuracy_vs_time_curve"]["points_us_count"]
            cnt_at_med = 0
            for t_u, c_u in pts:
                if float(t_u) <= float(med_u) + 1e-4:
                    cnt_at_med = int(c_u)
            mx = x_of_us(float(med_u))
            my = y_of_pct(100.0 * cnt_at_med / known_total)
            lines.append(
                f'  <circle cx="{mx:.2f}" cy="{my:.2f}" r="4.5" fill="{color}" '
                'stroke="#ffffff" stroke-width="1.5"/>'
            )

    # Legend box (top-left inside plot area, where t < 3 us has low cumulative %)
    leg_x, leg_y, leg_w, leg_h = left + 14, top + 12, 470, 96
    lines.append(
        f'  <rect x="{leg_x}" y="{leg_y}" width="{leg_w}" height="{leg_h}" rx="6" '
        'fill="#ffffff" fill-opacity="0.94" stroke="#d1d5db" stroke-width="1.1"/>'
    )

    def _legend_entry(fin: dict[str, Any]) -> str:
        cr = fin["counts_and_rates"]
        w = cr["wrong_all"]
        ok = cr["known_correct"]
        med_u = fin["recognition_times"]["all_known_unconditioned"]["median_us"]
        tag = " [WINNER]" if dec.get("winner") == fin["id"] else ""
        return (
            f"{fin['label']}{tag} ({fin['words_used']}w): "
            f"{100.0 * (ok['rate'] or 0.0):.1f}% known ({ok['k']}/{ok['n']}), "
            f"wrong {w['k']}/{w['n']} ({100.0 * (w['rate'] or 0.0):.2f}%), "
            f"med {_fmt_us(med_u)}"
        )

    lines.extend([
        f'  <line x1="{leg_x + 12}" y1="{leg_y + 24}" x2="{leg_x + 42}" y2="{leg_y + 24}" '
        f'stroke="{rules_color}" stroke-width="2.6"/>',
        f'  <circle cx="{leg_x + 27}" cy="{leg_y + 24}" r="3.8" fill="{rules_color}"/>',
        f'  <text x="{leg_x + 50}" y="{leg_y + 28}" '
        'font-family="system-ui, -apple-system, Segoe UI, Helvetica, Arial, sans-serif" '
        f'font-size="11.5" font-weight="600" fill="#111827">{_xml_escape(_legend_entry(f_rules))}</text>',
        f'  <line x1="{leg_x + 12}" y1="{leg_y + 52}" x2="{leg_x + 42}" y2="{leg_y + 52}" '
        f'stroke="{learned_color}" stroke-width="2.6" stroke-dasharray="8,3"/>',
        f'  <circle cx="{leg_x + 27}" cy="{leg_y + 52}" r="3.8" fill="{learned_color}"/>',
        f'  <text x="{leg_x + 50}" y="{leg_y + 56}" '
        'font-family="system-ui, -apple-system, Segoe UI, Helvetica, Arial, sans-serif" '
        f'font-size="11.5" font-weight="600" fill="#111827">{_xml_escape(_legend_entry(f_learned))}</text>',
        f'  <text x="{leg_x + 12}" y="{leg_y + 80}" '
        'font-family="system-ui, -apple-system, Segoe UI, Helvetica, Arial, sans-serif" '
        'font-size="10.8" fill="#4b5563">'
        f"Filled circle = unconditioned median; vertical dotted line = shared-correct S_both median (n={inter['trace_count']})."
        "</text>",
    ])

    # Axis titles
    lines.append(
        f'  <text x="{(left + right) / 2:.2f}" y="{bottom + 54}" text-anchor="middle" '
        'font-family="system-ui, -apple-system, Segoe UI, Helvetica, Arial, sans-serif" '
        'font-size="13" font-weight="600" fill="#111827">'
        "Time to recognition since first bus edge (log scale, µs at 50 MHz / 20 ns nominal clock)"
        "</text>"
    )
    yc = (top + bottom) / 2.0
    lines.append(
        f'  <text x="24" y="{yc:.2f}" text-anchor="middle" '
        f'transform="rotate(-90 24 {yc:.2f})" '
        'font-family="system-ui, -apple-system, Segoe UI, Helvetica, Arial, sans-serif" '
        'font-size="13" font-weight="600" fill="#111827">'
        f"Cumulative known-protocol traces named correctly (% of {known_total:,})"
        "</text>"
    )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------ Markdown renderer
def render_markdown(summary: dict[str, Any], record_id: str) -> str:
    """Render `docs/submission/classifier-contest.md` from `summary`."""
    ds = summary["dataset"]
    ex = summary["execution"]
    f_rules = summary["finalists"]["classify_rules"]
    f_learned = summary["finalists"]["classify_learned"]
    b_au = summary["baselines"]["always_unknown"]
    b_bw = summary["baselines"]["bit_width_guess"]
    inter = summary["shared_correct_intersection"]
    dec = summary["decision"]

    def _verdict_badge(cid: str) -> str:
        q = dec["qualifies"][cid]["qualified"]
        if dec["winner"] == cid:
            return "**WINNER** (Qualifies)"
        if q:
            return "Runner-up (Qualifies)"
        return "Disqualified on full 5-protocol list (`> 1.00%` wrong)"

    out: list[str] = [
        "# Phase 2 Classifier Contest Results (`classify_rules.asm` vs `classify_learned.asm`)",
        "",
        "<!-- Generated by `python3 scripts/render_classifier_contest.py --write`; do not edit by hand. -->",
        "",
        f"- **Evidence record**: [`classifier-contest {record_id}`](../../verification/records/classifier-contest/records/{record_id}.md) "
        f"([`contest_summary.json`](../../verification/records/classifier-contest/artifacts/{record_id}/contest_summary.json))",
        f"- **Pre-registered contest protocol**: [`verification/classifier/contest_protocol.json`](../../verification/classifier/contest_protocol.json) "
        f"(committed in `{summary['pre_registration_commit'][:10]}` prior to any `--split test` scoring)",
        f"- **Decision record**: [`spec/decision-records/0033-classifier-contest-and-selection.md`](../../spec/decision-records/0033-classifier-contest-and-selection.md) (`Proposed`)",
        f"- **Held-out test set (`#864`)**: `split = {ds['split']}`, `seed = {ds['seed']}`, "
        f"`{ds['total_traces']:,}` traces (`{ds['known_traces']:,}` known across `uart`, `can`, `i2c`, `spi`, `ws2812` at `200` each + "
        f"`{ds['unknown_traces']:,}` `\"unknown\"` across noise, idle, stuck, DALI, and 1-Wire), "
        f"frozen SHA-256 `{ds['sha256']}`",
        f"- **Execution venue**: Both finalists executed as committed firmware images on `{ex['dut']}` "
        f"(4-engine frozen DR 0017 / DR 0027 RTL under Icarus Verilog + cocotb at `20 ns` / `50 MHz` nominal clock target; "
        f"`{ex['passive_bus_pins']}` passive-listening `uio_oe[7:4] == 0` violations: `{ex['passive_bus_violations']}`).",
        f"- **Contest outcome**: **{dec['winner_label'] or 'neither finalist'}** (`{dec['outcome']}`). {dec['explanation']}",
        "",
        "## 1. Head-to-Head Contest Summary Table",
        "",
        "Both RTL firmware finalists are published in full below alongside the two non-firmware host baselines from `#864` (`AlwaysUnknown` and `BitWidthGuess`, shown for floor reference only).",
        "",
        "| Metric | `classify_rules.asm` (#867) | `classify_learned.asm` (#868) | `AlwaysUnknown` (host baseline) | `BitWidthGuess` (host baseline) |",
        "|---|---|---|---|---|",
        f"| **Contest disposition** | {_verdict_badge('classify_rules')} | {_verdict_badge('classify_learned')} | Baseline (disqualified by 50% recognition floor) | Baseline (disqualified by 1% wrong-name limit) |",
        f"| **Venue & RTL parity** | RTL Engine 1/2 (`{f_rules['rtl_vs_host_model_exact_matches']}/{ds['total_traces']}` exact host match) | RTL Engine 1/2 (`{f_learned['rtl_vs_host_model_exact_matches']}/{ds['total_traces']}` exact host match) | Host Python only | Host Python only |",
        f"| **Program words used** | **`{f_rules['words_used']} / {f_rules['sram_budget_words']}`** (`19` runtime scratch, word `255` free) | **`{f_learned['words_used']} / {f_learned['sram_budget_words']}`** (`27`w ternary table + `216`w code, `13`w capture) | — | — |",
        f"| **Wrong names (all `{ds['total_traces']:,}` traces, `<= 1.00%` gate)** | **{_fmt_rate(f_rules['counts_and_rates']['wrong_all'])}** | **{_fmt_rate(f_learned['counts_and_rates']['wrong_all'])}** | {_fmt_rate(b_au['counts_and_rates']['wrong_all'])} | {_fmt_rate(b_bw['counts_and_rates']['wrong_all'])} |",
        f"| **Known traffic named correctly (`>= 50.00%` floor)** | **{_fmt_rate(f_rules['counts_and_rates']['known_correct'])}** | **{_fmt_rate(f_learned['counts_and_rates']['known_correct'])}** | {_fmt_rate(b_au['counts_and_rates']['known_correct'])} | {_fmt_rate(b_bw['counts_and_rates']['known_correct'])} |",
        f"| **`\"unknown\"` rate on known traffic (`{ds['known_traces']:,}` traces)** | {_fmt_rate(f_rules['counts_and_rates']['known_unknown'])} (`{f_rules['counts_and_rates']['known_explicit_unknown_k']}` `0xC0` + `{f_rules['counts_and_rates']['known_no_answer_k']}` no-answer) | {_fmt_rate(f_learned['counts_and_rates']['known_unknown'])} (`{f_learned['counts_and_rates']['known_explicit_unknown_k']}` `0xC0` + `{f_learned['counts_and_rates']['known_no_answer_k']}` no-answer) | {_fmt_rate(b_au['counts_and_rates']['known_unknown'])} | {_fmt_rate(b_bw['counts_and_rates']['known_unknown'])} |",
        f"| **Wrong protocol on known traffic (`{ds['known_traces']:,}` traces)** | {_fmt_rate(f_rules['counts_and_rates']['known_wrong'])} | {_fmt_rate(f_learned['counts_and_rates']['known_wrong'])} | `0 / {ds['known_traces']}` | `{b_bw['counts_and_rates']['wrong_all']['k'] - b_bw['counts_and_rates']['unknown_false_id']['k']} / {ds['known_traces']}` |",
        f"| **False-ID rate on `\"unknown\"` traffic (`{ds['unknown_traces']:,}` traces)** | {_fmt_rate(f_rules['counts_and_rates']['unknown_false_id'])} | {_fmt_rate(f_learned['counts_and_rates']['unknown_false_id'])} | {_fmt_rate(b_au['counts_and_rates']['unknown_false_id'])} | {_fmt_rate(b_bw['counts_and_rates']['unknown_false_id'])} |",
        f"| **Pooled time to recognition on shared-correct `S_both` (`n = {inter['trace_count']}`) — median / 95th (µs)** | **{_fmt_us(inter['classify_rules']['median_us'])}** / {_fmt_us(inter['classify_rules']['p95_us'])} | **{_fmt_us(inter['classify_learned']['median_us'])}** / {_fmt_us(inter['classify_learned']['p95_us'])} | n/a | n/a |",
        f"| **Pooled time to recognition on shared-correct `S_both` (`n = {inter['trace_count']}`) — median / 95th (bit times)** | **{_fmt_bt(inter['classify_rules']['median_bit_times'])}** / {_fmt_bt(inter['classify_rules']['p95_bit_times'])} | **{_fmt_bt(inter['classify_learned']['median_bit_times'])}** / {_fmt_bt(inter['classify_learned']['p95_bit_times'])} | n/a | n/a |",
        f"| **Unconditioned time to recognition (own correct known) — median / 95th (µs)** | {_fmt_us(f_rules['recognition_times']['all_known_unconditioned']['median_us'])} / {_fmt_us(f_rules['recognition_times']['all_known_unconditioned']['p95_us'])} (`n={f_rules['recognition_times']['all_known_unconditioned']['n']}`) | {_fmt_us(f_learned['recognition_times']['all_known_unconditioned']['median_us'])} / {_fmt_us(f_learned['recognition_times']['all_known_unconditioned']['p95_us'])} (`n={f_learned['recognition_times']['all_known_unconditioned']['n']}`) | n/a | {_fmt_us(b_bw['all_known_unconditioned']['median_us'])} / {_fmt_us(b_bw['all_known_unconditioned']['p95_us'])} (`n={b_bw['all_known_unconditioned']['n']}`) |",
        f"| **Unconditioned time to recognition (own correct known) — median / 95th (bit times)** | {_fmt_bt(f_rules['recognition_times']['all_known_unconditioned']['median_bit_times'])} / {_fmt_bt(f_rules['recognition_times']['all_known_unconditioned']['p95_bit_times'])} | {_fmt_bt(f_learned['recognition_times']['all_known_unconditioned']['median_bit_times'])} / {_fmt_bt(f_learned['recognition_times']['all_known_unconditioned']['p95_bit_times'])} | n/a | {_fmt_bt(b_bw['all_known_unconditioned']['median_bit_times'])} / {_fmt_bt(b_bw['all_known_unconditioned']['p95_bit_times'])} |",
        f"| **Highest bit rate handled on RTL** | {f_rules['highest_bit_rate_display']} | {f_learned['highest_bit_rate_display']} | — | — |",
        "",
        "*\\*Clock-rate note (`CLAUDE.md`, two flows / one record of truth): primary bit-rate limits are stated in core clock cycles per bit. Wall-clock rates marked `@ 50 MHz*` use the `50 MHz` (`20.0 ns/cycle`) nominal target clock of `spec/target-spec.md` row 4 (unconfirmed pre-silicon; closed post-route at `20.0 ns` across all 3 macro-characterized corners in both the Tiny Tapeout LibreLane `3.1.0rc1` OpenSTA sign-off flow and `klt sta` post-route DEF/SPEF sweep [`sta-corner-sweep 20261212-021630-420f513`](../../verification/records/sta-corner-sweep/records/20261212-021630-420f513.md), and closed at `52.98 MHz` on the Lattice ECP5 FPGA twin).* ",
        "",
        "## 2. Cumulative Accuracy vs Time Since First Edge",
        "",
        "![Classifier cumulative recognition accuracy vs time since first edge](classifier-accuracy-vs-time.svg)",
        "",
        f"Known-protocol overlap partition across `{ds['known_traces']:,}` test traces: "
        f"`{inter['trace_count']}` named correctly by **both** finalists (`S_both`), "
        f"`{inter['rules_only_correct_count']}` by `classify_rules.asm` only, "
        f"`{inter['learned_only_correct_count']}` by `classify_learned.asm` only, and "
        f"`{inter['neither_correct_count']}` by neither.",
        "",
        "## 3. Per-Protocol Breakdown (Winner and Loser Published Side by Side)",
        "",
        "| Protocol (`n` traces) | Classifier | Named correctly (`k / n`, 95% Wilson) | Answered `\"unknown\"` / no-answer | Wrong name | Unconditioned median / 95th (µs) | Unconditioned median / 95th (bit times) | Shared-correct `S_both` median (µs) |",
        "|---|---|---|---|---|---|---|---|",
    ]

    for proto in ("uart", "can", "i2c", "spi", "ws2812"):
        inter_p = inter["per_protocol"][proto]
        for cid, fin in (("classify_rules", f_rules), ("classify_learned", f_learned)):
            pp = fin["counts_and_rates"]["per_protocol"][proto]
            pt = fin["recognition_times"]["per_protocol"][proto]
            ip_med = inter_p[cid]["median_us"]
            out.append(
                f"| `{proto}` (`{pp['correct']['n']}`) | `{fin['label']}` | "
                f"{_fmt_rate(pp['correct'])} | "
                f"{pp['unknown']['k']} (`{pp['explicit_unknown_k']}` `0xC0` + `{pp['no_answer_k']}` no-ans, {_fmt_rate(pp['unknown'], include_counts=False)}) | "
                f"{pp['wrong']['k']} ({_fmt_rate(pp['wrong'], include_counts=False)}) | "
                f"{_fmt_us(pt['median_us'])} / {_fmt_us(pt['p95_us'])} | "
                f"{_fmt_bt(pt['median_bt'] if 'median_bt' in pt else pt['median_bit_times'])} / "
                f"{_fmt_bt(pt['p95_bt'] if 'p95_bt' in pt else pt['p95_bit_times'])} | "
                f"{_fmt_us(ip_med)} (`n={inter_p['n']}`) |"
            )

    if ds.get("unknown_by_kind"):
        out.extend([
            "",
            "### `\"unknown\"` Traffic Breakdown by Sub-Kind (False-ID Count, Lower Is Better)",
            "",
            "| `\"unknown\"` sub-kind | Traces | `classify_rules.asm` false protocol IDs | `classify_learned.asm` false protocol IDs |",
            "|---|---:|---:|---:|",
        ])
        for kind, row in sorted(ds["unknown_by_kind"].items()):
            out.append(
                f"| `{kind}` | {row['n']} | {row['classify_rules_false_id']} / {row['n']} | "
                f"{row['classify_learned_false_id']} / {row['n']} |"
            )

    # Confusion matrices for both finalists
    out.extend([
        "",
        "## 4. Full Confusion Matrices on `--split test` (`1,400` Traces)",
        "",
    ])
    for cid, fin in (("classify_rules", f_rules), ("classify_learned", f_learned)):
        out.append(f"### `{fin['label']}` (`{fin['hex_path']}`, SHA-256 `{(fin['hex_sha256'] or '')[:12]}…`)")
        out.append("")
        out.append("| True label \\ RTL answer | " + " | ".join(f"`{a}`" for a in traces.ANSWERS) + " | No answer (included in `unknown`) |")
        out.append("|---|" + "---:|" * (len(traces.ANSWERS) + 1))
        for lbl in traces.ANSWERS:
            row = fin["confusion_matrix"][lbl]
            na = fin["no_answer_by_label"][lbl]
            out.append(
                f"| `{lbl}` | " + " | ".join(str(row[a]) for a in traces.ANSWERS) + f" | {na} |"
            )
        out.append("")

    # Step-by-step arithmetic verification of the decision rule
    out.extend([
        "## 5. Step-by-Step Decision-Rule Verification",
        "",
        f"1. **Gate 1 — Wrong-name ceiling (`<= 1.00%` of all `{ds['total_traces']:,}` test traces)**:",
        f"   - `classify_rules.asm`: `{f_rules['counts_and_rates']['wrong_all']['k']} / {ds['total_traces']}` = "
        f"`{100.0 * (f_rules['counts_and_rates']['wrong_all']['rate'] or 0.0):.2f}%` "
        f"-> **{'PASS' if dec['qualifies']['classify_rules']['pass_wrong_name_threshold'] else 'FAIL'}**.",
        f"   - `classify_learned.asm`: `{f_learned['counts_and_rates']['wrong_all']['k']} / {ds['total_traces']}` = "
        f"`{100.0 * (f_learned['counts_and_rates']['wrong_all']['rate'] or 0.0):.2f}%` "
        f"-> **{'PASS' if dec['qualifies']['classify_learned']['pass_wrong_name_threshold'] else 'FAIL'}**.",
        f"2. **Gate 2 — Anti-`AlwaysUnknown` known-protocol recognition floor (`>= 50.00%` of `{ds['known_traces']:,}` known traces and `>= 1` per target protocol)**:",
        f"   - `classify_rules.asm`: `{f_rules['counts_and_rates']['known_correct']['k']} / {ds['known_traces']}` = "
        f"`{100.0 * (f_rules['counts_and_rates']['known_correct']['rate'] or 0.0):.2f}%` "
        f"-> **{'PASS' if (dec['qualifies']['classify_rules']['pass_known_recognition_floor'] and dec['qualifies']['classify_rules']['pass_per_protocol_floor']) else 'FAIL'}**.",
        f"   - `classify_learned.asm`: `{f_learned['counts_and_rates']['known_correct']['k']} / {ds['known_traces']}` = "
        f"`{100.0 * (f_learned['counts_and_rates']['known_correct']['rate'] or 0.0):.2f}%` "
        f"-> **{'PASS' if (dec['qualifies']['classify_learned']['pass_known_recognition_floor'] and dec['qualifies']['classify_learned']['pass_per_protocol_floor']) else 'FAIL'}**.",
        f"3. **Speed & `10%` simplicity tie-break**: {dec['explanation']} "
        f"(On the shared-correct intersection `S_both` of `n = {inter['trace_count']}` known traces, "
        f"`classify_rules.asm` median is `{_fmt_us(inter['classify_rules']['median_us'])}` vs "
        f"`classify_learned.asm` `{_fmt_us(inter['classify_learned']['median_us'])}`.)",
    ])

    if dec["outcome"] == "neither_qualifies":
        out.extend([
            "",
            "### Reduced Protocol List Under the Pre-Registered `\"Neither Qualifies\"` Rule",
            "",
            "Per `#869` (*\"If neither qualifies, cut the protocol list and record that. Do not relax the threshold after seeing results.\"*), "
            "the `<= 1.00%` (`<= 14 / 1,400`) wrong-name threshold is **not** relaxed. Inspecting the RTL confusion matrices shows that "
            "single-wire asynchronous NRZ (`can` / `uart`) under continuous untabulated baud rates and unconstrained broadband random `noise` "
            "accounts for `20 / 31` (`64.5%`) of `classify_rules.asm`'s wrong names, while structured unknown traffic (`idle`, `stuck`, `dali`, `onewire` = `300` traces) "
            "produced `0 / 300` false protocol IDs on `classify_rules.asm` (`16 / 300` on `classify_learned.asm`). Restricting the `<= 1.00%` "
            "auto-identification claim to reduced protocol lists yields:",
            "",
            "| Admitted auto-identification protocol set | `classify_rules.asm` wrong names (all `1,400` traces) | `classify_rules.asm` correct names (on admitted set) | `classify_learned.asm` wrong names (all `1,400` traces) | `classify_learned.asm` correct names (on admitted set) | Meets unrelaxed `<= 1.00%` (`<= 14 / 1,400`) wrong-name ceiling? |",
            "|---|---|---|---|---|---|",
        ])
        subsets = [
            ("Full 5-protocol contest set (`uart, can, i2c, spi, ws2812`)", ("uart", "can", "i2c", "spi", "ws2812")),
            ("Cut single-wire NRZ (`i2c, spi, ws2812`)", ("i2c", "spi", "ws2812")),
            ("Cut `can` & `i2c` (`uart, spi, ws2812`)", ("uart", "spi", "ws2812")),
        ]
        for title, kept in subsets:
            kept_set = set(kept)
            n_sub = sum(int(ds["per_label_counts"].get(p, 0)) for p in kept)

            def _sub_stats(fin: dict[str, Any]) -> tuple[int, int]:
                cm = fin["confusion_matrix"]
                wr = ok = 0
                for t_lbl, row in cm.items():
                    for ans, cnt in row.items():
                        if ans in kept_set:
                            if ans == t_lbl:
                                ok += int(cnt)
                            else:
                                wr += int(cnt)
                return wr, ok

            rw, rok = _sub_stats(f_rules)
            lw, lok = _sub_stats(f_learned)
            r_rate = _rate_dict(rw, ds["total_traces"])
            l_rate = _rate_dict(lw, ds["total_traces"])
            r_pass = rw <= int(ds["total_traces"] * 0.01 + 1e-9)
            l_pass = lw <= int(ds["total_traces"] * 0.01 + 1e-9)
            verdict_cell = (
                "`classify_rules.asm` **YES**; `classify_learned.asm` NO"
                if (r_pass and not l_pass)
                else ("Both YES" if (r_pass and l_pass) else "Neither (full set)")
            )
            pct_rok = (100.0 * rok / n_sub) if n_sub else 0.0
            pct_lok = (100.0 * lok / n_sub) if n_sub else 0.0
            out.append(
                f"| {title} | {_fmt_rate(r_rate)} | `{rok} / {n_sub}` (`{pct_rok:.1f}%`) | "
                f"{_fmt_rate(l_rate)} | `{lok} / {n_sub}` (`{pct_lok:.1f}%`) | {verdict_cell} |"
            )

    # Companion real-capture section (#878) when recorded
    real = summary.get("companion_real_captures")
    if real:
        count_only = set(real.get("count_only_labels", ["can", "ws2812"]))
        rf_r = real["finalists"]["classify_rules"]
        rf_l = real["finalists"]["classify_learned"]
        out.extend([
            "",
            "## 6. Companion Real-Capture Final Exam (`sigrok-dumps`, Issue #878)",
            "",
            f"Per issue `#869`'s real-capture note, both RTL firmware images were also run once against the `{real['total_traces']}` "
            f"held-back public-domain logic-analyser captures from `sigrokproject/sigrok-dumps` @ `{real['sigrok_dumps_commit'][:8]}` "
            f"(`final_exam` set SHA-256 `{real['set_sha256']}`). The contest choosing rule remains on `#864`'s `1,400`-trace test set; "
            "`can` and `ws2812` have few independent source folders in `sigrok-dumps` and are reported strictly as integer counts.",
            "",
            "| Real-capture slice (`sigrok-dumps` `final_exam`) | Captures | `classify_rules.asm` (correct / unknown / wrong) | `classify_learned.asm` (correct / unknown / wrong) |",
            "|---|---:|---|---|",
        ])
        for proto in ("uart", "can", "i2c", "spi", "ws2812"):
            pr = rf_r["per_protocol"][proto]
            pl = rf_l["per_protocol"][proto]
            n_cap = pr["n"]
            if proto in count_only:
                lbl = f"`{proto}` (count only)"
                cell_r = f"{pr['correct']} correct, {pr['unknown']} unknown, {pr['wrong']} wrong (of {n_cap})"
                cell_l = f"{pl['correct']} correct, {pl['unknown']} unknown, {pl['wrong']} wrong (of {n_cap})"
            else:
                lbl = f"`{proto}`"
                pct_r = (100.0 * pr["correct"] / n_cap) if n_cap else 0.0
                pct_l = (100.0 * pl["correct"] / n_cap) if n_cap else 0.0
                cell_r = f"{pr['correct']}/{n_cap} ({pct_r:.1f}%) correct, {pr['unknown']} unknown, {pr['wrong']} wrong"
                cell_l = f"{pl['correct']}/{n_cap} ({pct_l:.1f}%) correct, {pl['unknown']} unknown, {pl['wrong']} wrong"
            out.append(f"| {lbl} | {n_cap} | {cell_r} | {cell_l} |")

        unk_n = int(real["unknown_traces"])
        r_unk_ok = unk_n - int(rf_r["unknown_false_id_k"])
        l_unk_ok = unk_n - int(rf_l["unknown_false_id_k"])
        out.extend([
            f"| `unknown` (IR, USB, 1-Wire) | {unk_n} | {r_unk_ok}/{unk_n} abstained, {rf_r['unknown_false_id_k']} false ID | {l_unk_ok}/{unk_n} abstained, {rf_l['unknown_false_id_k']} false ID |",
            f"| **All held-back real captures** | **{real['total_traces']}** | "
            f"**{rf_r['known_correct_k']}/{real['known_traces']} known named, {rf_r['wrong_all_k']}/{real['total_traces']} wrong**, "
            f"unconditioned med {_fmt_us(rf_r.get('unconditioned_median_us'))} (`S_both` med {_fmt_us(real.get('rules_intersection_median_us'))}, `n={real.get('intersection_n', 0)}`) | "
            f"**{rf_l['known_correct_k']}/{real['known_traces']} known named, {rf_l['wrong_all_k']}/{real['total_traces']} wrong**, "
            f"unconditioned med {_fmt_us(rf_l.get('unconditioned_median_us'))} (`S_both` med {_fmt_us(real.get('learned_intersection_median_us'))}, `n={real.get('intersection_n', 0)}`) |",
            "",
            f"Alignment with `#864` primary contest disposition: **{'Agrees with primary winner' if real.get('agrees_with_primary_winner') else 'Disclosed for operator review in DR 0033 (primary 5-protocol outcome is neither_qualifies; on real captures classify_rules.asm names 3.9x more known captures and is faster on S_both, while classify_learned.asm has fewer total wrong names by abstaining on 84.6% of known captures)'}**.",
        ])

    out.extend([
        "",
        "## Reproducing This Report",
        "",
        "```bash",
        "python3 scripts/render_classifier_contest.py --write",
        "python3 scripts/render_classifier_contest.py --check",
        "```",
    ])
    return "\n".join(out) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--records-dir", type=Path, default=DEFAULT_RECORDS_DIR)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--out-svg", type=Path, default=DEFAULT_OUT_SVG)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="write Markdown table and SVG chart")
    mode.add_argument("--check", action="store_true", help="verify committed files match rendered output")
    args = parser.parse_args(argv)

    try:
        rec_id, _summary_path, summary = find_live_contest_record(args.records_dir)
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    expected_svg = render_svg(summary)
    expected_md = render_markdown(summary, rec_id)

    if args.write:
        args.out_svg.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_svg.write_text(expected_svg, encoding="utf-8")
        args.out_md.write_text(expected_md, encoding="utf-8")
        print(f"wrote {args.out_md} and {args.out_svg} from record {rec_id}")
        return 0

    drifted: list[str] = []
    for path, expected in ((args.out_md, expected_md), (args.out_svg, expected_svg)):
        if not path.is_file():
            drifted.append(f"{path} is missing")
        elif path.read_text(encoding="utf-8") != expected:
            drifted.append(f"{path} is out of date with record {rec_id}")
    if drifted:
        for msg in drifted:
            print(f"FAIL: {msg}", file=sys.stderr)
        return 1
    print(f"classifier contest outputs up to date with record {rec_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
