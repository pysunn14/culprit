"""Find and replay the proof paths exercised by story actions."""

from __future__ import annotations

from dataclasses import dataclass

from .judge import _excludes, encode_agree_countermodel, extract_agree_atoms
from .judge import is_consistent as _satisfiable
from .lint_input import LintError, _ActionSpec, _CardSpec, _LinkSpec, _RuleSpec, _SceneSpec
from .lint_input import _classify_asp_statements, _normalize_atom


@dataclass(frozen=True)
class _Proof:
    cards: tuple[str, ...]
    # A shift proves two different targets with one and then two cards.
    steps: tuple[tuple[str, int], ...]
    requires: tuple[tuple[str, int], ...] = ()
    preserved_target: str | None = None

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
        if self.preserved_target is not None and _satisfiable([*program, *card_asps, self.preserved_target]):
            return False
        return all(
            (not exact or _satisfiable([*program, *card_asps[:count]]))
            and not _satisfiable([*program, *card_asps[:count], target])
            for target, count in self.steps
        )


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
                if (
                    second != first and eliminates((first, second), shift)
                    and not _satisfiable([*context, held[first], held[second], target])
                ):
                    proofs.append(
                        _Proof(
                            (first, second), ((target, 1), (shift, 2)), ((target, 0), (shift, 1)),
                            preserved_target=target,
                        )
                    )
    else:
        candidates = [name for name, asp in held.items() if _satisfiable([*context, asp, target])]
        for index, first in enumerate(candidates):
            for second in candidates[index + 1:]:
                if eliminates((first, second), target):
                    proofs.append(_Proof((first, second), ((target, 2),), ((target, 0),)))
    return proofs, inconsistent


def _single_card_refute_errors(
    proofs: list[_Proof],
    held: dict[str, str],
    context: list[str],
    location: str,
) -> list[LintError]:
    errors = []
    for proof in proofs:
        name = proof.cards[0]
        target, _ = proof.steps[0]
        if not _satisfiable([*context, held[name], target]):
            errors.append(
                LintError(
                    "E001", location,
                    f"단독 은탄환 격파(SILVER_BULLET): 카드 {name!r} 1장만으로 칠판 없이 깨집니다.",
                )
            )
    return errors


def _action_is_shallow(
    proof: _Proof,
    held: dict[str, str],
    core_open_rules: list[str],
    rule_asps: list[str],
    open_facts: list[str],
    proven: list[str],
    *,
    intro_exempt: bool,
) -> bool:
    fixed = [*core_open_rules, *rule_asps]
    background = [*fixed, *open_facts]
    rules_free = [*core_open_rules, *open_facts, *proven]
    card_asps = [held[name] for name in proof.cards]
    for target, count in proof.steps:
        step_cards = card_asps[:count]
        prior_count = count - 1 if proof.preserved_target is not None else 0
        prior = [*rules_free, *card_asps[:prior_count]] if proof.cards else core_open_rules
        if _satisfiable([*prior, target]) and _excludes([*rules_free, *step_cards], target):
            return True

        pieces = proven if intro_exempt else [*proven, *step_cards]
        if _satisfiable([*fixed, target]):
            baseline = fixed
            pieces = [*open_facts, *pieces]
        elif _satisfiable([*background, target]):
            # A NAF claim can require an open fact just to make the baseline satisfiable.
            baseline = background
        else:
            continue
        if any(_excludes([*baseline, piece], target) for piece in pieces):
            return True
    return False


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


@dataclass(frozen=True)
class _VisibleContext:
    program: list[str]
    unseen_open: dict[int, str]
    unseen_requires: dict[int, tuple[str, ...]]


def _visible_context(
    core: str,
    open_statements: list[tuple[str, bool]],
    rules: list[_RuleSpec],
    proven: list[str],
    visible: set[str],
) -> _VisibleContext:
    unseen_open = {
        index: atom for index, (stmt, fact) in enumerate(open_statements)
        if fact and (atom := _normalize_atom(stmt)) not in visible
    }
    unseen_requires = {
        index: unseen for index, rule in enumerate(rules)
        if not rule.common and (
            unseen := tuple(atom for req in rule.requires if (atom := _normalize_atom(req)) not in visible)
        )
    }
    visible_open = "\n".join(stmt for index, (stmt, _) in enumerate(open_statements) if index not in unseen_open)
    visible_rules = [rule.asp for index, rule in enumerate(rules) if index not in unseen_requires]
    return _VisibleContext([core, visible_open, *visible_rules, *proven], unseen_open, unseen_requires)


def _visibility_errors(
    location: str,
    proofs: list[_Proof],
    held: dict[str, str],
    core: str,
    open_statements: list[tuple[str, bool]],
    rules: list[_RuleSpec],
    proven: list[str],
    visible: _VisibleContext,
    *,
    exact: bool,
) -> list[LintError]:
    errors = []
    open_text = "\n".join(stmt for stmt, _ in open_statements)
    rule_asps = [rule.asp for rule in rules]
    for proof in proofs:
        ablation_failed = False
        for index, atom in visible.unseen_open.items():
            open_without = "\n".join(s for j, (s, _) in enumerate(open_statements) if j != index)
            if not proof.holds([core, open_without, *rule_asps, *proven], held, exact=exact):
                ablation_failed = True
                errors.append(
                    LintError(
                        "E003", location,
                        f"미선언 전제(UNDEFINED_PREMISE): 사건 전제 {atom!r}가 토론 전 장면 exposes(V_t)에 없습니다.",
                    )
                )
        for index, unseen in visible.unseen_requires.items():
            rule = rules[index]
            rules_without = [asp for j, asp in enumerate(rule_asps) if j != index]
            if not proof.holds([core, open_text, *rules_without, *proven], held, exact=exact):
                ablation_failed = True
                for req in unseen:
                    errors.append(
                        LintError(
                            "E003", location,
                            f"미선언 전제(UNDEFINED_PREMISE): 규칙 {rule.name!r}의 필수 포석 {req!r}가 토론 전 exposes(V_t)에 없습니다.",
                        )
                    )
        if not proof.holds(visible.program, held, exact=exact) and not ablation_failed:
            missing = [repr(atom) for atom in dict.fromkeys(visible.unseen_open.values())]
            missing.extend(
                f"{rules[index].name} requires {req!r}"
                for index, unseen in visible.unseen_requires.items() for req in unseen
            )
            errors.append(LintError(
                "E003", location,
                "미선언 전제(UNDEFINED_PREMISE): 공개된 전제만으로 증명을 재현할 수 없습니다."
                + (f" 공개되지 않은 전제: {', '.join(missing)}." if missing else ""),
            ))
    return errors
