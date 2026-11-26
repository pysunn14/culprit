#!/usr/bin/env python3
"""Run the local verification and solver-fidelity benchmarks for the paper."""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import os
import platform
import subprocess
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from importlib import import_module
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import FunctionType
from typing import Any

import clingo
import pydantic

from culprit.pack import LoadedPack, load_pack
from culprit.story import lint, lint_input, lint_worlds
from culprit.story.case import StoryCase, load_story
from culprit.story.judge import is_consistent
from culprit.story.library import ChapterCatalog
from culprit.story.lint_input import LintError
from culprit.story.lint_proofs import _action_targets, _find_proofs
from culprit.story.lint_publications import _parse_publication

Case = StoryCase | Mapping[str, Any]
Chapter = tuple[StoryCase, str, Mapping[str, str]]
Validator = Callable[..., list[LintError]]
_VERSIONS = ("V0", "V1", "V1+E012", "V1+E012+vis", "V2")
_VERSION_SCOPES = {
    "V0": "Only basic consistency and proof existence for declared winners.",
    "V1": "Pre-publication-justification linter retaining V0 plus zero-mode and NAF-head constraints, E001–E005, board-only E006, E007–E011, and W001. E002 omits publication and collected-hand liveness; E003 retains proof replay and zero-evidence fallback visibility.",
    "V1+E012": "V1 plus authoritative publication justification and publication-justification liveness, with unbound perjury markers.",
    "V1+E012+vis": "V1+E012 plus publication replay under the visible theory.",
    "V2": "The full current lint_story_slo with supplied chapter cast bindings.",
}
_BENCH = Path(__file__).resolve().parent
REPO_ROOT = _BENCH.parent
DEFAULT_PACK = REPO_ROOT / "content/manor"


def _clone(function: Callable, **overrides: Any) -> Callable:
    """Give a production function isolated bindings for an ablation."""
    cloned = FunctionType(
        function.__code__, {**function.__globals__, **overrides}, function.__name__,
        function.__defaults__, function.__closure__,
    )
    cloned.__kwdefaults__ = function.__kwdefaults__
    return cloned


def _bare_action(raw: Mapping[str, Any], expected: str, *_: Any) -> lint_input._ActionSpec:
    combo = raw.get("combo")
    return lint_input._ActionSpec(
        wins=raw.get("expect") == expected,
        combo=lint_input._ComboSpec(combo["mode"], combo.get("claim")) if combo else None,
        zero_evidence=raw.get("zero_evidence", False) is True,
        holds=tuple(raw.get("holds", ())),
    )


def _v0(case: Case, *, speaker_ids: Mapping[str, str] | None = None, **_: Any) -> list[LintError]:
    normalize = _clone(lint_input._normalize, _normalize_action=_bare_action)
    core, opened, rules, cards, debates, scenes, _, _, _ = normalize(case, speaker_ids=speaker_ids)
    base = [core, opened, *(rule.asp for rule in rules)]
    all_cards = [card.asp for card in cards.values()]
    rfc002 = lint_input._uses_rfc002(debates)
    availability = lint_input._card_availability(
        cards, scenes if rfc002 else None, debate_count=len(debates),
    )

    def asp_for(facts: Iterable[lint_input._FactSpec]) -> tuple[str, ...]:
        # Retain the engine's solver-input guard for unsupported publication syntax.
        return tuple(fact.asp for fact in facts if not _parse_publication(fact).invalid)

    errors = []
    paths: list[tuple[str, ...]] = [()]
    all_publications = []
    publications_by_round = []
    for debate in debates:
        shared = asp_for(debate.establishes)
        by_link = {
            link.word: asp_for(lint_input._FactSpec("", statement, False) for statement in link.establishes)
            for link in debate.links
        }
        all_publications.extend((*shared, *(fact for facts in by_link.values() for fact in facts)))
        publications_by_round.append((shared, by_link))
    full_case = [*base, *all_cards, *all_publications]
    for index, (debate, (shared, by_link)) in enumerate(zip(debates, publications_by_round, strict=True)):
        location = f"debates[{index}]"
        held = {name: card.asp for name, card in cards.items() if availability[name] <= index}
        next_paths = []
        for path in paths:
            context = [*base, *path]
            proven_winners = []
            for link in debate.links:
                for action in (link.refute, link.agree):
                    if action is None or not action.wins:
                        continue
                    try:
                        target, shift = _action_targets(
                            link, action, full_case, agree=action is link.agree,
                        )
                    except ValueError:
                        proofs = []
                    else:
                        proofs, _ = _find_proofs(context, held, action, target, shift)
                    if proofs:
                        proven_winners.append(by_link[link.word])
                    else:
                        errors.append(LintError("E000", f"{location}.{link.word}", "Declared winner has no proof"))
            for publication in dict.fromkeys(proven_winners or [()]):
                next_path = (*path, *publication, *shared)
                next_paths.append(next_path)
                if not is_consistent([*base, *next_path]):
                    errors.append(LintError("E000", location, "Cumulative board is inconsistent"))
        paths = list(dict.fromkeys(next_paths))
    terminal_theories = ([*base, *all_cards, *path] for path in paths) if rfc002 else [full_case]
    if any(not is_consistent(program) for program in terminal_theories):
        errors.append(LintError("E000", "case", "Case with all cards is inconsistent"))
    return list(dict.fromkeys(errors))


def _v1_validator(*, authority: bool, visible_publications: bool) -> Validator:
    def unbound_marker(publications: tuple, _speaker_id: str | None, *, perjury: bool) -> Any:
        return lint._perjury_marker(publications, None, perjury=perjury)

    def board_checkmate(program: list[str], guilty_atom: str, *, with_cards: bool = False) -> LintError | None:
        return None if with_cards else lint._checkmate_error(program, guilty_atom)

    def old_contraction_breaks(*args: Any, **kwargs: Any) -> bool:
        return lint_worlds._contraction_error(*args, **kwargs) is not None

    world_liveness = _clone(
        lint_worlds._supports_world_elimination, _ablation_breaks_contraction=old_contraction_breaks,
    )

    def board_liveness(
        fact: Any, base_rules: list[str], _collected_cards: list[str], *rest: Any,
    ) -> bool:
        return world_liveness(fact, base_rules, [], *rest)

    def publication_errors(*args: Any) -> list[LintError]:
        return lint._publication_errors(*args) if authority else []

    implementation = _clone(
        lint.lint_story_slo,
        _perjury_marker=unbound_marker,
        _perjury_contraction_error=lint_worlds._contraction_error,
        _checkmate_error=board_checkmate,
        _visible_checkmate_errors=lambda *args, **kwargs: None,
        _supports_world_elimination=board_liveness,
        _publication_errors=publication_errors,
    )

    def verify(case: Case, **kwargs: Any) -> list[LintError]:
        errors = []
        for item in implementation(case, **kwargs):
            if item.code == "E000" and item.message.startswith((
                "대사 판정과 증명이 일치하지 않습니다. 오답으로 설정됐지만",
                "토론 라운드에 선언된 정답 행동이 최소 하나 필요합니다.",
            )):
                continue
            if not visible_publications and item.code == "E003" and item.message.startswith(
                "미선언 전제(UNDEFINED_PREMISE): 공개 전제와 제출 카드만으로 공개 내용을 정당화할 수 없습니다.",
            ):
                continue
            errors.append(item)
        return errors

    return verify


def _validators() -> dict[str, Validator]:
    return {
        "V0": _v0,
        "V1": _v1_validator(authority=False, visible_publications=False),
        "V1+E012": _v1_validator(authority=True, visible_publications=False),
        "V1+E012+vis": _v1_validator(authority=True, visible_publications=True),
        "V2": lint.lint_story_slo,
    }


def _diagnostic_summary(diagnostics: list[LintError]) -> dict[str, Any]:
    errors = Counter(item.code for item in diagnostics if item.severity == "ERROR")
    warnings = Counter(item.code for item in diagnostics if item.severity == "WARN")
    return {
        "pass": not errors,
        "error_codes": sorted(errors),
        "warning_codes": sorted(warnings),
        "error_counts": dict(sorted(errors.items())),
        "warning_counts": dict(sorted(warnings.items())),
    }


def _rate(numerator: int, denominator: int) -> dict[str, Any]:
    return {
        "numerator": numerator,
        "denominator": denominator,
        "rate": numerator / denominator if denominator else None,
    }


def _accuracy(rows: list[dict[str, Any]], version: str) -> dict[str, Any]:
    pairs = [(row, row["versions"][version]) for row in rows]
    positive = [(row, outcome) for row, outcome in pairs if row["expected_pass"]]
    negative = [(row, outcome) for row, outcome in pairs if not row["expected_pass"]]
    warning_positive = [(row, outcome) for row, outcome in pairs if "W001" in row["expected_warning_codes"]]
    warning_negative = [(row, outcome) for row, outcome in pairs if "W001" not in row["expected_warning_codes"]]
    tp = sum("W001" in outcome["warning_codes"] for _, outcome in warning_positive)
    fp = sum("W001" in outcome["warning_codes"] for _, outcome in warning_negative)
    fn = len(warning_positive) - tp
    tn = len(warning_negative) - fp
    return {
        "cases": len(rows),
        "true_positive": sum(not outcome["pass"] for _, outcome in negative),
        "true_negative": sum(outcome["pass"] for _, outcome in positive),
        "false_negative": _rate(sum(outcome["pass"] for _, outcome in negative), len(negative)),
        "false_positive": _rate(sum(not outcome["pass"] for _, outcome in positive), len(positive)),
        "pass_fail_accuracy": _rate(sum(row["expected_pass"] == out["pass"] for row, out in pairs), len(pairs)),
        "primary_error_codes_present": _rate(sum(out["primary_error_codes_present"] for _, out in negative), len(negative)),
        "exact_error_code_sets": _rate(sum(out["exact_error_code_set"] for _, out in pairs), len(pairs)),
        "exact_negative_error_code_sets": _rate(sum(out["exact_error_code_set"] for _, out in negative), len(negative)),
        "W001": {"true_positive": tp, "false_positive": fp, "false_negative": fn, "true_negative": tn},
    }


def run_rq1(
    fixtures: Iterable[Any], chapters: Mapping[str, Chapter], *, progress: Callable[[str], None],
) -> dict[str, Any]:
    validators = _validators()
    rows = []
    for fixture in fixtures:
        progress(f"RQ1 {fixture.category} {fixture.name}")
        row = {
            "case": fixture.name,
            "family": fixture.family,
            "category": fixture.category,
            "expected_pass": fixture.expected_pass,
            "expected_primary_codes": sorted(fixture.expected_primary_codes),
            "expected_warning_codes": sorted(fixture.expected_warnings),
            "paired_with": fixture.paired_with,
            "versions": {},
        }
        for version, verify in validators.items():
            outcome = _diagnostic_summary(verify(fixture.data))
            expected = set(fixture.expected_primary_codes)
            actual = set(outcome["error_codes"])
            outcome.update({
                "primary_error_codes_present": expected <= actual,
                "exact_error_code_set": expected == actual,
                "exact_warning_code_set": set(fixture.expected_warnings) == set(outcome["warning_codes"]),
            })
            row["versions"][version] = outcome
        rows.append(row)

    retrospective = []
    for label, (case, player_id, speaker_ids) in chapters.items():
        progress(f"RQ1 retrospective {label}")
        retrospective.append({
            "case": label,
            "versions": {
                version: _diagnostic_summary(verify(case, player_id=player_id, speaker_ids=speaker_ids))
                for version, verify in validators.items()
            },
        })
    groups = {
        "all_labeled": rows,
        "regression": [row for row in rows if row["category"] == "regression"],
        "evaluation": [row for row in rows if row["category"] in {"eval_positive", "eval_negative"}],
        "eval_positive": [row for row in rows if row["category"] == "eval_positive"],
        "eval_negative": [row for row in rows if row["category"] == "eval_negative"],
    }
    regression_families: dict[str, list[str]] = {}
    for row in groups["regression"]:
        regression_families.setdefault(row["family"], []).append(row["case"])
    return {
        "method": {
            "versions": _VERSION_SCOPES,
            "v1_family_disabled": [
                "Collected-hand E006 checkmate and collected-hand checkmate liveness",
                "E000 proofs of declared block actions and missing declared winners",
                "Binding the perjury marker to the resolved speaker ID",
                "C1 consistency guards for link-only E005 and E002 contraction ablations",
                "C2 visible final E003 checkmate and its E002 liveness",
            ],
            "solver_input_guard": "All versions keep the current solver-ingestion guard for unsupported publication syntax.",
            "fixture_groups": {
                "regression": "Targeted regressions organized by invariant or action-mechanism family.",
                "evaluation": "Fresh boundary cases aggregating eval_positive (valid) and eval_negative (invalid).",
                "retrospective": "Four anonymous authored chapters, reported without ground-truth labels or error-rate denominators.",
            },
            "error_rates": "A positive detection rejects an invalid case. False negatives accept invalid cases and false positives reject valid cases. W001 does not change pass/fail.",
            "exactness": "Primary code presence asks whether every labeled primary code occurred. Exact set equality compares the actual error-code set with the labeled primary set, so additional diagnostics affect only exact equality.",
        },
        "regression_family_count": len(regression_families),
        "regression_families": {
            family: {"count": len(cases), "cases": cases} for family, cases in regression_families.items()
        },
        "versions": {
            version: {group: _accuracy(group_rows, version) for group, group_rows in groups.items()}
            for version in validators
        },
        "labeled_cases": rows,
        "retrospective_cases": retrospective,
    }


def load_catalog(directory: Path | None) -> ChapterCatalog | None:
    if directory is None:
        return None
    directory = directory.resolve()
    data = json.loads((directory / "index.json").read_text(encoding="utf-8"))
    content = data if isinstance(data, dict) else {"chapters": data}
    catalog = ChapterCatalog.model_validate({**content, "directory": directory})
    if {entry.number for entry in catalog.chapters} != {1, 2, 3, 4}:
        raise ValueError("The retrospective catalog needs chapters numbered 1–4")
    return catalog


def load_chapters(pack: LoadedPack, catalog: ChapterCatalog | None) -> dict[str, Chapter]:
    chapters = {}
    if catalog is None:
        return chapters
    for entry in catalog.chapters:
        case = load_story(catalog.path_for(entry))
        speaker_ids = {}
        for person in pack.people:
            if person.id not in case.table.participants:
                continue
            for alias in (person.id, person.name, person.short_name):
                if speaker_ids.setdefault(alias, person.id) != person.id:
                    raise RuntimeError("A chapter cast has an ambiguous speaker alias")
        chapters[f"Case_{chr(64 + entry.number)}"] = (case, pack.table_setting.player, speaker_ids)
    return chapters


def _input_hashes(pack: LoadedPack, catalog: ChapterCatalog | None) -> dict[str, Any]:
    pack_json = json.dumps(pack.model_dump(mode="json", exclude={"directory"}), sort_keys=True, ensure_ascii=True)
    return {
        "pack_metadata_sha256": hashlib.sha256(pack_json.encode()).hexdigest(),
        "raw_chapter_sha256": {
            f"Case_{chr(64 + entry.number)}": hashlib.sha256(catalog.path_for(entry).read_bytes()).hexdigest()
            for entry in (catalog.chapters if catalog is not None else ())
        },
    }


def _digest(paths: Iterable[Path], root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(set(paths)):
        name = path.relative_to(root).as_posix().encode()
        contents = path.read_bytes()
        for octets in (name, contents):
            digest.update(len(octets).to_bytes(8, "big"))
            digest.update(octets)
    return digest.hexdigest()


def _provenance() -> dict[str, Any]:
    source = Path(inspect.getfile(lint)).resolve()
    engine = REPO_ROOT
    if not source.is_relative_to(engine / "src/culprit"):
        raise RuntimeError("Run the benchmark with the engine from this checkout")

    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", "-C", os.fspath(engine), *args])

    scope = ("src", "pyproject.toml", "uv.lock")
    has_git = (engine / ".git").exists()
    if has_git:
        names = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *scope).split(b"\0")
        source_paths = [engine / os.fsdecode(name) for name in names if name and (engine / os.fsdecode(name)).is_file()]
    else:
        source_paths = [*source.parents[1].rglob("*.py"), engine / "pyproject.toml", engine / "uv.lock"]
    benchmark_files = [Path(__file__).resolve(), *_BENCH.glob("benchmark_*.py")]
    return {
        "python": platform.python_version(),
        "clingo": clingo.__version__,
        "pydantic": pydantic.__version__,
        "platform": platform.system(),
        "architecture": platform.machine(),
        "engine_git_head": git("rev-parse", "HEAD").decode().strip() if has_git else None,
        "engine_source_dirty": bool(git("--no-optional-locks", "status", "--porcelain", "--", *scope)) if has_git else None,
        "engine_source_sha256": _digest(source_paths, engine),
        "benchmark_source_sha256": _digest(benchmark_files, _BENCH),
    }


def _write_json(path: Path, result: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False, mode="w", encoding="utf-8") as file:
            temporary = Path(file.name)
            json.dump(result, file, ensure_ascii=True, indent=2, allow_nan=False)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _helper(stem: str) -> Any:
    return import_module(f"{__package__}.{stem}" if __package__ else stem)


def _print_summary(rq1: dict[str, Any], rq2: dict[str, Any], rq4: dict[str, Any], progress: Callable[[str], None]) -> None:
    def fraction(metric: dict[str, Any]) -> str:
        return f"{metric['numerator']}/{metric['denominator']}"

    for version, groups in rq1["versions"].items():
        tally = groups["all_labeled"]
        progress(
            f"RQ1 {version} | FNR {fraction(tally['false_negative'])} | FPR {fraction(tally['false_positive'])}"
            f" | accuracy {fraction(tally['pass_fail_accuracy'])}"
            f" | primary codes {fraction(tally['primary_error_codes_present'])}"
            f" | exact error sets {fraction(tally['exact_error_code_sets'])}"
            f" | eval accuracy {fraction(groups['evaluation']['pass_fail_accuracy'])}"
        )
    error_counts: Counter[str] = Counter()
    for row in rq1["labeled_cases"]:
        error_counts.update(row["versions"]["V2"]["error_counts"])
    progress("RQ1 V2 diagnostic counts | " + " ".join(f"{code}={count}" for code, count in sorted(error_counts.items())))
    warnings = rq1["versions"]["V2"]["all_labeled"]["W001"]
    progress(f"RQ1 V2 W001 | TP {warnings['true_positive']} | FP {warnings['false_positive']} | FN {warnings['false_negative']}")
    rows = rq2["rows"]
    calls = [row["solve_calls"] for row in rows]
    highest = max(rows, key=lambda row: row["prefixes_visited"])
    slowest = max(rows, key=lambda row: row["median_ms"])
    progress(
        f"RQ2 {len(rows)} cases | {min(calls)}–{max(calls)} solves"
        f" | {highest['case']} visited {highest['prefixes_visited']} prefixes, {highest['solve_calls']} solves"
        f" | peak median {slowest['median_ms']:.2f} ms ({slowest['case']})"
    )
    l1, l2, l3 = (rq4[level] for level in ("level1", "level2", "level3"))
    progress(
        f"RQ4 {'pass' if rq4['pass'] else 'fail'} | wins {l1['passed_cases']}/{l1['cases']}, {l1['action_errors']} action errors"
        f" | blocks {l2['tested']}/{l2['declared']}, {l2['false_wins']} false wins, {l2['action_errors']} action errors"
        f" | logical BFS {l3['states']} states, {l3['edges_tested']} transitions"
        f" | timed BFS {l3['timed_states']} states, {l3['timed_choice_edges_tested']} choices, {l3['deadline_edges_tested']} deadlines"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", type=Path, default=DEFAULT_PACK, help="Content pack for the retrospective chapters")
    parser.add_argument("--chapters-dir", type=Path, help="Optional directory containing the retrospective chapter index and cases")
    parser.add_argument("--output", type=Path, default=REPO_ROOT / "outputs/benchmarks/results_local.json",
                        help="Write results to this JSON file")
    options = parser.parse_args()

    def progress(message: str) -> None:
        print(message, flush=True)

    progress("Loading benchmark inputs")
    pack = load_pack(options.pack)
    catalog = load_catalog(options.chapters_dir)
    fingerprints = _input_hashes(pack, catalog)
    chapters = load_chapters(pack, catalog)
    inputs = _helper("benchmark_fixtures")
    scaling = _helper("benchmark_scaling")
    fidelity = _helper("benchmark_fidelity")
    fixtures = inputs.labeled_fixtures()
    provenance = _provenance()
    rq1 = run_rq1(fixtures, chapters, progress=progress)
    rq2 = scaling.run_rq2(inputs.locked_study(), chapters, progress=progress)
    rq4 = fidelity.run_rq4(fixtures, chapters, pack, progress=progress)
    if _provenance() != provenance:
        raise RuntimeError("Benchmark or engine source changed during measurement")
    if _input_hashes(load_pack(options.pack), load_catalog(options.chapters_dir)) != fingerprints:
        raise RuntimeError("Local benchmark inputs changed during measurement")
    _write_json(options.output, {"environment": provenance, "inputs": fingerprints, "rq1": rq1, "rq2": rq2, "rq4": rq4})
    _print_summary(rq1, rq2, rq4, progress)
    progress("Wrote benchmark JSON")
    if not rq4["pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
