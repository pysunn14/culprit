"""Normalize story input and classify ASP statements for the linter."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

import clingo
from clingo import ast

from .case import StoryCase, _validate_zero_evidence, resolve_card_reference


@dataclass(frozen=True)
class LintError:
    code: str
    location: str
    message: str
    severity: Literal["ERROR", "WARN"] = "ERROR"


@dataclass(frozen=True)
class _ComboSpec:
    mode: str
    claim: str | None


@dataclass(frozen=True)
class _ActionSpec:
    wins: bool
    combo: _ComboSpec | None
    zero_evidence: bool = False
    holds: tuple[str, ...] = ()


@dataclass(frozen=True)
class _LinkSpec:
    word: str
    claim: str
    refute: _ActionSpec | None
    agree: _ActionSpec | None
    establishes: tuple[str, ...]
    followup: bool
    speaker_id: str | None


@dataclass(frozen=True)
class _FactSpec:
    location: str
    asp: str
    needs_use: bool


@dataclass(frozen=True)
class _DebateSpec:
    links: tuple[_LinkSpec, ...]
    establishes: tuple[_FactSpec, ...]
    followup: bool


@dataclass(frozen=True)
class _RuleSpec:
    name: str
    asp: str
    common: bool
    requires: tuple[str, ...]


@dataclass(frozen=True)
class _CardSpec:
    asp: str
    from_debate: int
    role: str | None


@dataclass(frozen=True)
class _SceneSpec:
    before_debate: int
    exposes: tuple[str, ...]
    reveals: tuple[str, ...]
    card_exposes: tuple[tuple[str, tuple[str, ...]], ...]


def _split_asp_statements(text: str) -> list[str]:
    stripped = re.sub(r"%[^\n]*", "", text)
    return [part.strip() + "." for part in re.split(r"\.(?=\s|$)", stripped) if part.strip()]


def _normalize_atom(text: str) -> str:
    atom = text.strip().rstrip(".")
    try:
        return str(clingo.parse_term(atom))
    except RuntimeError:
        return re.sub(r"\s+", "", atom)


def _is_positive_fact(stmt: str) -> bool:
    s = stmt.strip()
    return bool(s) and ":-" not in s and "{" not in s and "}" not in s


def _classify_asp_statements(
    text: str, *, parse: bool, on_statement: Callable[[ast.AST], None] | None = None,
) -> list[tuple[str, bool]]:
    if not parse:
        return [(stmt, _is_positive_fact(stmt)) for stmt in _split_asp_statements(text)]

    statements = []

    def collect(stmt: ast.AST) -> None:
        if stmt.ast_type == ast.ASTType.Comment:
            return
        # Clingo prepends a zero-width #program base even for empty input.
        if stmt.ast_type == ast.ASTType.Program and stmt.location.begin == stmt.location.end:
            return
        fact = (
            stmt.ast_type == ast.ASTType.Rule
            and not stmt.body
            and stmt.head.ast_type == ast.ASTType.Literal
            and stmt.head.atom.ast_type == ast.ASTType.SymbolicAtom
        )
        statements.append((str(stmt), fact))
        if on_statement is not None:
            on_statement(stmt)

    ast.parse_string(text, collect)
    return statements


def _extract_naf_head_predicates(rules: list[_RuleSpec]) -> set[str]:
    """Return predicate names defined via Negation-as-Failure default rules (`head(...) :- ..., not ...`)."""
    predicates: set[str] = set()
    for rule in rules:
        for stmt in _split_asp_statements(rule.asp):
            if ":-" not in stmt:
                continue
            head, body = stmt.split(":-", 1)
            head = head.strip()
            if not head or not re.search(r"\bnot\s+[a-z_]\w*", body):
                continue
            if match := re.match(r"^([a-z_]\w*)(?:\(|$)", head):
                predicates.add(match.group(1))
    return predicates


def _fact_predicate(stmt: str) -> str | None:
    if not _is_positive_fact(stmt):
        return None
    if match := re.match(r"^([a-z_]\w*)(?:\(|\.$)", stmt.strip()):
        return match.group(1)
    return None


def _detect_guilty_atom(
    core: str,
    participants: Mapping[str, str],
) -> str | None:
    culprits = [person for person, role in participants.items() if role != "citizen"]
    if len(culprits) != 1:
        return None
    culprit = culprits[0]
    if "cause(murder(" in core:
        return f"cause(murder({culprit}))"
    if "culprit(" in core:
        return f"culprit({culprit})"
    return None


def _normalize_action(
    raw: Mapping[str, Any], expected: str, location: str, errors: list[LintError],
) -> _ActionSpec | None:
    combo = raw.get("combo")
    zero_evidence = raw.get("zero_evidence", False)
    try:
        _validate_zero_evidence(
            zero_evidence, raw.get("zero_evidence_mode"), has_combo=combo is not None, agree=expected == "agree",
        )
    except ValueError as exc:
        errors.append(LintError("E000", location, str(exc)))
        return None
    return _ActionSpec(
        wins=raw.get("expect") == expected,
        combo=_ComboSpec(combo["mode"], combo.get("claim")) if combo else None,
        zero_evidence=zero_evidence,
        holds=tuple(raw.get("holds", ())),
    )


def _card_exposures(
    raw: Mapping[str, Any], titles: Mapping[str, str],
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    exposures = raw.get("exposes_by_role")
    roles = raw.get("roles")
    entries = list(exposures.items()) if isinstance(exposures, Mapping) else []
    if isinstance(roles, list):
        entries.extend((role.get("role"), role.get("exposes")) for role in roles if isinstance(role, Mapping))
    return tuple(
        (key, tuple(fact for fact in facts if isinstance(fact, str)))
        for role, facts in entries
        if isinstance(role, str) and role.startswith("card:") and isinstance(facts, (list, tuple))
        and (key := resolve_card_reference(role.removeprefix("card:"), titles)) is not None
    )


def _card_titles(case: Mapping[str, Any]) -> dict[str, str]:
    return {
        key: (title.strip() or key) if isinstance(title := card.get("title"), str) else key
        for key, card in case["cards"].items()
    }


def _card_reference_errors(case: Mapping[str, Any]) -> list[LintError]:
    titles = _card_titles(case)
    errors = []
    for index, entry in enumerate(case.get("chronicle") or ()):
        if not isinstance(entry, Mapping):
            continue
        ref = entry.get("after_card")
        if isinstance(ref, str) and resolve_card_reference(ref, titles) is None:
            errors.append(LintError(
                "E000", f"chronicle[{index}].after_card", f"after_card refers to an unknown card {ref!r}",
            ))
    for index, debate in enumerate(case["debates"]):
        for link in debate["links"]:
            location = f"debates[{index}].{link['word']}"
            for action, action_location in ((link, location), (link.get("agree"), f"{location}.agree")):
                combo = (action or {}).get("combo") or {}
                refs = combo.get("shift_by_card") or {}
                if not isinstance(refs, Mapping):
                    continue
                location_for_cards = f"{action_location}.combo.shift_by_card"
                resolved = {ref: resolve_card_reference(ref, titles) for ref in refs}
                if unknown := sorted(ref for ref, key in resolved.items() if key is None):
                    errors.append(LintError(
                        "E000", location_for_cards, f"combo shift_by_card refers to unknown cards: {unknown}",
                    ))
                keys = [key for key in resolved.values() if key is not None]
                if len(keys) != len(set(keys)):
                    errors.append(LintError(
                        "E000", location_for_cards, "combo shift_by_card refers to a card more than once",
                    ))
    return errors


def _uses_rfc002(debates: list[_DebateSpec]) -> bool:
    return any(
        link.agree is not None or (link.refute is not None and link.refute.zero_evidence)
        or link.establishes or link.followup
        for debate in debates for link in debate.links
    )


def _card_availability(
    cards: Mapping[str, _CardSpec], scenes: list[_SceneSpec] | None, *, debate_count: int,
) -> dict[str, int]:
    if scenes is None:
        return {name: card.from_debate for name, card in cards.items()}
    reveal_rounds = {name: scene.before_debate for scene in reversed(scenes) for name in scene.reveals}
    return {name: reveal_rounds.get(name, debate_count) for name in cards}


def _normalize(
    case: StoryCase | Mapping[str, Any], *, speaker_ids: Mapping[str, str] | None = None,
) -> tuple[
    str,
    str,
    list[_RuleSpec],
    dict[str, _CardSpec],
    list[_DebateSpec],
    list[_SceneSpec] | None,
    str | None,
    tuple[tuple[str, tuple[str, ...]], ...],
    list[LintError],
]:
    if isinstance(case, StoryCase):
        case = case.model_dump()
    participants = (case.get("table") or {}).get("participants") or {}
    speaker_ids = speaker_ids or {}

    rules = [
        _RuleSpec(name, rule["asp"], bool(rule.get("common", False)), tuple(rule.get("requires", ())))
        for name, rule in case["rules"].items()
    ]
    cards = {
        name: _CardSpec(card["asp"], int(card.get("from_debate", 0)), card.get("role"))
        for name, card in case["cards"].items()
    }
    titles = _card_titles(case)
    debates = []
    errors: list[LintError] = []
    last_debate = len(case["debates"]) - 1
    for debate_index, debate in enumerate(case["debates"]):
        location = f"debates[{debate_index}]"
        links = []
        for link in debate["links"]:
            link_location = f"{location}.{link['word']}"
            agree = link.get("agree")
            speaker = link.get("speaker") or debate.get("speaker")
            speaker_id = None
            if speaker is not None:
                speaker_id = speaker if speaker in participants else speaker_ids.get(speaker)
            links.append(
                _LinkSpec(
                    word=link["word"],
                    claim=link.get("claim", ""),
                    refute=_normalize_action(link, "break", link_location, errors),
                    agree=_normalize_action(agree, "agree", f"{link_location}.agree", errors) if agree is not None else None,
                    establishes=tuple(link.get("establishes", ())),
                    followup=link.get("followup") is not None,
                    speaker_id=speaker_id,
                )
            )
        establishes = tuple(
            _FactSpec(f"{location}.establishes[{index}]", asp, debate_index != last_debate)
            for index, asp in enumerate(debate.get("establishes", ()))
        )
        debates.append(_DebateSpec(tuple(links), establishes, debate.get("followup") is not None))

    raw_scenes = case.get("scenes")
    scenes = (
        [
            _SceneSpec(
                int(scene.get("before_debate", 0)),
                tuple(scene.get("exposes", ())),
                tuple(resolve_card_reference(ref, titles) or ref for ref in scene.get("reveals", ())),
                _card_exposures(scene, titles),
            )
            for scene in raw_scenes
        ]
        if isinstance(raw_scenes, list)
        else None
    )
    guilty = _detect_guilty_atom(case["core"], participants)
    return case["core"], case.get("open", ""), rules, cards, debates, scenes, guilty, _card_exposures(case, titles), errors
