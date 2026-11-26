"""Durable per-theme execution of the RQ3 policy trajectories."""

from __future__ import annotations

import json
import os
import re
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter

from rq3_casegen import (
    MAX_PATCH_FAILURES, Candidate, Kind, RequestRejected, SolverTime, decode_response, phase4,
)
from rq3_metrics import POLICY_FILES, failure_histogram, usage_totals

# One initial blueprint draw followed by at most three repair calls.
BLUEPRINT_ATTEMPTS = 4
CULPRIT = "culprit_full"
NO_DCE = "culprit_no_dce"


class UncertainCall(RuntimeError):
    """Dispatch was recorded, but the provider result was never durably received."""


def atomic_json(path, value):
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.",
                                delete=False) as file:
            temp = Path(file.name)
            json.dump(value, file, ensure_ascii=False, allow_nan=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def read_json(path):
    try:
        with path.open(encoding="utf-8") as file:
            return json.load(file)
    except FileNotFoundError:
        return None


class Checkpoint:
    def __init__(self, path, initial):
        self.path = path
        self.data = read_json(path)
        if self.data is None:
            self.data = initial

    def save(self):
        atomic_json(self.path, self.data)

    def accept_response(self, event):
        self.data["events"].append(event)
        self.data["pending"] = None
        self.save()


def _token(usage, name):
    value = usage.get(name)
    return value if type(value) is int and value >= 0 else None


def request(checkpoint, adapter, model, kind, *, blueprint=None, best=None, feedback=None):
    pending = checkpoint.data.get("pending")
    tier_before = best.tier if best is not None else None
    if pending is not None and (pending["kind"] != kind or "text" not in pending):
        # SIWC stream_response cannot retrieve an interrupted response or deduplicate a resend.
        raise UncertainCall(f"{checkpoint.path.name} has a call with unconfirmed dispatch outcome")

    if pending is None:
        timer = SolverTime()
        started = perf_counter()
        plan = adapter.plan(kind, blueprint, best, feedback, timer)
        prepared = model.prepare(plan)
        pending = {"kind": kind, "clingo_elapsed_s": timer.seconds}
        checkpoint.data["pending"] = pending
        checkpoint.save()
        llm_started = perf_counter()
        try:
            response, usage = model.send(prepared)
        except RequestRejected:
            checkpoint.data["pending"] = None
            checkpoint.save()
            raise
        pending.update(text=response, usage=usage, llm_elapsed_s=perf_counter() - llm_started,
                       wall_elapsed_s=perf_counter() - started)
        checkpoint.save()

    timer = SolverTime()
    verify_started = perf_counter()
    output = decode_response(pending["text"])
    if kind == Kind.BLUEPRINT:
        result = adapter.check_blueprint(output)
        tier_after = None
    else:
        result = adapter.evaluate(kind, output, blueprint, best, timer)
        tier_after = result.tier
    verify_elapsed = perf_counter() - verify_started
    usage = pending["usage"]
    event = {
        "kind": int(kind),
        "tier_before": tier_before,
        "tier_after": tier_after,
        "llm_elapsed_s": pending["llm_elapsed_s"],
        "verify_elapsed_s": verify_elapsed,
        "clingo_elapsed_s": pending["clingo_elapsed_s"] + timer.seconds,
        "wall_elapsed_s": pending["wall_elapsed_s"] + verify_elapsed,
        "input_tokens": _token(usage, "input_tokens"),
        "output_tokens": _token(usage, "output_tokens"),
        "reasoning_tokens": _token(usage, "reasoning_output_tokens"),
    }
    return output, result, event


def _blueprint(directory, adapter, model):
    checkpoint = Checkpoint(directory / "blueprint.json", {"events": [], "complete": False})
    state = checkpoint.data
    while not state["complete"]:
        output, failures, event = request(checkpoint, adapter, model, Kind.BLUEPRINT, feedback=state.get("last"))
        state.update(last={"output": output, "failures": failures}, complete=not failures
                     or len(state["events"]) + 1 >= BLUEPRINT_ATTEMPTS)
        checkpoint.accept_response(event)
    return state


def _initial(directory, blueprint, adapter, model):
    checkpoint = Checkpoint(directory / "initial_1b.json", {"events": [], "complete": False})
    state = checkpoint.data
    if not state["complete"]:
        _, candidate, event = request(checkpoint, adapter, model, Kind.COMPILE, blueprint=blueprint)
        state.update(candidate=asdict(candidate), complete=True)
        checkpoint.accept_response(event)
    return state


def _policy_start(initial):
    return {"complete": False, "events": [], "best": asdict(initial), "checkpoint_tiers": [initial.tier],
            "patch_failures": 0, "dce_checked": False, "feedback": []}


def _no_dce_prefix(state):
    result = deepcopy({key: value for key, value in state.items() if key != "fork"})
    result["events"] = [event for event in result["events"] if event["kind"]]
    return result


def _adopt(state, candidate):
    state["best"] = asdict(candidate)
    state["checkpoint_tiers"].append(candidate.tier)
    state.update(patch_failures=0, dce_checked=False, feedback=[])


def _dce(checkpoint, adapter, best, blueprint):
    state = checkpoint.data
    timer = SolverTime()
    start = perf_counter()
    after, count = adapter.prune(best, blueprint, timer)
    elapsed = perf_counter() - start
    if count and "fork" not in state:
        # Persist the fork and the DCE result in the same write, including when the remaining budget is zero.
        state["fork"] = _no_dce_prefix(state)
    if count and (after.passed or after.diagnostics.repair_score < best.diagnostics.repair_score):
        _adopt(state, after)
    state["dce_checked"] = True
    state["events"].append({
        "kind": 0,
        "tier_before": best.tier,
        "tier_after": after.tier,
        "items_pruned": count,
        "immediate_pass": bool(count and after.passed),
        "verify_elapsed_s": elapsed,
        "clingo_elapsed_s": timer.seconds,
        "wall_elapsed_s": elapsed,
    })
    checkpoint.save()


def _culprit_kind(state, best):
    if best.tier == 4 and not any(map(phase4.debate_dead_fact, best.diagnostics.active)):
        return Kind.T4_PATCH
    # A missing decoded checkpoint or an out-of-scope T1 field cannot be repaired by the local patch schema.
    unpatchable = best.tier == 1 and any(
        re.search(r"\b(?:chronicle|roles|briefing)\b", failure.partition(": ")[0])
        for failure in best.diagnostics.active
    )
    if best.case is not None and not unpatchable and state["patch_failures"] < MAX_PATCH_FAILURES:
        return Kind.COMPILE_PATCH
    return Kind.COMPILE


def _run_policy(directory, name, initial, blueprint, budget, adapter, model, *, start=None):
    checkpoint = Checkpoint(directory / POLICY_FILES[name], start if start is not None else _policy_start(initial))
    state = checkpoint.data
    while not state["complete"]:
        best = Candidate.from_json(state["best"])
        if name == CULPRIT and best.tier == 4 and not best.passed and not state["dce_checked"]:
            _dce(checkpoint, adapter, best, blueprint)
            continue
        if best.passed or sum(bool(event["kind"]) for event in state["events"]) >= budget:
            state["complete"] = True
            checkpoint.save()
            break

        kind = _culprit_kind(state, best) if name in (CULPRIT, NO_DCE) else Kind.COMPILE
        prompt_best = None if name == "naive_retry" else best
        _, candidate, event = request(checkpoint, adapter, model, kind, blueprint=blueprint,
                                      best=prompt_best, feedback=state["feedback"] if kind == Kind.T4_PATCH else None)
        if name == "naive_retry":
            event["tier_before"] = initial.tier
        if kind == Kind.COMPILE:
            state["patch_failures"] = 0
        if candidate.passed or (
            (kind != Kind.T4_PATCH or candidate.tier == 4)
            and candidate.diagnostics.repair_score < best.diagnostics.repair_score
        ):
            _adopt(state, candidate)
        elif kind == Kind.COMPILE_PATCH:
            state["patch_failures"] += 1
        elif kind == Kind.T4_PATCH:
            state["feedback"] = candidate.diagnostics.active
        checkpoint.accept_response(event)
    return state


def run_theme(root, index, budget, adapter, model):
    directory = root / f"theme_{index:02d}"
    directory.mkdir(mode=0o700, exist_ok=True)
    stage1a = _blueprint(directory, adapter, model)
    blueprint = stage1a["last"]["output"]
    if not stage1a["last"]["failures"]:
        shared = _initial(directory, blueprint, adapter, model)
        initial = Candidate.from_json(shared["candidate"])
        for name in ("naive_retry", "full_recompile", CULPRIT):
            final = _run_policy(directory, name, initial, blueprint, budget, adapter, model)
        if "fork" in final:
            _run_policy(directory, NO_DCE, initial, blueprint, budget, adapter, model, start=final["fork"])
        elif not (directory / POLICY_FILES[NO_DCE]).exists():
            alias = _no_dce_prefix(final)
            alias["shared_trajectory"] = True
            atomic_json(directory / POLICY_FILES[NO_DCE], alias)
    return completed_row(root, index)


def _sum_time(events, key):
    return sum(event[key] for event in events)


def _policy_metrics(state, shared_events, blueprint_events):
    repair_events = state["events"] if state is not None else []
    calls = [event for event in repair_events if event["kind"]]
    all_events = [*blueprint_events, *shared_events, *repair_events]
    all_calls = [*blueprint_events, *shared_events, *calls]
    cegis_events = [*shared_events, *repair_events]
    dce = [event for event in repair_events if not event["kind"]]
    best = Candidate.from_json(state["best"]) if state is not None else None
    wall = _sum_time(cegis_events, "wall_elapsed_s")
    clingo = _sum_time(cegis_events, "clingo_elapsed_s")
    return {
        "passed": best is not None and best.passed,
        "tier": best.tier if best is not None else None,
        "repair_calls": len(calls),
        "llm_calls": len(all_calls),
        **usage_totals(all_calls),
        "e2e_wall_clock_s": _sum_time(all_events, "wall_elapsed_s"),
        "cegis_wall_clock_s": wall,
        "clingo_verify_s": clingo,
        "clingo_verify_pct_of_cegis": 100 * clingo / wall if wall else None,
        "checkpoint_tiers": state["checkpoint_tiers"] if state is not None else [],
        "calls": calls,
        "dce_triggered": bool(dce),
        "dce_items_pruned": sum(event["items_pruned"] for event in dce),
        "dce_immediate_pass": any(event["immediate_pass"] for event in dce),
        "shared_trajectory": state is not None and state.get("shared_trajectory", False),
    }


def completed_row(root, index):
    directory = root / f"theme_{index:02d}"
    stage1a = read_json(directory / "blueprint.json")
    if stage1a is None or not stage1a["complete"]:
        return None
    stage1a_passed = not stage1a["last"]["failures"]
    policies, shared, common = {}, None, []
    if stage1a_passed:
        shared = read_json(directory / "initial_1b.json")
        if shared is None or not shared["complete"]:
            return None
        common = shared["events"]
        policies = {name: read_json(directory / path) for name, path in POLICY_FILES.items()}
        if any(state is None or not state["complete"] for state in policies.values()):
            return None

    initial_1b = None
    baseline = None
    if shared is not None:
        candidate = Candidate.from_json(shared["candidate"])
        initial_1b = {
            "passed": candidate.passed,
            "blueprint_preserved": candidate.blueprint_preserved,
            "tier": candidate.tier,
            "failures": len(candidate.diagnostics.failures),
            "invariant_histogram": failure_histogram(candidate.diagnostics.failures, candidate.blueprint_failures),
            "verify_time_s": common[0]["verify_elapsed_s"],
            "llm_elapsed_s": common[0]["llm_elapsed_s"],
            "usage": usage_totals(common),
            "call": common[0],
        }
        baseline = _policy_start(candidate)

    return {
        "theme_id": f"T{index:02d}",
        "stage1a_passed": stage1a_passed,
        "stage1a_calls": len(stage1a["events"]),
        "stage1a_elapsed_s": _sum_time(stage1a["events"], "wall_elapsed_s"),
        "stage1a_usage": usage_totals(stage1a["events"]),
        "stage1a_call_metrics": stage1a["events"],
        "initial_1b": initial_1b,
        "policies": {name: _policy_metrics(state, common, stage1a["events"])
                     for name, state in {"one_shot": baseline, **{key: policies.get(key) for key in POLICY_FILES}}.items()},
    }
