"""Anonymized summaries and exact paired inference for RQ3."""

from __future__ import annotations

import re
from collections import Counter
from math import comb, fsum, isfinite
from statistics import mean, median

from rq3_protocol import EFFORT, MODEL

POLICY_FILES = {
    "naive_retry": "policy_naive.json",
    "full_recompile": "policy_full_recompile.json",
    "culprit_full": "policy_culprit.json",
    "culprit_no_dce": "policy_no_dce.json",
}
POLICIES = ("one_shot", *POLICY_FILES)
INVARIANTS = (*(f"E{i:03d}" for i in range(13)), "W001", "schema", "blueprint", "other")
TOKENS = ("input_tokens", "output_tokens", "reasoning_tokens")
COSTS = (
    "llm_calls", "repair_calls", *TOKENS, "e2e_wall_clock_s", "cegis_wall_clock_s",
    "clingo_verify_s", "clingo_verify_pct_of_cegis",
)


def clopper_pearson(successes, n, alpha=0.05):
    """Invert the two binomial tails without a normal approximation."""
    if not (0 <= successes <= n and 0 < alpha < 1):
        raise ValueError("invalid binomial interval arguments")
    if not n:
        return None

    def increasing_tail_root(first):
        coefficients = [comb(n, k) for k in range(first, n + 1)]
        lo, hi = 0.0, 1.0
        for _ in range(60):
            p = (lo + hi) / 2
            tail = fsum(c * p**k * (1 - p)**(n - k) for k, c in enumerate(coefficients, start=first))
            if tail < alpha / 2:
                lo = p
            else:
                hi = p
        return (lo + hi) / 2

    lower = increasing_tail_root(successes) if successes else 0.0
    upper = 1 - increasing_tail_root(n - successes) if successes < n else 1.0
    return [lower, upper]


def exact_mcnemar(culprit_only, comparison_only):
    """Two-sided binomial p-value conditional on the number of discordant pairs."""
    if min(culprit_only, comparison_only) < 0:
        raise ValueError("discordant counts must be nonnegative")
    discordant = culprit_only + comparison_only
    tail = sum(comb(discordant, k) for k in range(min(culprit_only, comparison_only) + 1))
    return min(1.0, 2 * tail / (1 << discordant))


def failure_histogram(failures, blueprint_failures=()):
    counts = dict.fromkeys(INVARIANTS, 0)
    for failure in failures:
        match = re.match(r"^([EW]\d{3})(?:\s|:|$)", failure)
        if match and match[1] in counts:
            bucket = match[1]
        elif failure in blueprint_failures:
            bucket = "blueprint"
        elif failure.startswith(("schema ", "parse ", "사건 형식 또는 ASP 오류:", "StoryCase.validate_pack:")):
            bucket = "schema"
        else:
            bucket = "other"
        counts[bucket] += 1
    return counts


def usage_totals(calls):
    totals = {}
    for key in TOKENS:
        values = [call[key] for call in calls]
        totals[key] = None if None in values else sum(values)
    return totals


def _pass_rates(rows):
    def rate(passed):
        return {"n": len(rows), "passed": passed, "pass_rate": passed / len(rows) if rows else None,
                "clopper_pearson_95": clopper_pearson(passed, len(rows))}

    return {name: rate(sum(row["policies"][name]["passed"] for row in rows)) for name in POLICIES}


def _mcnemar(rows, vs):
    counts = Counter((row["policies"]["culprit_full"]["passed"], row["policies"][vs]["passed"]) for row in rows)
    b, c = counts[True, False], counts[False, True]
    return {
        "primary": vs == "naive_retry", "n": len(rows), "culprit_only": b, "comparison_only": c,
        "both_passed": counts[True, True], "neither_passed": counts[False, False],
        "p_value": exact_mcnemar(b, c) if rows else None,
    }


def _costs(outcomes):
    summary = {}
    for key in COSTS:
        values = [outcome[key] for outcome in outcomes if outcome[key] is not None]
        summary[key] = {"mean": mean(values) if values else None, "median": median(values) if values else None,
                        "n_measured": len(values)}
    clingo = fsum(outcome["clingo_verify_s"] for outcome in outcomes)
    wall = fsum(outcome["cegis_wall_clock_s"] for outcome in outcomes)
    return {"n": len(outcomes), **summary, "cumulative_clingo_verify_s": clingo,
            "cumulative_cegis_wall_clock_s": wall, "cumulative_clingo_verify_pct_of_cegis": 100 * clingo / wall if wall else None}


def _funnel(outcomes):
    labels = {1: "T1", 2: "T2", 3: "T3", 4: "T4", 0: "zero_errors"}
    ranks = {tier: rank for rank, tier in enumerate(labels)}
    paths = [outcome["checkpoint_tiers"] for outcome in outcomes if outcome["checkpoint_tiers"]]
    maximums = [max(ranks[tier] for tier in path) for path in paths]
    transitions = Counter(pair for path in paths for pair in zip(path, path[1:]))
    return {
        "starts": len(paths),
        "at_or_beyond": {label: sum(maximum >= ranks[tier] for maximum in maximums) for tier, label in labels.items()},
        "visited": {label: sum(tier in path for path in paths) for tier, label in labels.items()},
        "transitions": {labels[a]: {labels[b]: transitions[a, b] for b in labels} for a in labels},
    }


def _dce(rows):
    full = [row["policies"]["culprit_full"] for row in rows]
    no_dce = [row["policies"]["culprit_no_dce"] for row in rows]
    deltas = [a["repair_calls"] - b["repair_calls"] for a, b in zip(full, no_dce, strict=True)]
    return {
        "n": len(rows),
        "cases_reaching_t4": sum(4 in outcome["checkpoint_tiers"] for outcome in full),
        "cases_dce_triggered": sum(outcome["dce_triggered"] for outcome in full),
        "cases_with_pruning": sum(outcome["dce_items_pruned"] > 0 for outcome in full),
        "immediate_zero_call_conversions": sum(outcome["dce_immediate_pass"] for outcome in full),
        "items_pruned": sum(outcome["dce_items_pruned"] for outcome in full),
        "culprit_full_pass_rate": mean(outcome["passed"] for outcome in full) if full else None,
        "culprit_no_dce_pass_rate": mean(outcome["passed"] for outcome in no_dce) if no_dce else None,
        "pass_rate_delta_full_minus_no_dce": mean(int(a["passed"]) - int(b["passed"])
                                                 for a, b in zip(full, no_dce, strict=True)) if full else None,
        "mean_repair_call_delta_full_minus_no_dce": mean(deltas) if deltas else None,
        "median_repair_call_delta_full_minus_no_dce": median(deltas) if deltas else None,
        "total_repair_call_delta_full_minus_no_dce": sum(deltas),
    }


def _verify_anonymized(value):
    """Keep all free-form content outside the publishable report."""
    if isinstance(value, dict):
        for item in value.values():
            _verify_anonymized(item)
    elif isinstance(value, list):
        for item in value:
            _verify_anonymized(item)
    elif isinstance(value, str):
        if not re.fullmatch(r"T(?:0[1-9]|1[0-9]|2[0-4])", value):
            raise ValueError("unexpected free text in RQ3 results")
    elif value is not None and (type(value) not in (int, float, bool) or not isfinite(value)):
        raise ValueError("unexpected nonnumeric value in RQ3 results")


def aggregate(rows, *, budget, planned, model=MODEL, effort=EFFORT):
    rows = sorted(rows, key=lambda row: row["theme_id"])
    eligible = [row for row in rows if row["stage1a_passed"]]
    initial = [row["initial_1b"]["invariant_histogram"] for row in eligible]
    outcomes = {name: [row["policies"][name] for row in rows] for name in POLICIES}
    report = {
        "planned_themes": planned,
        "completed_themes": len(rows),
        "complete": len(rows) == planned,
        "repair_budget": budget,
        "stage1a_valid_themes": len(eligible),
        "per_theme": rows,
        # Stage 1A failures count as pipeline failures for every method. The conditional view
        # shows repair performance on the frozen pairs that could actually reach Stage 1B.
        "pass_rates": _pass_rates(rows),
        "pass_rates_given_stage1a": _pass_rates(eligible),
        "mcnemar": {f"culprit_full_vs_{name}": _mcnemar(rows, name)
                    for name in ("naive_retry", "full_recompile", "one_shot", "culprit_no_dce")},
        "initial_stage1b_failure_frequency": {key: {"findings": sum(hist[key] for hist in initial),
                                                     "cases": sum(bool(hist[key]) for hist in initial)}
                                             for key in INVARIANTS},
        "tier_progression_funnel": {name: _funnel(values) for name, values in outcomes.items()},
        "costs": {name: {"all_cases": _costs(values), "solved_subset": _costs([v for v in values if v["passed"]])}
                  for name, values in outcomes.items()},
        "dce": _dce(eligible),
    }
    _verify_anonymized(report)
    # Attach operator-supplied protocol metadata after checking the benchmark data for free text.
    return {"model": model, "effort": effort, **report}
