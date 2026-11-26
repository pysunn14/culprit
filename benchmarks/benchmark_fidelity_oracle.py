"""Static witness and transition oracle for the runtime fidelity benchmark."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from typing import Literal

from culprit.types import PENALTY_CAP
from culprit.story import StoryCase
from culprit.story.judge import extract_agree_atoms, is_consistent
from culprit.story.lint_input import _card_availability, _normalize, _uses_rfc002
from culprit.story.lint_proofs import _action_targets, _find_proofs

Mode = Literal['refute', 'agree']
Selection = tuple[int, Mode]


@dataclass(frozen=True)
class Move:
    kind: Literal['select', 'card', 'followup']
    selection: Selection | None = None
    card: str | None = None
    option: int | None = None


@dataclass(frozen=True)
class Position:
    round: int = 0
    board: tuple[str, ...] = ()
    stage: Literal['idle', 'card', 'combo', 'followup', 'won', 'lost'] = 'idle'
    selection: Selection | None = None
    first: str | None = None


@dataclass(frozen=True)
class Edge:
    result: str
    target: Position
    wrong: bool = False


@dataclass(frozen=True)
class TimedPosition:
    position: Position
    remaining_ms: int
    wrong_count: int = 0

    def follow(self, edge: Edge, penalty_unit: int):
        wrong_count = self.wrong_count + edge.wrong
        penalty = penalty_unit * min(wrong_count, PENALTY_CAP) if edge.wrong else 0
        remaining = max(0, self.remaining_ms - penalty)
        target = edge.target if remaining else self.expired().position
        if target.round != self.position.round and target.stage != 'won':
            wrong_count = 0
        return TimedPosition(target, remaining, wrong_count), penalty

    def expired(self):
        source = self.position
        return TimedPosition(Position(source.round, source.board, 'lost'), 0, self.wrong_count)


class FidelityMismatch(AssertionError):
    """A benchmark invariant failed. Messages must contain no content-pack data."""


class RuntimeActionError(FidelityMismatch):
    """A valid UI action raised Game's ActionError."""


class ResultMismatch(FidelityMismatch):
    def __init__(self, expected, observed):
        super().__init__(f'expected result {expected}, observed {observed}')
        self.observed = observed


def require(condition, reason):
    if not condition:
        raise FidelityMismatch(reason)


class StaticCase:
    """Take proof witnesses from the linter and derive the UI transition relation."""

    def __init__(self, case: StoryCase, source, speaker_ids):
        self.case = case
        core, opened, rules, cards, debates, scenes, _, _, errors = _normalize(source, speaker_ids=speaker_ids)
        require(not errors, 'static input normalization failed')
        self.base = (core, opened, *(rule.asp for rule in rules))
        self.debates = debates
        self.cards = cards
        self.card_rounds = _card_availability(
            cards, scenes if _uses_rfc002(debates) else None, debate_count=len(debates),
        )
        self.full_case = [
            *self.base, *(card.asp for card in cards.values()),
            *(fact.asp for debate in debates for fact in debate.establishes),
            *(fact for debate in debates for link in debate.links for fact in link.establishes),
        ]
        self.context_sensitive_refute = any(
            debate.establishes or link.zero_evidence or link.establishes or link.followup or link.agree
            for debate in case.debates for link in debate.links
        )
        self.card_numbers = {card: index + 1 for index, card in enumerate(cards)}

    def selections(self, round_index):
        for index, link in enumerate(self.debates[round_index].links):
            for mode, action in (('refute', link.refute), ('agree', link.agree)):
                if action is not None:
                    yield (index, mode), action

    @cache
    def hand(self, round_index):
        return tuple(key for key, start in self.card_rounds.items() if start <= round_index)

    @cache
    def proofs(self, round_index, board, selection):
        link_index, mode = selection
        link = self.debates[round_index].links[link_index]
        action = link.agree if mode == 'agree' else link.refute
        target, shift = _action_targets(link, action, self.full_case, agree=mode == 'agree')
        held = {key: self.cards[key].asp for key in self.hand(round_index)}
        proofs, _ = _find_proofs([*self.base, *board], held, action, target, shift)
        ordered = [proof.cards for proof in proofs]
        if action.combo and action.combo.mode == 'joint':
            # Lint witnesses enumerate unordered combinations. Either order is a UI move.
            ordered.extend(tuple(reversed(proof.cards)) for proof in proofs)
        return tuple(dict.fromkeys(ordered))

    @cache
    def blocked_tag(self, round_index, board, selection):
        """Solve the opposite query directly, independently of runtime verdict dispatch."""
        index, mode = selection
        link = self.case.debates[round_index].links[index]
        base = (*self.base, *board)
        if mode == 'agree':
            atoms = link.agree.holds or extract_agree_atoms(link.claim)
            opposite = '\n'.join(f':- not {atom}.' for atom in atoms)
        else:
            opposite = link.counter.asp
        evidence = [self.cards[key].asp for key in self.hand(round_index)]
        if mode == 'refute' and not (board or self.context_sensitive_refute or link.combo):
            # The installed legacy profile checks a counter over the entire hand.
            contexts = [(*base, *evidence)]
        else:
            contexts = [base, *((*base, asp) for asp in evidence)]
        backed = any(is_consistent(context) and not is_consistent((*context, opposite)) for context in contexts)
        return 'backed' if backed else 'lack'

    def publication(self, round_index, selection):
        debate = self.debates[round_index]
        link = debate.links[selection[0]]
        return (*link.establishes, *(fact.asp for fact in debate.establishes))

    def question(self, round_index, selection):
        debate = self.case.debates[round_index]
        return debate.links[selection[0]].followup or debate.followup

    def committed(self, position, selection):
        board = tuple(dict.fromkeys((*position.board, *self.publication(position.round, selection))))
        following = position.round + 1
        phase = 'won' if following == len(self.debates) else 'idle'
        return Position(following, board, phase)

    def completed_card(self, position, selection):
        if self.question(position.round, selection):
            return Position(position.round, position.board, 'followup', selection)
        return self.committed(position, selection)

    def selected_edge(self, position, selected, action):
        witnesses = self.proofs(position.round, position.board, selected)
        require(bool(witnesses) == action.wins, 'static witness disagrees with declaration')
        if not action.wins:
            return Edge(self.blocked_tag(position.round, position.board, selected), position, True)
        if action.zero_evidence:
            require(self.question(position.round, selected), 'static perjury action lacks a follow-up')
            return Edge('zero_break', Position(position.round, position.board, 'followup', selected))
        tag = 'agree' if selected[1] == 'agree' else 'break'
        return Edge(tag, Position(position.round, position.board, 'card', selected))

    def edges(self, position):
        """Every valid choice for the projected state, including wrong submissions."""
        round_index, board, stage, selection, first = (
            position.round, position.board, position.stage, position.selection, position.first,
        )
        if stage == 'idle':
            for selected, action in self.selections(round_index):
                yield Move('select', selected), self.selected_edge(position, selected, action)
        elif stage in ('card', 'combo'):
            witnesses = self.proofs(round_index, board, selection)
            correct = 'agree_correct' if selection[1] == 'agree' else 'correct'
            for card in self.hand(round_index):
                if card == first:
                    continue
                move = Move('card', selection, card)
                if (first, card) in witnesses or (card,) in witnesses:
                    yield move, Edge(correct, self.completed_card(position, selection))
                elif stage == 'card' and any(path[0] == card for path in witnesses):
                    yield move, Edge('combo_shift', Position(round_index, board, 'combo', selection, card))
                else:
                    retry = Position(round_index, board) if stage == 'card' else position
                    yield move, Edge('wrong_card', retry, True)
        elif stage == 'followup':
            question = self.question(round_index, selection)
            for index, option in enumerate(question.options):
                move = Move('followup', selection, option=index)
                if option.correct:
                    yield move, Edge('correct', self.committed(position, selection))
                else:
                    yield move, Edge('wrong_followup', position, True)

    def describe(self, move):
        result = {'kind': move.kind}
        if move.selection is not None:
            result.update(link_index=move.selection[0], mode=move.selection[1])
        if move.card is not None:
            result['card_ordinal'] = self.card_numbers[move.card]
        if move.option is not None:
            result['option_index'] = move.option
        return result
