"""Analyze suspect worlds and changes in escape paths."""

from __future__ import annotations

from collections.abc import Callable

import clingo
from clingo import ast

from .judge import is_consistent as _satisfiable
from .lint_input import LintError, _CardSpec, _FactSpec, _RuleSpec, _SceneSpec
from .lint_input import _classify_asp_statements
from .lint_proofs import _visible_context, _visible_facts


_FactPath = tuple[_FactSpec, ...]
_ContractionCheck = tuple[_FactPath, _FactPath]
_SweepCheck = tuple[_FactPath, set[str], tuple[str, ...]]
_CheckmateErrors = tuple[LintError | None, LintError | None]
_VisibleCheckmateCheck = tuple[_FactPath, tuple[bool, bool]]
_BULK_SWEEP_SIZE = 3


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


def _perjury_contraction_error(
    base_rules: list[str],
    before: list[str],
    added: list[str],
    guilty_atom: str,
    location: str,
    *,
    projection: set[_Signature] | None,
) -> LintError | None:
    # Escape worlds alone cannot distinguish a guilty-only board from an inconsistent board.
    if added and not _satisfiable([*base_rules, *before, *added]):
        return LintError(
            "E005", location, "탈출 가설 축소 실패(NO_CONTRACTION): 위증 링크 단독 게시가 현재 보드와 모순됩니다.",
        )
    return _contraction_error(base_rules, before, added, guilty_atom, location, projection=projection)


def _ablation_breaks_contraction(
    base_rules: list[str],
    before: list[str],
    added: list[str],
    guilty_atom: str,
    location: str,
    *,
    projection: set[_Signature] | None,
) -> bool:
    # The ablated board must also satisfy the original check's consistency requirement.
    return not _satisfiable([*base_rules, *before, *added]) or (
        _contraction_error(base_rules, before, added, guilty_atom, location, projection=projection) is not None
    )


def _checkmate_error(
    program: list[str], guilty_atom: str, *, with_cards: bool = False,
) -> LintError | None:
    context = "수집한 카드를 포함한 최종 문맥" if with_cards else "최종 칠판"
    if not _satisfiable([*program, f":- not {guilty_atom}."]):
        return LintError(
            "E006", "case",
            f"불완전 체크메이트(INCOMPLETE_CHECKMATE): {context}에서 진범 유죄 모델({guilty_atom})이 성립하지 않습니다.",
        )
    if _satisfiable([*program, f":- {guilty_atom}."]):
        return LintError(
            "E006", "case",
            f"불완전 체크메이트(INCOMPLETE_CHECKMATE): {context}에 범인의 무죄 탈출 모델(U_end)이 남아 있습니다.",
        )
    return None


def _visible_checkmate_errors(
    core: str,
    open_program: str | list[tuple[str, bool]],
    rules: list[_RuleSpec],
    scenes: list[_SceneSpec] | None,
    held: dict[str, _CardSpec],
    card_exposes: tuple[tuple[str, tuple[str, ...]], ...],
    final_round: int,
    path: _FactPath,
    guilty_atom: str,
) -> _CheckmateErrors | None:
    proven = [fact.asp for fact in path]
    visible = _visible_facts(final_round, scenes, held, proven, card_exposes, parse=True)
    if visible is None:
        return None
    # Legacy proof replay uses a textual splitter that can group adjacent facts.
    open_statements = (
        _classify_asp_statements(open_program, parse=True) if isinstance(open_program, str) else open_program
    )
    context = _visible_context(core, open_statements, rules, proven, visible)
    board_error = _checkmate_error(context.program, guilty_atom)
    hand_error = _checkmate_error([*context.program, *(card.asp for card in held.values())], guilty_atom, with_cards=True)
    if board_error is None and hand_error is None:
        return None, None

    missing = [repr(atom) for atom in dict.fromkeys(context.unseen_open.values())]
    missing.extend(
        f"{rules[index].name} requires {atom!r}"
        for index, unseen in context.unseen_requires.items() for atom in unseen
    )
    detail = f" 공개되지 않은 전제: {', '.join(missing)}." if missing else ""

    def visibility_error(error: LintError | None) -> LintError | None:
        if error is None:
            return None
        return LintError(
            "E003", "debates",
            f"가시 범위 오류(VISIBILITY_SCOPE): 공개 전제에서 재현 실패. {error.message}{detail}",
        )

    return visibility_error(board_error), visibility_error(hand_error)


def _supports_visible_checkmate(
    fact: _FactSpec,
    guilty_atom: str,
    checks: list[_VisibleCheckmateCheck],
    replay: Callable[[_FactPath, str], _CheckmateErrors | None],
) -> bool:
    for path, passed in checks:
        if fact not in path:
            continue
        # An ablated publication can also remove a rule from the visible program.
        errors = replay(tuple(entry for entry in path if entry != fact), guilty_atom)
        assert errors is not None
        if any(was_valid and error is not None for was_valid, error in zip(passed, errors, strict=True)):
            return True
    return False


def _supports_world_elimination(
    fact: _FactSpec,
    base_rules: list[str],
    collected_cards: list[str],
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
        if fact not in path:
            continue
        remaining = omit(path)
        if any(
            _checkmate_error([*base_rules, *cards, *remaining], guilty_atom) is not None
            for cards in ([], collected_cards)
        ):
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
        _ablation_breaks_contraction(base_rules, omit(path), omit(added), guilty_atom, location, projection=projection)
        for (path, added), location in contractions.items() if fact in path or fact in added
    )
