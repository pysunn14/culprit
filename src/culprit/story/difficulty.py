"""Measure formal story difficulty without modifying the authored case."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from fractions import Fraction
from math import log2
from statistics import mean

import clingo
from clingo import ast

from ..pack import LoadedPack
from .case import AgreeAction, Debate, Link, StoryCase
from .judge import PickMode, _agree_atoms, _agree_query, _base, _combo_targets, _fresh_atom, judge_action
from .lint import lint_story_slo
from .lint_input import _ActionSpec, _ComboSpec, _FactSpec, _classify_asp_statements, _detect_guilty_atom
from .lint_proofs import _Proof, _find_proofs
from .lint_publications import _parse_publication, _perjury_marker, _publication_errors
from .lint_worlds import _checkmate_error, _core_signatures, _escape_worlds, _solve_brave


@dataclass(frozen=True)
class DifficultyReport:
    guessing_bits: float
    support_depth: dict[str, int | float]
    contraction: dict[str, int | float]
    coupling: dict[str, int | float]
    backed_decoy_ratio: dict[str, int | float]

    def to_dict(self) -> dict[str, float | dict[str, int | float]]:
        return asdict(self)


_Board = tuple[str, ...]
_Worlds = set[frozenset[clingo.Symbol]]


@dataclass(frozen=True)
class _Move:
    link: Link
    pattern: str
    proofs: list[_Proof]
    publications: _Board
    after: _Board
    chance: Fraction


def _actions(debate: Debate) -> Iterator[tuple[Link, PickMode, Link | AgreeAction]]:
    for link in debate.links:
        yield link, "refute", link
        if link.agree is not None:
            yield link, "agree", link.agree


def _hand_by_round(case: StoryCase) -> list[dict[str, str]]:
    # Every pile must be flipped before the debate. An authored but unrevealed
    # card never enters the Game hand, regardless of legacy lint availability.
    reveals: dict[int, set[str]] = defaultdict(set)
    for scene in case.scenes:
        reveals[scene.before_debate].update(scene.reveals)
    held: set[str] = set()
    hands = []
    for index in range(len(case.debates)):
        held.update(reveals[index])
        hands.append({name: card.asp for name, card in case.cards.items() if name in held})
    return hands


def _action_proofs(
    case: StoryCase, link: Link, mode: PickMode, action: Link | AgreeAction,
    context: list[str], held: dict[str, str],
) -> tuple[list[_Proof], str, Fraction]:
    shift = None
    if action.combo is not None:
        target, second = _combo_targets(case, link, context, mode)
        pattern = f"combo_{action.combo.mode}"
        if action.combo.mode == "shift":
            shift = second
    else:
        target = _agree_query(case, _agree_atoms(link), context) if mode == "agree" else link.claim
        pattern = "zero_perjury" if action.zero_evidence else "card"
    if mode == "agree":
        pattern = f"agree_{pattern}"

    # The linter's proof iterator uses the Game's baseline, consistency and
    # two-card requirements. Its joint proof represents both legal orders.
    combo = _ComboSpec(action.combo.mode, action.combo.claim) if action.combo is not None else None
    proofs, _ = _find_proofs(context, held, _ActionSpec(True, combo, action.zero_evidence), target, shift)
    if not proofs:
        return proofs, pattern, Fraction(0)
    hand_size = len(held)
    if action.zero_evidence:
        chance = Fraction(1)
    elif action.combo is not None:
        orders = 2 if action.combo.mode == "joint" else 1
        chance = Fraction(orders * len(proofs), hand_size * (hand_size - 1))
    else:
        chance = Fraction(len(proofs), hand_size)
    return proofs, pattern, chance


def _round_moves(case: StoryCase, debate: Debate, before: _Board, held: dict[str, str]) -> list[_Move]:
    available = list(_actions(debate))
    context = _base(case, before)
    moves = []
    for link, mode, action in available:
        if action.expect != ("break" if mode == "refute" else "agree"):
            continue
        followup = link.followup or debate.followup
        if action.zero_evidence and followup is None:
            continue
        proofs, pattern, chance = _action_proofs(case, link, mode, action, context, held)
        if not chance:
            continue
        chance /= len(available)
        if followup is not None:
            chance *= Fraction(sum(option.correct for option in followup.options), len(followup.options))
        publications = (*link.establishes, *debate.establishes)
        after = tuple(dict.fromkeys((*before, *publications)))
        moves.append(_Move(link, pattern, proofs, publications, after, chance))
    return moves


def _winning_rounds(
    case: StoryCase, hands: list[dict[str, str]],
) -> tuple[Fraction, list[dict[_Board, list[_Move]]]]:
    # Propagating unconditional mass implements the conditional per-round odds
    # without assuming that successful branches reach the next round equally.
    mass = {(): Fraction(1)}
    rounds = []
    for debate, held in zip(case.debates, hands, strict=True):
        next_mass: dict[_Board, Fraction] = defaultdict(Fraction)
        transitions = {}
        for before, weight in mass.items():
            moves = _round_moves(case, debate, before, held)
            transitions[before] = moves
            for move in moves:
                next_mass[move.after] += weight * move.chance
        rounds.append(transitions)
        mass = next_mass
    total = sum(mass.values(), Fraction(0))
    if not total:
        raise ValueError("No winning play finishes every debate without a penalty.")

    # Remove locally successful actions that cannot complete the remaining case.
    reachable = mass.keys()
    for transitions in reversed(rounds):
        for before in tuple(transitions):
            moves = [move for move in transitions[before] if move.after in reachable]
            if moves:
                transitions[before] = moves
            else:
                del transitions[before]
        reachable = transitions.keys()
    return total, rounds


def _statements(program: str) -> _Board:
    return tuple(statement for statement, _ in _classify_asp_statements(program, parse=True))


def _support_size(
    proof: _Proof, held: dict[str, str], context_units: list[tuple[str, bool]],
) -> int:
    # Keep the winning card identities and submission positions fixed. Removing
    # a card's entire ASP unit still has to pass the original necessity checks.
    card_asps = {name: held[name] for name in proof.cards}
    units = [(None, asp, removable) for asp, removable in context_units]
    units.extend((name, asp, True) for name, asp in card_asps.items())

    def holds(selected: list[tuple[str | None, str, bool]]) -> bool:
        context = [asp for card, asp, _ in selected if card is None]
        cards = dict.fromkeys(card_asps, "")
        cards.update((card, asp) for card, asp, _ in selected if card is not None)
        return proof.holds(context, cards, exact=True)

    # NAF is nonmonotone: a unit that was necessary on one pass can become
    # removable after other deletions. Stop at a single-ablation fixed point.
    while True:
        before = len(units)
        for index in range(before - 1, -1, -1):
            if not units[index][2]:
                continue
            ablated = units[:index] + units[index + 1:]
            if holds(ablated):
                units = ablated
        if len(units) == before:
            return sum(removable for _, _, removable in units)


def _support_sizes(
    case: StoryCase, rounds: list[dict[_Board, list[_Move]]], hands: list[dict[str, str]],
) -> list[int]:
    # Keep open statements in place so removing a fact cannot move another
    # statement across a #program directive.
    pieces = [(case.core, False), *_classify_asp_statements(case.open, parse=True)]
    pieces.extend((rule.asp, True) for rule in case.rules.values())
    sizes = []
    for transitions, held in zip(rounds, hands, strict=True):
        for before, moves in transitions.items():
            support = [*pieces, *((statement, True) for entry in before for statement in _statements(entry))]
            sizes.extend(_support_size(proof, held, support) for move in moves for proof in move.proofs)
    return sizes


def _naf_rules(case: StoryCase, all_publications: _Board) -> tuple[list[str], dict[str, tuple[str, bool]]]:
    traces: list[str] = []
    heads = {}
    source = [*_base(case), *all_publications]

    def collect(node: ast.AST) -> None:
        if (
            node.ast_type != ast.ASTType.Rule
            or node.head.ast_type != ast.ASTType.Literal
            or node.head.sign != ast.Sign.NoSign
            or node.head.atom.ast_type != ast.ASTType.SymbolicAtom
            or not any(
                item.ast_type == ast.ASTType.Literal and item.sign == ast.Sign.Negation
                and item.atom.ast_type == ast.ASTType.SymbolicAtom for item in node.body
            )
        ):
            return
        term = node.head.atom.symbol
        positive = term.ast_type != ast.ASTType.UnaryOperation
        if not positive:
            term = term.argument
        if term.ast_type != ast.ASTType.Function:
            return
        name = _fresh_atom(f"__difficulty_naf_{len(traces)}", (*source, *traces))
        heads[name] = (term.name, positive)
        head = node.head.update(atom=node.head.atom.update(symbol=term.update(name=name)))
        traces.append(str(node.update(head=head)))

    for rule in case.rules.values():
        ast.parse_string(rule.asp, collect)
    return traces, heads


def _naf_reversals(case: StoryCase, boards: list[_Board]) -> int:
    traces, heads = _naf_rules(case, tuple(dict.fromkeys(entry for board in boards for entry in board)))
    if not traces:
        return 0
    derived: set[clingo.Symbol] = set()
    reversed_atoms: set[clingo.Symbol] = set()
    for board in boards:
        consistent, atoms = _solve_brave([*_base(case, board), *traces])
        if not consistent:
            raise ValueError("Cannot measure default reversals on an inconsistent board.")
        reversed_atoms.update(derived - atoms)
        for atom in atoms:
            if atom.name in heads:
                name, positive = heads[atom.name]
                derived.add(clingo.Function(name, atom.arguments, positive))
    return len(reversed_atoms)


def _publication_checks(case: StoryCase, debate: Debate, move: _Move, speaker_ids: dict[str, str]):
    publications = tuple(_parse_publication(_FactSpec("", asp, False)) for asp in move.publications)
    speaker = move.link.speaker or debate.speaker
    speaker_id = speaker if speaker in case.table.participants else speaker_ids.get(speaker)
    marker = _perjury_marker(publications, speaker_id, perjury=move.pattern == "zero_perjury")
    return publications, marker


def _path_metrics(
    case: StoryCase, path: list[_Move], hands: list[dict[str, str]], speaker_ids: dict[str, str],
) -> tuple[int, dict[str, int | float], set[tuple[int, int]], dict[str, int | float]]:
    guilty = _detect_guilty_atom(case.core, case.table.participants)
    signatures = _core_signatures(case.core, guilty) if guilty is not None else set()
    base = _base(case)
    board_states = [(), *(move.after for move in path)]
    worlds_by_board: dict[_Board, _Worlds] = {}

    def worlds(board: _Board) -> _Worlds:
        if guilty is None:
            return set()
        board = tuple(dict.fromkeys(board))
        if board not in worlds_by_board:
            worlds_by_board[board] = _escape_worlds([*base, *board], guilty, signatures)
        return worlds_by_board[board]

    histories: list[tuple[int, str]] = []
    depths = [0] * len(path)
    edges = set()
    backed = lack = 0
    collected = list(hands[-1].values())

    for index, (debate, move, held) in enumerate(zip(case.debates, path, hands, strict=True)):
        before = board_states[index]
        context = [*base, *before]
        added = tuple(statement for entry in move.publications for statement in _statements(entry))
        publications, marker = _publication_checks(case, debate, move, speaker_ids)
        with_cards = [(proof, [held[name] for name in proof.cards]) for proof in move.proofs]
        justified = [
            (proof.cards, submitted) for proof, submitted in with_cards
            if publications and not _publication_errors(publications, [*context, *submitted], proof.cards, marker)
        ]
        final = index == len(path) - 1
        checkmate_cards = [
            cards for cards in ([], collected)
            if guilty is not None and _checkmate_error([*base, *move.after, *cards], guilty) is None
        ] if final else []
        original_before, original_after = worlds(before), worlds(move.after)
        for item, (source, _) in enumerate(histories):
            remaining = tuple(statement for position, (_, statement) in enumerate(histories) if position != item)
            ablated = [*base, *remaining]
            proof_changed = any(not proof.holds(ablated, held, exact=True) for proof in move.proofs)
            justification_changed = any(
                _publication_errors(publications, [*ablated, *submitted], names, marker)
                for names, submitted in justified
            )
            checkmate_changed = guilty is not None and any(
                _checkmate_error([*ablated, *added, *cards], guilty) is not None for cards in checkmate_cards
            )
            if proof_changed or justification_changed or checkmate_changed:
                edges.add((source, index))
                depths[index] = max(depths[index], depths[source] + 1)
            elif original_after < original_before:
                ablated_before, ablated_after = worlds(remaining), worlds((*remaining, *added))
                # A reopened world that survives both sides of an independent
                # later contraction does not make that contraction dependent.
                if not ablated_after < ablated_before or (original_before - original_after) - (
                    ablated_before - ablated_after
                ):
                    edges.add((source, index))

        for link, mode, action in _actions(debate):
            if action.expect != "block":
                continue
            judgment = judge_action(case, link, held, before, mode)
            if judgment not in {"backed", "lack"}:
                raise ValueError(f"Declared block in debate {index + 1} receives winning judgment {judgment!r}.")
            backed += judgment == "backed"
            lack += judgment == "lack"
        histories.extend((index, statement) for statement in added)

    counts = [len(worlds(board)) for board in board_states]
    contraction = {
        # Without a detectable culprit the projected-universe term is neutral.
        # The floor also permits a non-SLO board with no pre-round escape worlds.
        "total_contraction_bits": sum(log2(max(1, left) / max(1, right)) for left, right in zip(counts, counts[1:])),
        "naf_reversals": _naf_reversals(case, board_states),
    }
    blocked = backed + lack
    decoys = {"backed_count": backed, "lack_count": lack, "total_blocked": blocked,
              "ratio": backed / blocked if blocked else 0.0}
    return max(depths), contraction, edges, decoys


def measure_difficulty(case: StoryCase, pack: LoadedPack | None = None, *, slo: bool = True) -> DifficultyReport:
    """Measure a verified case without running the clock or mutating the board.

    Guessing bits sum the negative binary logs of the conditional per-round
    success probabilities. The random player chooses a link and mode uniformly,
    then a card or distinct ordered pair uniformly when required, then an active
    follow-up option uniformly. The first incorrect choice ends the play.

    Support and move-pattern diversity cover every completable proof, with joint
    card order counted once for support. Support gives the size of a deterministically
    reduced set that preserves the exact submitted judgment and has no further
    valid single deletion. A named rule or submitted card is one indivisible unit.

    Board depth counts prerequisite publication rounds along the longest proof,
    justification or checkmate dependency. Board, contraction, coupling edges and
    decoys use the first completable play in authored link and refute/agree order.
    Escape worlds are stable models with the guilty atom forbidden, projected
    onto core signatures. Total contraction sums log2(|before| / |after|),
    counting an empty set as size one so the final checkmate is finite. The
    contraction term is zero for legacy cases with no detectable guilty atom.
    A NAF head reverses once if a named default derived that ground atom in a
    board model and it is absent from every model of a subsequent board,
    including the final publication.
    """
    speaker_ids = {}
    player_id = None
    if pack is not None:
        case.model_copy(deep=True).validate_pack(pack)
        speaker_ids = {person.short_name: person.id for person in pack.people}
        player_id = pack.table_setting.player
    if slo:
        errors = [
            error for error in lint_story_slo(case, player_id=player_id, speaker_ids=speaker_ids)
            if error.severity == "ERROR"
        ]
        if errors:
            details = "\n".join(f"{error.code} {error.location} {error.message}" for error in errors)
            raise ValueError(f"Story SLO verification failed.\n{details}")

    hands = _hand_by_round(case)
    mass, rounds = _winning_rounds(case, hands)
    path = []
    before = ()
    for transitions in rounds:
        move = transitions[before][0]
        path.append(move)
        before = move.after
    supports = _support_sizes(case, rounds, hands)
    depth, contraction, edges, decoys = _path_metrics(case, path, hands, speaker_ids)
    patterns = {move.pattern for transitions in rounds for moves in transitions.values() for move in moves}
    round_count = len(rounds)
    return DifficultyReport(
        guessing_bits=log2(mass.denominator) - log2(mass.numerator),
        support_depth={"mean_support": mean(supports), "max_support": max(supports), "board_chain_depth": depth},
        contraction=contraction,
        coupling={
            "cross_round_edges": len(edges),
            "coupling_density": len(edges) / max(1, round_count * (round_count - 1) // 2),
            "move_pattern_diversity": len(patterns),
        },
        backed_decoy_ratio=decoys,
    )
