"""Static analyzer (Linter / SLO checks) for formal story cases."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

import clingo
from clingo import ast

from .case import StoryCase, resolve_card_reference
from .judge import encode_agree_countermodel, extract_agree_atoms
from .judge import is_consistent as _satisfiable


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
    zero_evidence_mode: str | None = None
    holds: tuple[str, ...] = ()


@dataclass(frozen=True)
class _LinkSpec:
    word: str
    claim: str
    refute: _ActionSpec
    agree: _ActionSpec | None
    establishes: tuple[str, ...]
    followup: bool


@dataclass(frozen=True)
class _FactSpec:
    location: str
    asp: str
    needs_use: bool


_FactPath = tuple[_FactSpec, ...]
_ContractionCheck = tuple[_FactPath, _FactPath]
_SweepCheck = tuple[_FactPath, set[str], tuple[str, ...]]
_BULK_SWEEP_SIZE = 3


@dataclass(frozen=True)
class _DebateSpec:
    links: tuple[_LinkSpec, ...]
    establishes: tuple[_FactSpec, ...]
    followup: bool


@dataclass(frozen=True)
class _Proof:
    cards: tuple[str, ...]
    # A shift proves two different targets with one and then two cards.
    steps: tuple[tuple[str, int], ...]
    requires: tuple[tuple[str, int], ...] = ()

    def holds(self, program: list[str], held: dict[str, str], *, exact: bool = False) -> bool:
        card_asps = [held[name] for name in self.cards]
        if exact:
            if not all(
                _satisfiable([*program, *card_asps[:count], target])
                for target, count in self.requires
            ):
                return False
            if len(self.cards) == 2 and len(self.steps) == 1:
                target, _ = self.steps[0]
                if not all(_satisfiable([*program, asp, target]) for asp in card_asps):
                    return False
        return all(
            (not exact or _satisfiable([*program, *card_asps[:count]]))
            and not _satisfiable([*program, *card_asps[:count], target])
            for target, count in self.steps
        )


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


def _solve_brave(program: list[str]) -> tuple[bool, set[clingo.Symbol]]:
    control = clingo.Control(["--warn=none", "--enum-mode=brave", "-n0"])
    control.add("base", [], "\n".join(program))
    control.ground([("base", [])])
    atoms: set[clingo.Symbol] = set()
    with control.solve(yield_=True) as handle:
        for model in handle:
            atoms = set(model.symbols(atoms=True))
        sat = handle.get().satisfiable
    if sat is None:
        raise RuntimeError("clingo did not decide brave consequences")
    return sat, atoms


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


def _classify_asp_statements(text: str, *, parse: bool) -> list[tuple[str, bool]]:
    if not parse:
        return [(stmt, _is_positive_fact(stmt)) for stmt in _split_asp_statements(text)]

    statements = []

    def collect(stmt: ast.AST) -> None:
        if stmt.ast_type == ast.ASTType.Comment:
            return
        if stmt.ast_type == ast.ASTType.Program and stmt.name == "base" and not stmt.parameters:
            return
        fact = (
            stmt.ast_type == ast.ASTType.Rule
            and not stmt.body
            and stmt.head.ast_type == ast.ASTType.Literal
            and stmt.head.atom.ast_type == ast.ASTType.SymbolicAtom
        )
        statements.append((str(stmt), fact))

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


def _normalize_action(raw: Mapping[str, Any], expected: str) -> _ActionSpec:
    combo = raw.get("combo")
    return _ActionSpec(
        wins=raw.get("expect") == expected,
        combo=_ComboSpec(combo["mode"], combo.get("claim")) if combo else None,
        zero_evidence=bool(raw.get("zero_evidence", False)),
        zero_evidence_mode=raw.get("zero_evidence_mode"),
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


def _normalize(case: StoryCase | Mapping[str, Any]) -> tuple[
    str,
    str,
    list[_RuleSpec],
    dict[str, _CardSpec],
    list[_DebateSpec],
    list[_SceneSpec] | None,
    str | None,
    tuple[tuple[str, tuple[str, ...]], ...],
]:
    if isinstance(case, StoryCase):
        case = case.model_dump()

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
    last_debate = len(case["debates"]) - 1
    for debate_index, debate in enumerate(case["debates"]):
        location = f"debates[{debate_index}]"
        links = []
        for link in debate["links"]:
            agree = link.get("agree")
            links.append(
                _LinkSpec(
                    word=link["word"],
                    claim=link.get("claim", ""),
                    refute=_normalize_action(link, "break"),
                    agree=_normalize_action(agree, "agree") if agree is not None else None,
                    establishes=tuple(link.get("establishes", ())),
                    followup=link.get("followup") is not None,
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
    participants = (case.get("table") or {}).get("participants") or {}
    guilty = _detect_guilty_atom(case["core"], participants)
    return case["core"], case.get("open", ""), rules, cards, debates, scenes, guilty, _card_exposures(case, titles)


def _action_targets(
    link: _LinkSpec,
    action: _ActionSpec,
    full_case: list[str],
    *,
    agree: bool,
) -> tuple[str, str | None]:
    shift = action.combo.claim if action.combo is not None else None
    if not agree:
        return link.claim, shift
    target = encode_agree_countermodel(action.holds or extract_agree_atoms(link.claim), full_case)
    if shift is not None:
        shift = encode_agree_countermodel(extract_agree_atoms(shift), full_case)
    return target, shift


def _find_proofs(
    context: list[str],
    held: dict[str, str],
    action: _ActionSpec,
    target: str,
    shift: str | None,
) -> tuple[list[_Proof], bool]:
    if not _satisfiable(context):
        return [], True
    inconsistent = False

    def eliminates(cards: tuple[str, ...], query: str) -> bool:
        nonlocal inconsistent
        program = [*context, *(held[name] for name in cards)]
        if _satisfiable([*program, query]):
            return False
        if not _satisfiable(program):
            inconsistent = True
            return False
        return True

    if action.zero_evidence:
        proofs = [_Proof((), ((target, 0),))] if eliminates((), target) else []
        return proofs, inconsistent
    if not _satisfiable([*context, target]):
        return [], inconsistent

    proofs = []
    if action.combo is None:
        for name in held:
            if eliminates((name,), target):
                proofs.append(_Proof((name,), ((target, 1),), ((target, 0),)))
    elif shift is not None:
        for first in held:
            if not eliminates((first,), target) or not _satisfiable([*context, held[first], shift]):
                continue
            for second in held:
                if second != first and eliminates((first, second), shift):
                    proofs.append(
                        _Proof((first, second), ((target, 1), (shift, 2)), ((target, 0), (shift, 1)))
                    )
    else:
        candidates = [name for name, asp in held.items() if _satisfiable([*context, asp, target])]
        for index, first in enumerate(candidates):
            for second in candidates[index + 1:]:
                if eliminates((first, second), target):
                    proofs.append(_Proof((first, second), ((target, 2),), ((target, 0),)))
    return proofs, inconsistent


def _legacy_depth_checks(
    proofs: list[_Proof],
    held: dict[str, str],
    context: list[str],
    core_open: list[str],
    proven: list[str],
    location: str,
    intro_exempt: bool,
) -> list[LintError]:
    errors = []
    combo = len(proofs[0].cards) > 1
    silver_bullet_cards = set()
    if not combo and not intro_exempt:
        for proof in proofs:
            name = proof.cards[0]
            target, _ = proof.steps[0]
            if not _satisfiable([*context, held[name], target]):
                silver_bullet_cards.add(name)
                errors.append(
                    LintError(
                        "E001", location,
                        f"단독 은탄환 격파(SILVER_BULLET): 카드 {name!r} 1장만으로 칠판 없이 깨집니다.",
                    )
                )

    for proof in proofs:
        asps = [held[name] for name in proof.cards]
        rules_free = [*core_open, *proven]
        shift = len(proof.steps) > 1
        if any(
            _satisfiable([*rules_free, *asps[:count - 1 if shift else 0], target])
            and not _satisfiable([*rules_free, *asps[:count], target])
            for target, count in proof.steps
        ):
            if shift:
                subject = "규칙 없이 직접 모순되는 콤보 단계입니다"
            elif combo:
                subject = "규칙 없이 직접 모순되는 합동 콤보입니다"
            else:
                subject = f"카드 {proof.cards[0]!r}이 규칙 없이 직접 모순됩니다"
            errors.append(
                LintError(
                    "E004", location,
                    f"얕은 도출(SHALLOW_DERIVATION): {subject}(|MUS_rules| < 1).",
                )
            )
            break
        if not combo and not intro_exempt and proof.cards[0] not in silver_bullet_cards:
            target, _ = proof.steps[0]
            if any(not _satisfiable([*context, piece, target]) for piece in [*proven, *asps]):
                errors.append(
                    LintError(
                        "E004", location,
                        "얕은 도출(SHALLOW_DERIVATION): 독립 사실 1개만으로 깨집니다(|MUS_facts| < 2).",
                    )
                )
                break
    return errors


def _action_is_shallow(
    proof: _Proof,
    held: dict[str, str],
    core_open_rules: list[str],
    rule_asps: list[str],
    open_facts: list[str],
    proven: list[str],
) -> bool:
    fixed = [*core_open_rules, *rule_asps]
    card_asps = [held[name] for name in proof.cards]
    for target, count in proof.steps:
        support = [*open_facts, *proven, *card_asps[:count]]
        for premises in (fixed, *([*fixed, piece] for piece in support)):
            if _satisfiable(premises) and not _satisfiable([*premises, target]):
                return True

        rules_free = [*core_open_rules, *support]
        if proof.cards:
            prior_count = count - 1 if len(proof.steps) > 1 else 0
            baseline = [*core_open_rules, *open_facts, *proven, *card_asps[:prior_count]]
        else:
            baseline = core_open_rules
        if (
            _satisfiable([*baseline, target])
            and _satisfiable(rules_free)
            and not _satisfiable([*rules_free, target])
        ):
            return True
    return False


def _escape_hypotheses(program: list[str], guilty_atom: str) -> tuple[bool, set[str]]:
    sat, atoms = _solve_brave([*program, f":- {guilty_atom}."])
    predicate = "cause" if guilty_atom.startswith("cause(") else "culprit"
    return sat, {str(atom) for atom in atoms if atom.positive and atom.name == predicate and atom.arguments}


def _surviving_suspects(program: list[str], player: str | None) -> set[str]:
    _, atoms = _solve_brave(program)
    suspects = set()
    for atom in atoms:
        if not atom.positive:
            continue
        if atom.match("culprit", 1):
            suspects.add(str(atom.arguments[0]))
        elif atom.match("cause", 1):
            murder = atom.arguments[0]
            if murder.match("murder", 1) and murder.positive:
                suspects.add(str(murder.arguments[0]))
    suspects.discard(player)
    return suspects


_Signature = tuple[str, int, bool]


def _core_signatures(core: str, guilty_atom: str) -> set[_Signature]:
    guilty = clingo.parse_term(guilty_atom)
    signatures = {(guilty.name, len(guilty.arguments), guilty.positive)}

    def collect(node: ast.AST | ast.ASTSequence) -> None:
        if isinstance(node, ast.ASTSequence):
            for child in node:
                collect(child)
            return
        if node.ast_type == ast.ASTType.SymbolicAtom:
            term = node.symbol
            positive = term.ast_type != ast.ASTType.UnaryOperation
            if not positive:
                term = term.argument
            if term.ast_type == ast.ASTType.Function:
                signatures.add((term.name, len(term.arguments), positive))
            return
        for key in node.child_keys:
            child = getattr(node, key)
            if child is not None:
                collect(child)

    ast.parse_string(core, collect)
    return signatures


def _escape_worlds(
    program: list[str],
    guilty_atom: str,
    signatures: set[_Signature],
) -> set[frozenset[clingo.Symbol]]:
    control = clingo.Control(["--warn=none", "--project=project", "-n0"])
    control.add("base", [], "\n".join([*program, f":- {guilty_atom}."]))
    control.add(
        "base", [],
        "\n".join(
            f"#project {'' if positive else '-'}{name}/{arity}."
            for name, arity, positive in sorted(signatures)
        ),
    )
    control.ground([("base", [])])
    worlds = set()
    with control.solve(yield_=True) as handle:
        for model in handle:
            worlds.add(
                frozenset(
                    atom for atom in model.symbols(atoms=True)
                    if (atom.name, len(atom.arguments), atom.positive) in signatures
                )
            )
        if handle.get().satisfiable is None:
            raise RuntimeError("clingo did not decide the escape worlds")
    return worlds


def _contraction_error(
    base_rules: list[str],
    before: list[str],
    added: list[str],
    guilty_atom: str,
    location: str,
    *,
    projection: set[_Signature] | None,
) -> LintError | None:
    before_program = [*base_rules, *before]
    after_program = [*before_program, *added]
    if projection is None:
        sat_before, escape_before = _escape_hypotheses(before_program, guilty_atom)
        sat_after, escape_after = _escape_hypotheses(after_program, guilty_atom)
        contracted = not sat_after or bool(escape_before - escape_after)
    else:
        worlds_before = _escape_worlds(before_program, guilty_atom, projection)
        worlds_after = _escape_worlds(after_program, guilty_atom, projection)
        sat_before = bool(worlds_before)
        contracted = worlds_after < worlds_before
    if not sat_before:
        return LintError(
            "E005", location,
            "탈출구 축소 실패(NO_CONTRACTION): 라운드 시작 전 이미 무죄 탈출 모델(U_t)이 비어 있습니다."
            if projection is None else "탈출구 축소 실패(NO_CONTRACTION): 시작 전 이미 무죄 탈출 모델이 비어 있습니다.",
        )
    if not contracted:
        return LintError(
            "E005", location,
            "탈출구 축소 실패(NO_CONTRACTION): 라운드 종료 후에도 범인의 무죄 탈출 가설(U_t)이 줄지 않았습니다."
            if projection is None else "탈출구 축소 실패(NO_CONTRACTION): 종료 후 무죄 탈출 모델이 엄격하게 줄지 않았습니다.",
        )
    return None


def _supports_world_elimination(
    fact: _FactSpec,
    base_rules: list[str],
    guilty_atom: str,
    player: str | None,
    projection: set[_Signature] | None,
    checkmate_paths: list[_FactPath],
    contractions: dict[_ContractionCheck, str],
    card_checks: list[_SweepCheck],
) -> bool:
    # These checks passed on the original paths. Reuse the same facts except for this entry.
    def omit(path: _FactPath) -> list[str]:
        return [entry.asp for entry in path if entry != fact]

    for path in checkmate_paths:
        if fact in path and _satisfiable([*base_rules, *omit(path), f":- {guilty_atom}."]):
            return True

    for path, survivors, cards in card_checks:
        if fact not in path:
            continue
        context = [*base_rules, *omit(path)]
        ablated_survivors = _surviving_suspects(context, player)
        if len(ablated_survivors) < _BULK_SWEEP_SIZE or len(ablated_survivors) <= len(survivors):
            continue
        if any(
            len(ablated_survivors - _surviving_suspects([*context, card], player)) >= _BULK_SWEEP_SIZE
            for card in cards
        ):
            return True

    return any(
        _contraction_error(base_rules, omit(path), omit(added), guilty_atom, location, projection=projection) is not None
        for (path, added), location in contractions.items() if fact in path or fact in added
    )


def _visible_facts(
    debate_index: int,
    scenes: list[_SceneSpec] | None,
    cards: dict[str, _CardSpec],
    proven: list[str],
    card_exposes: tuple[tuple[str, tuple[str, ...]], ...],
    *,
    parse: bool,
) -> set[str] | None:
    if scenes is None:
        return None
    visible: set[str] = set()
    sources = list(proven)
    revealed: set[str] = set()
    exposures = list(card_exposes)
    for scene in scenes:
        if scene.before_debate <= debate_index:
            visible.update(_normalize_atom(atom) for atom in scene.exposes)
            revealed.update(scene.reveals)
            exposures.extend(scene.card_exposes)
    sources.extend(cards[key].asp for key in cards if key in revealed)
    visible.update(_normalize_atom(atom) for key, facts in exposures if key in revealed for atom in facts)
    for asp in sources:
        visible.update(_normalize_atom(stmt) for stmt, fact in _classify_asp_statements(asp, parse=parse) if fact)
    return visible


def _visibility_errors(
    location: str,
    proofs: list[_Proof],
    held: dict[str, str],
    core: str,
    open_statements: list[tuple[str, bool]],
    rules: list[_RuleSpec],
    proven: list[str],
    visible: set[str],
    *,
    exact: bool,
) -> list[LintError]:
    errors = []
    missing_reported: set[str] = set()
    open_text = "\n".join(stmt for stmt, _ in open_statements)
    rule_asps = [rule.asp for rule in rules]
    for proof in proofs:
        for index, (stmt, fact) in enumerate(open_statements):
            if not fact:
                continue
            atom = _normalize_atom(stmt)
            if atom in visible or atom in missing_reported:
                continue
            open_without = "\n".join(s for j, (s, _) in enumerate(open_statements) if j != index)
            if not proof.holds([core, open_without, *rule_asps, *proven], held, exact=exact):
                missing_reported.add(atom)
                errors.append(
                    LintError(
                        "E003", location,
                        f"미선언 전제(UNDEFINED_PREMISE): 사건 전제 {atom!r}가 토론 전 장면 exposes(V_t)에 없습니다.",
                    )
                )
        for index, rule in enumerate(rules):
            if rule.common or not rule.requires:
                continue
            unseen = [_normalize_atom(req) for req in rule.requires if _normalize_atom(req) not in visible | missing_reported]
            rules_without = [asp for j, asp in enumerate(rule_asps) if j != index]
            if unseen and not proof.holds([core, open_text, *rules_without, *proven], held, exact=exact):
                for req in unseen:
                    missing_reported.add(req)
                    errors.append(
                        LintError(
                            "E003", location,
                            f"미선언 전제(UNDEFINED_PREMISE): 규칙 {rule.name!r}의 필수 포석 {req!r}가 토론 전 exposes(V_t)에 없습니다.",
                        )
                    )
    return errors


_PERJURY_FACTS = {"lied", "perjury", "contradicted", "false_claim", "exposed_lie"}


def _zero_evidence_visibility_errors(
    action: _ActionSpec,
    location: str,
    establishes: tuple[_FactSpec, ...],
    context: list[str],
    visible: set[str],
) -> list[LintError]:
    asserted = [
        stmt for entry in establishes
        for stmt, fact in _classify_asp_statements(entry.asp, parse=True)
        if fact and _fact_predicate(stmt) is not None
    ]
    if not asserted:
        return []
    _, atoms = _solve_brave(asserted)
    return [
        LintError(
            "E003", location,
            f"미선언 전제(UNDEFINED_PREMISE): 카드 없는 정답의 확정 사실 {str(atom)!r}에 선행 근거가 없습니다.",
        )
        for atom in sorted(atoms)
        if str(atom) not in visible
        and not (action.zero_evidence_mode == "perjury" and atom.name in _PERJURY_FACTS)
        and _satisfiable([*context, f":- {atom}."])
    ]


def lint_story_slo(
    case: StoryCase | Mapping[str, Any],
    *,
    allow_intro_silver_bullet: bool = False,
    player_id: str | None = None,
) -> list[LintError]:
    """Check the authored proof paths, their premises, and the escape worlds."""
    core, open_text, rules, cards, debates, scenes, guilty_atom, card_exposes = _normalize(case)
    player = player_id or (case.player if isinstance(case, StoryCase) else case.get("player"))
    core_open = [core, open_text]
    rule_asps = [rule.asp for rule in rules]
    base_rules = [*core_open, *rule_asps]
    references = [] if isinstance(case, StoryCase) else _card_reference_errors(case)
    errors: list[LintError] = list(references)

    uses_rfc002 = any(
        link.agree is not None or link.refute.zero_evidence or link.establishes or link.followup
        for debate in debates for link in debate.links
    )
    all_round_facts = [fact for debate in debates for fact in debate.establishes]
    link_facts = {
        (debate_index, link.word): tuple(
            _FactSpec(
                f"debates[{debate_index}].{link.word}.establishes[{fact_index}]", asp,
                debate_index < len(debates) - 1 or any(
                    action is not None and action.wins and action.zero_evidence_mode == "lemma"
                    for action in (link.refute, link.agree)
                ),
            )
            for fact_index, asp in enumerate(link.establishes)
        )
        for debate_index, debate in enumerate(debates) for link in debate.links
    }
    all_link_facts = [fact for facts in link_facts.values() for fact in facts]
    all_card_asps = [card.asp for card in cards.values()]
    full_case = [*base_rules, *all_card_asps, *(fact.asp for fact in (*all_round_facts, *all_link_facts))]
    inconsistent_case = LintError("E000", "case", "사건 전체(규칙·카드·establishes)가 모순입니다.")
    legacy_case_consistent = uses_rfc002 or _satisfiable(full_case)

    # Defaults may be defeated later. Hard assertions on the board cannot.
    naf_heads = _extract_naf_head_predicates(rules)
    for fact in (*all_round_facts, *all_link_facts):
        for stmt in _split_asp_statements(fact.asp):
            pred = _fact_predicate(stmt)
            if pred and pred in naf_heads:
                errors.append(
                    LintError(
                        "E000", fact.location,
                        f"NAF 하드 팩트 오염 금지: 기본값 규칙 결론({pred})을 establishes에 직접 넣지 마세요.",
                    )
                )

    round_has_agree_win = [
        any(link.agree is not None and link.agree.wins for link in debate.links) for debate in debates
    ]
    non_agree_rounds = [debate for debate, agree_win in zip(debates, round_has_agree_win) if not agree_win]
    if any(round_has_agree_win) and non_agree_rounds and not any(
        link.agree is not None for debate in non_agree_rounds for link in debate.links
    ):
        errors.append(
            LintError(
                "W001", "case", "동의가 정답이 아닌 라운드에도 반박/동의 선택지가 필요합니다.", "WARN",
            )
        )

    open_statements = _classify_asp_statements(open_text, parse=uses_rfc002)
    open_facts = [stmt for stmt, fact in open_statements if fact]
    core_open_rules = [core, "\n".join(stmt for stmt, fact in open_statements if not fact)]
    projection = _core_signatures(core, guilty_atom) if uses_rfc002 and guilty_atom is not None else None
    reveal_rounds = {
        name: scene.before_debate for scene in reversed(scenes or []) for name in scene.reveals
    }
    use_reveal_rounds = uses_rfc002 and scenes is not None
    paths: list[_FactPath] = [()]
    used_facts: set[_FactSpec] = set()
    staged_facts: dict[_FactSpec, int] = {}
    contractions: dict[_ContractionCheck, str] = {}
    card_checks: list[_SweepCheck] = []
    final_proofs: list[_Proof] = []

    for debate_index, debate in enumerate(debates):
        round_location = f"debates[{debate_index}]"
        if sum(link.agree is not None for link in debate.links) == 1:
            errors.append(LintError("E009", round_location, "반박/동의 선택지가 한 단어에만 있습니다."))
        held = {
            name: card.asp
            for name, card in cards.items()
            if (reveal_rounds.get(name, len(debates)) if use_reveal_rounds else card.from_debate)
            <= debate_index
        }
        next_paths = []
        for path in paths:
            proven = [fact.asp for fact in path]
            context = [*base_rules, *proven]
            visible = _visible_facts(debate_index, scenes, cards, proven, card_exposes, parse=uses_rfc002)
            survivors = _surviving_suspects(context, player) if guilty_atom is not None else set()
            card_eliminations: dict[str, set[str]] = {}
            winners: dict[_FactPath, set[str]] = {}
            lemma_actions: list[tuple[str, str]] = []
            for link in debate.links:
                location = f"{round_location}.{link.word}"
                facts = link_facts[debate_index, link.word]
                evidence_by_action: list[set[frozenset[str]]] = []
                for action in (link.refute, link.agree):
                    if action is None or (not action.wins and link.agree is None):
                        continue
                    agree = action is link.agree
                    action_location = f"{location}.agree" if agree else location
                    if action.wins and action.zero_evidence_mode == "lemma":
                        lemma_actions.append((link.word, action_location))
                    can_finish = not action.zero_evidence or link.followup or debate.followup
                    if action.wins and not can_finish:
                        errors.append(
                            LintError("E008", action_location, "증거 없는 정답에 후속 질문(followup)이 없습니다.")
                        )
                    try:
                        target, shift = _action_targets(link, action, full_case, agree=agree)
                    except ValueError as exc:
                        errors.append(LintError("E000", action_location, str(exc)))
                        continue
                    proofs, inconsistent = _find_proofs(context, held, action, target, shift)
                    evidence_by_action.append({frozenset(proof.cards) for proof in proofs})
                    if inconsistent and action.wins:
                        errors.append(
                            LintError("E010", action_location, "정답의 증명 문맥이 증거 제출 전후에 모순됩니다.")
                        )
                    if not action.wins:
                        continue
                    if visible is not None and action.zero_evidence and not inconsistent:
                        errors.extend(_zero_evidence_visibility_errors(
                            action, action_location, (*facts, *debate.establishes), context, visible,
                        ))
                    if not proofs:
                        if not uses_rfc002:
                            if not _satisfiable([*context, target]):
                                message = "카드 제출 전 이미 칠판(proven)과 모순됩니다."
                            elif action.combo is not None:
                                message = f"2단 콤보({action.combo.mode})를 완성하는 카드 쌍이 없습니다."
                            else:
                                message = "칠판(proven)과 어떤 카드를 결합해도 주장이 깨지지 않습니다."
                        elif not action.zero_evidence and not _satisfiable([*context, target]):
                            message = "카드 제출 전 이미 칠판(proven)에서 해당 판정이 성립합니다."
                        else:
                            message = "칠판(proven)과 사용 가능한 증거로 지정된 정답을 증명할 수 없습니다."
                        errors.append(LintError("E000", action_location, message))
                        continue

                    if guilty_atom is not None and debate_index == len(debates) - 1 and can_finish:
                        final_proofs.extend(proofs)
                    if guilty_atom is not None:
                        for name in dict.fromkeys(name for proof in proofs for name in proof.cards):
                            if name not in card_eliminations:
                                card_eliminations[name] = (
                                    survivors - _surviving_suspects([*context, held[name]], player)
                                    if len(survivors) >= _BULK_SWEEP_SIZE else set()
                                )
                            removed = card_eliminations[name]
                            if len(removed) >= _BULK_SWEEP_SIZE:
                                errors.append(LintError(
                                    "E011", action_location,
                                    f"용의자 일괄 소거(BULK_ALIBI_SWEEP): 카드 {name!r} 한 장이 "
                                    f"용의자 {len(removed)}명을 제외합니다({', '.join(sorted(removed))}).",
                                ))

                    if not agree and not action.zero_evidence:
                        errors.extend(
                            _legacy_depth_checks(
                                proofs, held, base_rules, core_open, proven, location,
                                allow_intro_silver_bullet and debate_index == 0,
                            )
                        )
                    elif any(
                        _action_is_shallow(proof, held, core_open_rules, rule_asps, open_facts, proven)
                        for proof in proofs
                    ):
                        errors.append(
                            LintError(
                                "E004", action_location,
                                "얕은 도출(SHALLOW_DERIVATION): 독립 사실 2개와 사건 규칙이 필요합니다.",
                            )
                        )

                    if visible is not None:
                        errors.extend(
                            _visibility_errors(
                                action_location, proofs, held, core, open_statements, rules, proven, visible,
                                exact=uses_rfc002,
                            )
                        )
                    for fact in path:
                        if not fact.needs_use or fact in used_facts:
                            continue
                        ablated = [*base_rules, *(entry.asp for entry in path if entry != fact)]
                        if any(not proof.holds(ablated, held, exact=uses_rfc002) for proof in proofs):
                            used_facts.add(fact)

                    non_lemma_words = winners.setdefault(facts, set())
                    if action.zero_evidence and guilty_atom is None:
                        errors.append(
                            LintError("E005", action_location, "탈출 가설을 판정할 진범을 식별할 수 없습니다.")
                        )
                    if action.zero_evidence_mode == "perjury" and guilty_atom is not None:
                        error = _contraction_error(
                            base_rules, proven, [fact.asp for fact in facts], guilty_atom,
                            action_location, projection=projection,
                        )
                        if error:
                            errors.append(error)
                            continue
                        contractions[path, facts] = action_location
                    if action.zero_evidence_mode != "lemma" and can_finish:
                        non_lemma_words.add(link.word)

                if len(evidence_by_action) == 2 and evidence_by_action[0] & evidence_by_action[1]:
                    errors.append(LintError("E010", location, "같은 증거로 반박과 동의가 모두 성립합니다."))

            non_sweeping_cards = tuple(
                held[name] for name, removed in card_eliminations.items() if len(removed) < _BULK_SWEEP_SIZE
            )
            if path and non_sweeping_cards:
                card_checks.append((path, survivors, non_sweeping_cards))

            # Only the solved link publishes its facts. An invalid round still
            # contributes its shared facts so later rounds can be diagnosed.
            contracting_words: set[str] = set()
            for facts, non_lemma_words in (winners or {(): set()}).items():
                added = (*facts, *debate.establishes)
                staged_facts.update(dict.fromkeys(added, debate_index))
                next_paths.append((*path, *added))
                consistent = not added or _satisfiable([*context, *(fact.asp for fact in added)])
                if not consistent:
                    errors.append(
                        LintError("E000", f"{round_location}.establishes", "누적된 칠판(proven)이 규칙과 모순됩니다.")
                    )
                if debate_index < len(debates) - 1 and not added:
                    errors.append(
                        LintError(
                            "E002", round_location, "미사용 확정 사실(DEAD_FACT): 비최종 라운드에 establishes가 비어 있습니다.",
                        )
                    )
                if guilty_atom is not None:
                    error = _contraction_error(
                        base_rules, proven, [fact.asp for fact in added], guilty_atom,
                        round_location, projection=projection,
                    )
                    if error:
                        errors.append(error)
                    elif consistent:
                        contractions[path, added] = round_location
                        contracting_words.update(non_lemma_words)
            if guilty_atom is not None:
                for word, location in lemma_actions:
                    if not contracting_words - {word}:
                        errors.append(LintError(
                            "E005", location,
                            "단독 lemma 라운드 금지. 같은 라운드에 탈출 모델을 줄이는 별도의 정답 발언이 필요합니다.",
                        ))
        paths = list(dict.fromkeys(next_paths))

    if final_proofs and all(
        proof.cards and all(cards[name].role == "alibi" for name in proof.cards)
        for proof in final_proofs
    ):
        errors.append(LintError(
            "E011", f"debates[{len(debates) - 1}]",
            "용의자 일괄 소거(BULK_ALIBI_SWEEP): 최종 토론의 모든 정답이 알리바이 카드만 사용합니다.",
        ))

    if not legacy_case_consistent:
        return [inconsistent_case, *references, *dict.fromkeys(error for error in errors if error.code == "E010")]

    # Every path that can finish the case must eliminate the remaining escape worlds.
    checkmate_paths: list[_FactPath] = []
    checkmate_errors: list[LintError] = []
    if guilty_atom is not None:
        for path in paths:
            final_proven = [fact.asp for fact in path]
            if not _satisfiable([*base_rules, *final_proven, f":- not {guilty_atom}."]):
                checkmate_errors.append(
                    LintError(
                        "E006", "case",
                        f"불완전 체크메이트(INCOMPLETE_CHECKMATE): 최종 칠판에서 진범 유죄 모델({guilty_atom})이 성립하지 않습니다.",
                    )
                )
            elif _satisfiable([*base_rules, *final_proven, f":- {guilty_atom}."]):
                checkmate_errors.append(
                    LintError(
                        "E006", "case",
                        "불완전 체크메이트(INCOMPLETE_CHECKMATE): 최종 라운드 종료 후에도 범인의 무죄 탈출 모델(U_end)이 남아 있습니다.",
                    )
                )
            else:
                checkmate_paths.append(path)

    for fact, debate_index in staged_facts.items():
        if not fact.needs_use or fact in used_facts:
            continue
        non_final = debate_index < len(debates) - 1
        if non_final and guilty_atom is not None and _supports_world_elimination(
            fact, base_rules, guilty_atom, player, projection, checkmate_paths, contractions, card_checks,
        ):
            continue
        purpose = "이후 라운드 증명" if uses_rfc002 else "이후 라운드 모순 증명"
        if non_final and guilty_atom is not None:
            purpose += ", 탈출 세계 축소 또는 용의자 좁히기"
        errors.append(
            LintError(
                "E002", fact.location,
                f"미사용 확정 사실(DEAD_FACT): {fact.asp!r}가 {purpose}에 기여하지 않습니다.",
            )
        )

    if uses_rfc002 and any(
        not _satisfiable([*base_rules, *all_card_asps, *(fact.asp for fact in path)])
        for path in paths
    ):
        errors.insert(0, inconsistent_case)
    errors.extend(checkmate_errors)

    # E007 (SIMPLE_ELIMINATION): culprit must not be forced by alibi/location cards alone without trick/meta/negative evidence.
    if guilty_atom is not None:
        tagged = [spec for spec in cards.values() if spec.role is not None]
        if tagged:
            alibi_asps = [spec.asp for spec in cards.values() if spec.role == "alibi"]
            non_trick_asps = [
                spec.asp for spec in cards.values() if spec.role not in {"trick", "meta", "negative"}
            ]
            if alibi_asps and not _satisfiable([*base_rules, *alibi_asps, f":- {guilty_atom}."]):
                errors.append(
                    LintError(
                        "E007",
                        "case",
                        "단순 알리바이 소거(SIMPLE_ELIMINATION): 트릭·메타·부재 증거 없이 알리바이 카드만으로 진범이 확정됩니다.",
                    )
                )
            elif not _satisfiable([*base_rules, *non_trick_asps, f":- {guilty_atom}."]):
                errors.append(
                    LintError(
                        "E007",
                        "case",
                        "단순 알리바이 소거(SIMPLE_ELIMINATION): trick/meta/negative 증거를 모두 빼도 진범이 확정됩니다.",
                    )
                )

    return list(dict.fromkeys(errors))
