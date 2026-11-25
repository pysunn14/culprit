"""Read the case's ASP claims against the proven context and held cards."""

import re
from collections.abc import Iterable
from typing import Literal

import clingo
from clingo import ast

from .case import Link, StoryCase


PickMode = Literal["refute", "agree"]


def _base(case: StoryCase, proven: Iterable[str] = ()) -> list[str]:
    return [case.core, case.open, *(rule.asp for rule in case.rules.values()), *proven]


def is_consistent(program: Iterable[str]) -> bool:
    control = clingo.Control(["--warn=none"])
    control.add("base", [], "\n".join(program))
    control.ground([("base", [])])
    result = control.solve().satisfiable
    if result is None:
        raise RuntimeError("clingo did not decide the story claim")
    return result


def _ground_atom(text: str) -> str:
    try:
        symbol = clingo.parse_term(text)
    except RuntimeError as exc:
        raise ValueError(f"expected a ground ASP atom: {text!r}") from exc
    if symbol.type != clingo.SymbolType.Function or not symbol.name:
        raise ValueError(f"expected a ground ASP atom: {text!r}")
    return str(symbol)


def extract_agree_atoms(claim: str) -> list[str]:
    atoms: list[str] = []

    def collect(statement: ast.AST) -> None:
        if statement.ast_type in (ast.ASTType.Program, ast.ASTType.Comment):
            return
        if statement.ast_type == ast.ASTType.Rule:
            head, body = statement.head, statement.body
            if (
                head.ast_type == ast.ASTType.Literal
                and head.atom.ast_type == ast.ASTType.BooleanConstant
                and not head.atom.value
                and len(body) == 1
                and body[0].ast_type == ast.ASTType.Literal
                and body[0].sign == ast.Sign.Negation
                and body[0].atom.ast_type == ast.ASTType.SymbolicAtom
            ):
                atoms.append(_ground_atom(str(body[0].atom.symbol)))
                return
        raise ValueError("provide agree.holds for claims beyond ':- not <atom>.' constraints")

    try:
        ast.parse_string(claim, collect, logger=lambda _code, _message: None)
    except RuntimeError as exc:
        raise ValueError("cannot extract ground atoms from an invalid ASP claim") from exc
    if not atoms:
        raise ValueError("agree.holds or ground claim atoms are required")
    return atoms


def encode_agree_countermodel(holds: Iterable[str], context: Iterable[str] = ()) -> str:
    atoms = [_ground_atom(atom) for atom in holds]
    if not atoms:
        raise ValueError("agreement requires at least one ground atom")
    # Include all possible query inputs in the name check. Only the query may
    # define the marker so adding it cannot change the existing predicates.
    names = set(re.findall(r"[A-Za-z_][A-Za-z_0-9]*", "\n".join((*context, *atoms))))
    marker = "__claim_holds"
    while marker in names:
        marker += "_"
    return f"{marker} :- {', '.join(atoms)}. :- {marker}."


def _agree_atoms(link: Link) -> list[str]:
    assert link.agree is not None
    return link.agree.holds or extract_agree_atoms(link.claim)


def _excludes(context: list[str], query: str) -> bool:
    return is_consistent(context) and not is_consistent([*context, query])


def refute_holds(
    case: StoryCase, claim: str, cards: Iterable[str] = (), proven: Iterable[str] = (),
) -> bool:
    return _excludes([*_base(case, proven), *(case.cards[card].asp for card in cards)], claim)


def agree_holds(
    case: StoryCase, holds: Iterable[str], cards: Iterable[str] = (), proven: Iterable[str] = (),
) -> bool:
    context = [*_base(case, proven), *(case.cards[card].asp for card in cards)]
    return _excludes(context, encode_agree_countermodel(holds, context))


def zero_evidence_breaks(case: StoryCase, link: Link, proven: Iterable[str] = ()) -> bool:
    return link.zero_evidence and refute_holds(case, link.claim, proven=proven)


def zero_evidence_agrees(case: StoryCase, link: Link, proven: Iterable[str] = ()) -> bool:
    return (
        link.agree is not None and link.agree.zero_evidence
        and agree_holds(case, _agree_atoms(link), proven=proven)
    )


def _card_hit(context: list[str], card_asp: str, query: str) -> bool:
    return is_consistent([*context, query]) and _excludes([*context, card_asp], query)


def card_breaks(case: StoryCase, link: Link, card: str, proven: Iterable[str] = ()) -> bool:
    return not link.zero_evidence and _card_hit(_base(case, proven), case.cards[card].asp, link.claim)


def card_agrees(case: StoryCase, link: Link, card: str, proven: Iterable[str] = ()) -> bool:
    if link.agree is None or link.agree.zero_evidence:
        return False
    context = _base(case, proven)
    card_asp = case.cards[card].asp
    query = encode_agree_countermodel(_agree_atoms(link), [*context, card_asp])
    return _card_hit(context, card_asp, query)


def _combo_targets(
    case: StoryCase, link: Link, context: list[str], mode: PickMode,
) -> tuple[str, str]:
    combo = link.agree.combo if mode == "agree" and link.agree is not None else link.combo
    assert combo is not None
    if mode == "refute":
        return link.claim, combo.claim or link.claim
    all_asp = [*context, *(card.asp for card in case.cards.values())]
    first = encode_agree_countermodel(_agree_atoms(link), all_asp)
    if combo.claim is None:
        return first, first
    return first, encode_agree_countermodel(extract_agree_atoms(combo.claim), all_asp)


def combo_first_hit(
    case: StoryCase,
    link: Link,
    card: str,
    held: Iterable[str],
    proven: Iterable[str] = (),
    *,
    mode: PickMode = "refute",
) -> bool:
    """Whether the card makes a valid first move in a shift or joint combo."""
    action = link.agree if mode == "agree" else link
    if action is None or action.combo is None:
        return False
    context = _base(case, proven)
    first_query, second_query = _combo_targets(case, link, context, mode)
    if not is_consistent([*context, first_query]):
        return False
    first = [*context, case.cards[card].asp]
    if not is_consistent(first):
        return False
    others = [case.cards[other].asp for other in held if other != card]
    if action.combo.mode == "shift":
        return not is_consistent([*first, first_query]) and any(
            _card_hit(first, other, second_query) for other in others
        )
    # Neither card decides a joint combo on its own.
    return is_consistent([*first, first_query]) and any(
        is_consistent([*context, other, first_query]) and _excludes([*first, other], first_query)
        for other in others
    )


def combo_second_hit(
    case: StoryCase,
    link: Link,
    first_card: str,
    second_card: str,
    proven: Iterable[str] = (),
    *,
    mode: PickMode = "refute",
) -> bool:
    """Whether the second card completes the two-card move."""
    action = link.agree if mode == "agree" else link
    if action is None or action.combo is None or second_card == first_card:
        return False
    context = _base(case, proven)
    _, query = _combo_targets(case, link, context, mode)
    second_asp = case.cards[second_card].asp
    if mode == "agree" and action.combo.mode == "joint" and not is_consistent([*context, second_asp, query]):
        return False
    return _card_hit([*context, case.cards[first_card].asp], second_asp, query)


def judge_word(case: StoryCase, link: Link, held: Iterable[str], proven: Iterable[str] = ()) -> str:
    proven_list = list(proven)
    held_list = list(held)
    if proven_list or case.uses_proven_context() or link.combo is not None:
        context = _base(case, proven_list)
        if link.combo is not None:
            if any(combo_first_hit(case, link, card, held_list, proven_list) for card in held_list):
                return "break"
        elif any(card_breaks(case, link, card, proven_list) for card in held_list):
            return "break"
        if _excludes(context, link.counter.asp):
            return "backed"
        if any(_excludes([*context, case.cards[card].asp], link.counter.asp) for card in held_list):
            return "backed"
        return "lack"
    program = [*_base(case), *(case.cards[card].asp for card in held_list)]
    if not is_consistent(program):
        return "lack"
    if not is_consistent([*program, link.claim]):
        return "break"
    return "lack" if is_consistent([*program, link.counter.asp]) else "backed"


def judge_action(
    case: StoryCase,
    link: Link,
    held: Iterable[str],
    proven: Iterable[str] = (),
    mode: PickMode = "refute",
) -> str:
    proven_list, held_list = list(proven), list(held)
    if mode == "refute":
        if zero_evidence_breaks(case, link, proven_list):
            return "zero_break"
        return judge_word(case, link, held_list, proven_list)

    agree = link.agree
    if agree is None:
        return "lack"
    if agree.expect == "agree":
        if zero_evidence_agrees(case, link, proven_list):
            return "zero_agree"
        if agree.combo is not None:
            if any(combo_first_hit(case, link, card, held_list, proven_list, mode=mode) for card in held_list):
                return "agree"
        elif any(card_agrees(case, link, card, proven_list) for card in held_list):
            return "agree"
    forced = "\n".join(f":- not {_ground_atom(atom)}." for atom in _agree_atoms(link))
    if refute_holds(case, forced, proven=proven_list) or any(
        refute_holds(case, forced, (card,), proven_list) for card in held_list
    ):
        return "backed"
    return "lack"
