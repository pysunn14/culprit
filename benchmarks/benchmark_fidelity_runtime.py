"""Drive the real Game via the UI protocol, with a fixed clock and read-only observations."""

from culprit.pack import LoadedPack
from culprit.story import ActionError, Game, StoryCase

from benchmark_fidelity_oracle import (
    FidelityMismatch, Position, ResultMismatch, RuntimeActionError, StaticCase, TimedPosition, require,
)
from benchmark_fixtures import compact_differential


CHOICE_RESULTS = {
    'agree', 'agree_correct', 'backed', 'break', 'combo_shift', 'correct', 'lack',
    'wrong_card', 'wrong_followup', 'zero_break',
}


def synthetic_case(data):
    case = StoryCase.model_validate(data)
    people = list(case.table.participants)
    host = next(person for person in people if person != case.player)
    room = case.table.start_room
    pack = LoadedPack.model_validate({
        'title': 'Neutral trial', 'frame': '', 'directory': '.',
        'people': [
            {
                'id': person, 'name': person, 'short_name': person, 'role': 'cast',
                'portrait': '', 'portrait_style': 'illustration', 'art': '',
                'profile': {'facts': [], 'bio': ''}, 'first_person': '',
                'calls': {}, 'speech': '', 'tics': [], 'debate': '', 'relations': {}, 'lines': [],
            }
            for person in people
        ],
        'board': {
            'name': 'Neutral board', 'width': 1, 'height': 1, 'start': room, 'openings': [],
            'rooms': [{'id': room, 'name': room, 'kind': 'room', 'x': 0, 'y': 0, 'w': 1, 'h': 1}],
        },
        'items': [], 'slots': [{'id': 's1', 'label': '19:00'}, {'id': 's2', 'label': '19:30'}],
        'rules': {},
        'table_setting': {
            'host': host, 'player': case.player,
            'welcome': [{'speaker': host, 'text': 'Welcome to 『{game}』.'}],
            'win': [{'speaker': host, 'text': 'Time {budget}, first penalty {penalty:1}.'}],
            'start': [{'speaker': host, 'text': 'Begin.'}],
        },
    })
    return case, pack, StaticCase(case, data, {person: person for person in people})


def compact_case():
    return synthetic_case(compact_differential())


class Player:
    def __init__(self, case, pack, oracle):
        self.now_ms = 0
        self.game = Game(case, pack, clock=lambda: self.now_ms)
        self.oracle = oracle
        self.state = self.game.snapshot()
        self.navigation_actions = 0
        self.drain()
        self.check(Position())

    def act(self, kind, **fields):
        try:
            reply = self.game.act({'type': kind, 'version': self.state['version'], **fields})
        except ActionError as exc:
            # An engine exception may contain authored words, paths, or labels.
            raise RuntimeActionError('Game.act raised ActionError') from exc
        self.state = reply['state']
        return reply

    def drain(self):
        remaining = self.state['remaining_ms']
        for _ in range(10000):
            step = self.state['step']
            if step in ('choosing', 'finished'):
                require(self.state['remaining_ms'] == remaining, 'navigation changed the fixed-clock budget')
                return
            if step == 'table':
                reply = self.act('begin_story')
            elif step == 'piles':
                pile = next((item for item in self.state['piles'] if item['available']), None)
                reply = self.act('investigate', pile=pile['id']) if pile else self.act('begin_trial')
            elif self.state['line_run']:
                reply = self.act('advance_lines', count=len(self.state['line_run']))
            else:
                reply = self.act('next')
            self.navigation_actions += 1
            require(reply['penalty_ms'] == 0, 'navigation charged a penalty')
        raise FidelityMismatch('navigation did not reach a choice or terminal state')

    def check(self, position):
        stage = position.stage
        finished = stage in ('won', 'lost')
        expected_round = position.round - (stage == 'won')
        state = self.state
        require(state['status'] == (stage if finished else 'running'), 'runtime has unexpected status')
        require(state['debate_index'] == expected_round, 'runtime has unexpected debate index')
        require(state['step'] == ('finished' if finished else 'choosing'), 'runtime has unexpected UI step')
        require(tuple(self.game.proven) == position.board, 'runtime board differs from static board')
        require(self.game.solved_debates == set(range(position.round)), 'runtime solved-round set differs from static path')
        require(set(self.game.cards) == set(self.oracle.hand(expected_round)), 'runtime hand differs from static hand')
        require(len(self.game.cards) == len(set(self.game.cards)), 'runtime hand contains duplicates')
        if stage == 'followup':
            question = self.oracle.question(position.round, position.selection)
            pending = self.oracle.publication(position.round, position.selection)
            require(self.game.active_followup is question and state['followup'] is not None, 'runtime chose a different follow-up')
            require(tuple(self.game.pending_facts) == pending, 'runtime pending publication differs from the static path')
            require(
                [option['index'] for option in state['followup']['options']] == list(range(len(question.options))),
                'runtime follow-up options differ from the authored option indices',
            )
        else:
            require(self.game.active_followup is None and not self.game.pending_facts, 'runtime left a pending publication')
            require(state['followup'] is None, 'runtime UI exposes an unexpected follow-up')
        if stage in ('card', 'combo'):
            index, mode = position.selection
            word = self.game.case.debates[position.round].links[index].word
            require(state['selected_word'] == word and state['selected_mode'] == mode, 'runtime selected different word or mode')
        else:
            require(state['selected_word'] is None and state['selected_mode'] is None, 'runtime retained a word or mode')
        require(self.game.combo_card == position.first, 'runtime retained a different first combo card')
        if stage == 'idle':
            links = self.game.case.debates[position.round].links
            controls = [(item['word'], item['agree'] is not None) for item in state['choices']]
            declared = [(link.word, link.agree is not None) for link in links]
            require(controls == declared, 'runtime choice controls differ from the authored links')

    def apply(self, source, move, edge):
        """Apply one valid choice, check raw result/charges, and advance scripted dialogue."""
        before = self.timed(source)
        expected, penalty = before.follow(edge, self.game.case.table.trial.penalty_s * 1000)
        if move.kind == 'followup':
            reply = self.act('followup', option=move.option)
        else:
            index, mode = move.selection
            word = self.game.case.debates[source.round].links[index].word
            card = move.card
            if card is not None:
                title = self.game.case.card_title(card)
                if self.game.case.resolve_card_id(title) == card:
                    card = title
            reply = self.act('pick', word=word, mode=mode, card=card)
        observed = reply['result'] if reply['result'] in CHOICE_RESULTS else 'unrecognized'
        if observed != edge.result:
            raise ResultMismatch(edge.result, observed)
        require(reply['penalty_ms'] == penalty, 'runtime returned an unexpected penalty amount')
        require(self.state['remaining_ms'] == expected.remaining_ms, 'runtime charged an unexpected amount of time')
        target = expected.position
        if target.stage in ('card', 'combo', 'followup', 'lost') or target.round == source.round:
            require(tuple(self.game.proven) == source.board, 'runtime published facts before completing the round')
        self.drain()
        self.check(target)
        require(self.timed(target) == expected, 'runtime has unexpected time or wrong-count after dialogue')
        return target, penalty

    def timed(self, position):
        return TimedPosition(position, self.state['remaining_ms'], self.state['wrong_in_beat'])

    def expire(self, source):
        """Advance the virtual clock to the deadline from a choice point."""
        before = self.timed(source)
        version = self.state['version']
        self.now_ms += before.remaining_ms
        self.state = self.game.snapshot()
        expected = before.expired()
        self.check(expected.position)
        require(self.timed(expected.position) == expected, 'deadline expiry has unexpected time or wrong-count')
        require(self.state['version'] == version + 1, 'deadline expiry did not advance the version once')
        return expected
