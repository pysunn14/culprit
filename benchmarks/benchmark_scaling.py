"""RQ2 measurements of the static validator and its deduplicated path search."""

from __future__ import annotations

import ast
import inspect
import math
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from statistics import median
from time import perf_counter_ns
from types import FrameType
from typing import Any
from unittest.mock import patch

import clingo

from culprit.story import lint, lint_input, lint_worlds
from culprit.story.case import StoryCase

_PHASES = ("proof_search", "E002", "E003", "E004", "E005", "E006", "E007", "E011", "E012", "other")
_REPETITIONS = 5
Case = StoryCase | Mapping[str, Any]
FactPath = tuple[lint_input._FactSpec, ...]


@dataclass(frozen=True)
class _LintSites:
    phases: dict[int, str]
    round_entry: int
    append_path: int
    terminal_entry: int


def _lint_sites() -> _LintSites:
    """Resolve explicit production call sites without pinning line numbers."""
    source, first = inspect.getsourcelines(lint.lint_story_slo)
    tree = ast.parse("".join(source)).body[0]
    assert isinstance(tree, ast.FunctionDef)
    phase_by_call = {
        "_find_proofs": "proof_search",
        "_single_card_refute_errors": "other",
        "_zero_evidence_visibility_errors": "E003",
        "_visibility_errors": "E003",
        "visible_checkmate": "E003",
        "_action_is_shallow": "E004",
        "_contraction_error": "E005",
        "_perjury_contraction_error": "E005",
        "_checkmate_error": "E006",
        "_surviving_suspects": "E011",
        "_supports_world_elimination": "E002",
        "_supports_visible_checkmate": "E002",
        "proof.holds": "E002",
    }
    publication_contexts = {
        "[*context, *submitted]": "E012",
        "[*visible_context.program, *submitted]": "E003",
        "[*ablated, *submitted]": "E002",
    }
    other_consistency_contexts = {
        "full_case", "[*context, target]", "[*context, *(fact.asp for fact in added)]",
        "[*base_rules, *all_card_asps, *(fact.asp for fact in path)]",
    }
    role_check_contexts = {
        "[*base_rules, *alibi_asps, f':- {guilty_atom}.']",
        "[*base_rules, *non_trick_asps, f':- {guilty_atom}.']",
    }
    phases = {}
    append_sites = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = ast.unparse(node.func)
        line = first + node.lineno - 1
        if name == "next_paths.append":
            if ast.unparse(node.args[0]) != "(*path, *added)":
                raise RuntimeError("The validator changed how it appends successor paths")
            append_sites.append(line)
        phase = phase_by_call.get(name)
        if name == "_publication_errors":
            phase = publication_contexts[ast.unparse(node.args[1])]
        if name == "_satisfiable":
            context = ast.unparse(node.args[0])
            if context in role_check_contexts:
                phase = "E007"
            elif context in other_consistency_contexts:
                phase = "other"
            else:
                raise RuntimeError("The validator added an unclassified consistency call")
        if phase is not None:
            if line in phases:
                raise RuntimeError("Two solver call sites share a line")
            phases[line] = phase

    (index,) = (
        index for index, node in enumerate(tree.body)
        if isinstance(node, ast.For) and ast.unparse(node.target) == "(debate_index, debate)"
    )
    round_loop = tree.body[index]
    assert isinstance(round_loop, ast.For)
    if ast.unparse(round_loop.body[-1]) != "paths = list(dict.fromkeys(next_paths))":
        raise RuntimeError("The validator changed how it deduplicates paths")
    (append_path,) = append_sites
    return _LintSites(
        phases, first + round_loop.body[0].lineno - 1, append_path,
        first + tree.body[index + 1].lineno - 1,
    )


@dataclass
class _Observation:
    calls: Counter[str] = field(default_factory=Counter)
    prefixes: dict[int, tuple[FactPath, ...]] = field(default_factory=dict)
    successors: dict[int, dict[FactPath, set[FactPath]]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(set)),
    )
    total: int = 0

    def prefix_summary(self, rounds: int) -> dict[str, Any]:
        if self.prefixes.keys() != set(range(rounds + 1)) or self.prefixes[0] != ((),):
            raise RuntimeError("The validator did not expose every path depth")
        observed = []
        global_widths = []
        max_successors = []
        for depth, paths in self.prefixes.items():
            if len(paths) != len(set(paths)):
                raise RuntimeError("A queued path layer was not deduplicated")
            observed.append(len(paths))
            if depth == rounds:
                break
            children = self.successors[depth]
            if children.keys() != set(paths) or set().union(*children.values()) != set(self.prefixes[depth + 1]):
                raise RuntimeError("Generated successors differ from the next deduplicated layer")
            suffixes = {child[len(parent):] for parent, group in children.items() for child in group}
            global_widths.append(len(suffixes))
            max_successors.append(max(map(len, children.values())))
        bounds = [1]
        for width in global_widths:
            bounds.append(bounds[-1] * width)
        if any(seen > bound for seen, bound in zip(observed, bounds, strict=True)):
            raise RuntimeError("Observed path search exceeded the published-tuple bound")
        return {
            "prefixes_by_depth": observed,
            "prefixes_visited": sum(observed),
            "winning_widths": global_widths,
            "max_successors_by_depth": max_successors,
            "prefix_bound_by_depth": bounds,
            "prefix_bound": sum(bounds),
        }


def _observe(case: Case, kwargs: dict[str, Any], sites: _LintSites, rounds: int) -> tuple[list, _Observation]:
    observation = _Observation()
    validator_code = lint.lint_story_slo.__code__
    original_solve = clingo.Control.solve

    def solve(control: clingo.Control, *args: Any, **solve_kwargs: Any) -> Any:
        observation.total += 1
        frame = sys._getframe(1)
        site = None
        while frame is not None:
            code = frame.f_code
            if code.co_filename == validator_code.co_filename and frame.f_lineno in sites.phases:
                site = frame.f_lineno
                break
            frame = frame.f_back
        if site is None:
            raise RuntimeError("A validator solver invocation has no classified call site")
        observation.calls[sites.phases[site]] += 1
        return original_solve(control, *args, **solve_kwargs)

    def trace_lint(frame: FrameType, event: str, _arg: Any) -> Callable:
        if event == "line":
            if frame.f_lineno == sites.round_entry:
                observation.prefixes[frame.f_locals["debate_index"]] = tuple(frame.f_locals["paths"])
            elif frame.f_lineno == sites.append_path:
                local = frame.f_locals
                parent = local["path"]
                observation.successors[local["debate_index"]][parent].add((*parent, *local["added"]))
            elif frame.f_lineno == sites.terminal_entry:
                observation.prefixes[rounds] = tuple(frame.f_locals["paths"])
        return trace_lint

    def trace_calls(frame: FrameType, event: str, _arg: Any) -> Callable | None:
        return trace_lint if event == "call" and frame.f_code == validator_code else None

    previous_trace = sys.gettrace()
    with patch.object(clingo.Control, "solve", solve):
        sys.settrace(trace_calls)
        try:
            diagnostics = lint.lint_story_slo(case, **kwargs)
        finally:
            sys.settrace(previous_trace)
    if observation.total != sum(observation.calls.values()):
        raise RuntimeError("Solver phase counts do not reconcile with the raw solve count")
    return diagnostics, observation


def _timings(case: Case, kwargs: dict[str, Any]) -> tuple[list, int, list[float]]:
    original_solve = clingo.Control.solve
    total = 0

    def solve(control: clingo.Control, *args: Any, **solve_kwargs: Any) -> Any:
        nonlocal total
        total += 1
        return original_solve(control, *args, **solve_kwargs)

    elapsed = []
    with patch.object(clingo.Control, "solve", solve):
        baseline = lint.lint_story_slo(case, **kwargs)
        expected_calls = total
        for _ in range(_REPETITIONS):
            total = 0
            start = perf_counter_ns()
            diagnostics = lint.lint_story_slo(case, **kwargs)
            elapsed.append((perf_counter_ns() - start) / 1_000_000)
            if diagnostics != baseline or total != expected_calls:
                raise RuntimeError("Timing repetitions disagreed on diagnostics or total solver calls")
    return baseline, expected_calls, elapsed


@dataclass(frozen=True)
class _Synthetic:
    group: str
    rounds: int
    hand: int
    width: int = 1

    @property
    def label(self) -> str:
        return f"{self.group}_T{self.rounds}_H{self.hand}_W{self.width}"

    def escape_counts(self) -> list[int]:
        if self.group == "C":
            return [self.width * (self.rounds - depth) + 1 for depth in range(self.rounds)] + [0]
        return list(range(self.rounds, -1, -1))


def _synthetic_case(spec: _Synthetic) -> dict[str, Any]:
    """Each round's distinct publications exclude its complete innocent cohort."""
    multi_projection = spec.group == "C"
    shift_round = 1 if spec.group == "B" else None
    participants = {"guilty": "culprit"}
    if multi_projection:
        participants["innocent"] = "citizen"
        core = (
            "1 { culprit(guilty); culprit(innocent) } 1."
            f" 1 {{ escape_slot(1..{spec.escape_counts()[0]}) }} 1 :- culprit(innocent)."
        )
    else:
        innocents = [f"innocent_{index}" for index in range(spec.rounds)]
        participants.update(dict.fromkeys(innocents, "citizen"))
        atoms = "; ".join(f"culprit({person})" for person in participants)
        core = f"1 {{ {atoms} }} 1."

    cards = {
        "c1": {"asp": "first_evidence.", "role": "trick"},
        "c2": {"asp": "second_evidence.", "role": "meta"},
    }
    cards.update({f"c{i}": {"asp": f"filler({i})."} for i in range(3, spec.hand + 1)})
    rules = {}
    debates = []
    for depth in range(spec.rounds):
        links = []
        for branch in range(spec.width):
            finding = f"confirmed({depth},{branch})"
            if multi_projection:
                lo = depth * spec.width + 1
                hi = lo + spec.width - 1 + (depth == spec.rounds - 1)
                exclude = f":- {finding}, escape_slot({lo}..{hi})."
            else:
                exclude = f":- {finding}, culprit(innocent_{depth})."
            derive = f"{finding} :- first_evidence, second_evidence."
            link = {
                "word": f"branch_{branch}", "expect": "break",
                "claim": f":- {finding}.", "combo": {"mode": "joint"},
                "establishes": [f"{finding}."],
            }
            if depth == shift_round:
                first_claim = f"lead({depth},{branch})"
                derive += f" {first_claim} :- anchor, first_evidence."
                link["claim"] = f":- {first_claim}."
                link["combo"] = {"mode": "shift", "claim": f":- {finding}."}
            rules[f"check_{depth}_{branch}"] = {"asp": f"{derive} {exclude}", "common": True}
            links.append(link)
        debates.append({"links": links})
    return {
        "core": core,
        "open": "anchor." if shift_round is not None else "",
        "table": {"participants": participants},
        "rules": rules,
        "cards": cards,
        "scenes": [{"reveals": list(cards), "exposes": ["anchor"] if shift_round is not None else []}],
        "debates": debates,
    }


def _case_structure(
    case: Case, observation: _Observation, speaker_ids: Mapping[str, str] | None,
) -> dict[str, Any]:
    core, opened, rules, cards, debates, scenes, guilty, _, _ = lint_input._normalize(case, speaker_ids=speaker_ids)
    rounds = len(debates)
    availability = lint_input._card_availability(
        cards, scenes if lint_input._uses_rfc002(debates) else None, debate_count=rounds,
    )
    hands = [sum(earliest <= depth for earliest in availability.values()) for depth in range(rounds)]
    projection_counts = None
    if guilty is not None:
        signatures = lint_worlds._core_signatures(core, guilty)
        background = [core, opened, *(rule.asp for rule in rules)]
        projection_counts = [
            sorted({
                len(lint_worlds._escape_worlds([*background, *(fact.asp for fact in path)], guilty, signatures))
                for path in paths
            })
            for paths in observation.prefixes.values()
        ]
    action_modes = {
        action.combo.mode if action.combo is not None else "perjury" if action.zero_evidence else "single"
        for debate in debates for link in debate.links for action in (link.refute, link.agree)
        if action is not None and action.wins
    }
    return {
        "rounds": rounds,
        "cards": len(cards),
        "rules": len(rules),
        "held_cards_by_round": hands,
        "winning_proof_modes": sorted(action_modes),
        "initial_innocent_projections": projection_counts[0][0] if projection_counts is not None else None,
        "escape_projection_counts_by_depth": projection_counts,
    }


def _measure(
    label: str, case: Case, kwargs: dict[str, Any], sites: _LintSites,
    *, spec: _Synthetic | None = None, progress: Callable[[str], None],
) -> dict[str, Any]:
    progress(f"RQ2 {label}")
    rounds = len(case.debates if isinstance(case, StoryCase) else case["debates"])
    diagnostics, total, elapsed = _timings(case, kwargs)
    error_codes = sorted({item.code for item in diagnostics if item.severity == "ERROR"})
    warning_codes = sorted({item.code for item in diagnostics if item.severity == "WARN"})
    if error_codes:
        raise RuntimeError(f"RQ2 {label} did not pass the validator: {', '.join(error_codes)}")
    observed_diagnostics, observation = _observe(case, kwargs, sites, rounds)
    if observed_diagnostics != diagnostics or observation.total != total:
        raise RuntimeError(f"RQ2 {label} measurement disagreed with the timing runs")
    for _ in range(_REPETITIONS - 1):
        repeated_diagnostics, repeated = _observe(case, kwargs, sites, rounds)
        if repeated_diagnostics != diagnostics or repeated != observation:
            raise RuntimeError(f"RQ2 {label} produced a non-reproducible instrumented result")

    prefix_summary = observation.prefix_summary(rounds)
    structure = _case_structure(case, observation, kwargs.get("speaker_ids"))
    if spec is not None:
        if diagnostics:
            raise RuntimeError(f"RQ2 {label} emitted synthetic fixture warnings: {', '.join(warning_codes)}")
        if prefix_summary["prefixes_by_depth"] != [spec.width**depth for depth in range(rounds + 1)]:
            raise RuntimeError(f"RQ2 {label} did not attain the branching bound")
        if prefix_summary["winning_widths"] != [spec.width] * rounds:
            raise RuntimeError(f"RQ2 {label} did not attain the planned winning width")
        if structure["held_cards_by_round"] != [spec.hand] * rounds:
            raise RuntimeError(f"RQ2 {label} did not attain the planned hand size")
        if structure["escape_projection_counts_by_depth"] != [[count] for count in spec.escape_counts()]:
            raise RuntimeError(f"RQ2 {label} did not attain the planned escape projection counts")
        if spec.group == "B" and structure["winning_proof_modes"] != ["joint", "shift"]:
            raise RuntimeError(f"RQ2 {label} did not exercise both combo modes")
    ordered = sorted(elapsed)
    return {
        "case": label,
        "sweep": spec.group if spec is not None else None,
        "planned_width": spec.width if spec is not None else None,
        "planned_hand_size": spec.hand if spec is not None else None,
        **structure,
        **prefix_summary,
        "solve_calls": total,
        "solve_calls_by_phase": {phase: observation.calls[phase] for phase in _PHASES},
        "times_ms": elapsed,
        "median_ms": median(elapsed),
        "p95_ms": ordered[math.ceil(0.95 * len(ordered)) - 1],
        "max_ms": ordered[-1],
        "warning_codes": warning_codes,
    }


def run_rq2(
    locked_study: Case,
    chapters: Mapping[str, tuple[StoryCase, str, Mapping[str, str]]],
    *, progress: Callable[[str], None],
) -> dict[str, Any]:
    """Measure the running example, optional authored cases, and fixed A/B/C scaling grid."""
    sites = _lint_sites()
    rows = [_measure("Running Example", locked_study, {}, sites, progress=progress)]
    for label in ("Case_B", "Case_D"):
        if label not in chapters:
            continue
        case, player_id, speaker_ids = chapters[label]
        rows.append(_measure(label, case, {"player_id": player_id, "speaker_ids": speaker_ids}, sites, progress=progress))
    specs = [
        *(_Synthetic("A", rounds, 8) for rounds in range(1, 6)),
        *(_Synthetic("B", 3, hand) for hand in (4, 6, 8, 10, 12)),
        *(_Synthetic("C", rounds, 8, width) for width in (1, 2, 3) for rounds in (2, 3, 4)),
        _Synthetic("C", 3, 10, 2),
    ]
    for spec in specs:
        rows.append(_measure(spec.label, _synthetic_case(spec), {}, sites, spec=spec, progress=progress))
    return {
        "method": {
            "timer": "perf_counter_ns around lint_story_slo; lightweight Control.solve total counter only",
            "warm_up_runs": 1,
            "timed_runs": _REPETITIONS,
            "instrumented_runs": _REPETITIONS,
            "p95": "nearest rank",
            "phases": list(_PHASES),
            "phase_accounting": "outer validator call site; E003 includes visible publication and final checkmate replay; E005 includes the link-only consistency guard; E002 includes all liveness ablations; other includes E000/E001 consistency checks",
            "path_identity": "exact per-depth validator tuples of source-located published statements",
            "winning_width": "distinct source-located successor suffixes across all parents at each depth",
            "bound": "sum of cumulative products of winning widths, including the empty root and terminal layer",
        },
        "rows": rows,
    }
