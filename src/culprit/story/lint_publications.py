"""Check that a winning action can justify each statement it publishes."""

from __future__ import annotations

import re
from dataclasses import dataclass

import clingo
from clingo import ast

from .judge import _fresh_atom
from .judge import is_consistent as _satisfiable
from .lint_input import LintError, _FactSpec, _classify_asp_statements

_PERJURY_FACTS = {"lied", "perjury", "contradicted", "false_claim", "exposed_lie"}
_INCLUDE_DIRECTIVE = re.compile(r'"(?:\\.|[^"\\])*"|%\*.*?\*%|%[^\n]*|(?P<include>#include\b)', re.DOTALL)


@dataclass(frozen=True)
class _Publication:
    entry: _FactSpec
    atoms: tuple[clingo.Symbol, ...] = ()
    constraints: tuple[ast.AST, ...] = ()
    invalid: tuple[str, ...] = ()


def _parse_publication(entry: _FactSpec) -> _Publication:
    # Includes are expanded before the AST callback can reject the directive.
    if any(match.lastgroup == "include" for match in _INCLUDE_DIRECTIVE.finditer(entry.asp)):
        return _Publication(entry, invalid=("#include",))
    nodes: list[ast.AST] = []
    try:
        _classify_asp_statements(entry.asp, parse=True, on_statement=nodes.append)
    except RuntimeError:
        return _Publication(entry, invalid=(entry.asp,))
    atoms = []
    constraints = []
    invalid = []
    for node in nodes:
        if node.ast_type == ast.ASTType.Rule and node.head.ast_type == ast.ASTType.Literal:
            head = node.head
            if head.sign == ast.Sign.NoSign:
                if head.atom.ast_type == ast.ASTType.BooleanConstant and not head.atom.value:
                    constraints.append(node)
                    continue
                if head.atom.ast_type == ast.ASTType.SymbolicAtom and not node.body:
                    try:
                        symbol = clingo.parse_term(str(head.atom.symbol))
                    except RuntimeError:
                        pass
                    else:
                        if symbol.type == clingo.SymbolType.Function and symbol.positive and symbol.name:
                            atoms.append(symbol)
                            continue
        invalid.append(str(node))
    return _Publication(entry, tuple(atoms), tuple(constraints), tuple(invalid))


@dataclass(frozen=True)
class _PerjuryMarker:
    atom: clingo.Symbol | None = None
    error: str | None = None


def _perjury_marker(
    publications: tuple[_Publication, ...],
    speaker_id: str | None,
    *,
    perjury: bool,
) -> _PerjuryMarker:
    markers = [atom for pub in publications for atom in pub.atoms if atom.name in _PERJURY_FACTS]
    if not markers:
        return _PerjuryMarker()
    if not perjury:
        return _PerjuryMarker(error="위증 표시는 카드 없는 위증 반박에서만 공개할 수 있습니다.")
    if len(markers) > 1:
        return _PerjuryMarker(error="발언과 라운드의 establishes에 새 위증 표시는 하나까지 허용됩니다.")
    atom = markers[0]
    if speaker_id is not None and (not atom.arguments or str(atom.arguments[0]) != speaker_id):
        return _PerjuryMarker(error=f"위증 표시 {str(atom)!r}의 첫 인수는 화자 ID {speaker_id!r}여야 합니다.")
    return _PerjuryMarker(atom)


def _marker_context(
    context: list[str], marker: clingo.Symbol | None,
) -> tuple[list[str], bool]:
    if marker is None:
        return context, True
    augmented = [*context, f"{marker}."]
    return (augmented, True) if _satisfiable(augmented) else (context, False)


def _violates_constraint(context: list[str], constraint: ast.AST) -> bool:
    marker = _fresh_atom("__publication_violation", (*context, str(constraint)))
    location = constraint.head.location
    term = ast.Function(location, marker, [], 0)
    head = ast.Literal(location, ast.Sign.NoSign, ast.SymbolicAtom(term))
    # The fresh atom is true exactly when some grounding of the body is true.
    witness = constraint.update(head=head)
    return _satisfiable([*context, str(witness), f":- not {marker}."])


def _publication_errors(
    publications: tuple[_Publication, ...],
    evidence_context: list[str],
    cards: tuple[str, ...],
    marker: _PerjuryMarker,
) -> list[LintError]:
    errors = []
    evidence = f"카드 {', '.join(map(repr, cards))}" if cards else "카드 없는 증명"
    if not _satisfiable(evidence_context):
        return [
            LintError(
                "E012", pub.entry.location,
                f"근거 없는 공개(UNJUSTIFIED_PUBLICATION): {evidence}의 문맥이 모순됩니다.",
            )
            for pub in publications
        ]
    context, marker_consistent = _marker_context(evidence_context, marker.atom)
    for pub in publications:
        def error(detail: str) -> LintError:
            return LintError("E012", pub.entry.location, f"근거 없는 공개(UNJUSTIFIED_PUBLICATION): {detail}")

        errors.extend(
            error(f"{stmt!r}은 양의 그라운드 사실 또는 무결성 제약이어야 합니다.")
            for stmt in pub.invalid
        )
        for atom in pub.atoms:
            if marker.error is not None and atom.name in _PERJURY_FACTS:
                errors.append(error(marker.error))
            elif atom == marker.atom:
                if not marker_consistent:
                    errors.append(error(f"위증 표시 {str(atom)!r}를 추가하면 {evidence}의 문맥이 모순됩니다."))
            elif _satisfiable([*context, f":- {atom}."]):
                errors.append(error(f"{evidence}로 사실 {str(atom)!r}을(를) 확정할 수 없습니다."))
        for constraint in pub.constraints:
            if _violates_constraint(context, constraint):
                errors.append(error(f"{evidence}로 제약 {str(constraint)!r}을(를) 확정할 수 없습니다."))
    return errors


def _zero_evidence_visibility_errors(
    location: str,
    publications: tuple[_Publication, ...],
    context: list[str],
    visible: set[str],
    marker: _PerjuryMarker,
) -> list[LintError]:
    context, _ = _marker_context(context, marker.atom)
    asserted = {atom for pub in publications for atom in pub.atoms}
    return [
        LintError(
            "E003", location,
            f"미선언 전제(UNDEFINED_PREMISE): 카드 없는 정답의 확정 사실 {str(atom)!r}에 선행 근거가 없습니다.",
        )
        for atom in sorted(asserted)
        if atom != marker.atom and str(atom) not in visible and _satisfiable([*context, f":- {atom}."])
    ]
