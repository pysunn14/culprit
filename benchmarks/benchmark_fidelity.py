"""RQ4 evidence: static witnesses, blocked actions, and projected runtime reachability."""

from collections import Counter, deque
from itertools import pairwise

from benchmark_fidelity_oracle import (
    Edge, FidelityMismatch, Move, Position, ResultMismatch, RuntimeActionError, StaticCase, TimedPosition, require,
)
from benchmark_fidelity_runtime import Player, compact_case, synthetic_case
from benchmark_fixtures import locked_study


def winning_plan(oracle):
    """Construct a full solution using only static proof witnesses and authored options."""
    position = Position()
    plan = []
    while position.stage != 'won':
        start = position
        winners = ((selection, action) for selection, action in oracle.selections(start.round) if action.wins)
        for selection, action in winners:
            witnesses = oracle.proofs(start.round, start.board, selection)
            if witnesses:
                break
        else:
            raise FidelityMismatch(f'no static winning witness for round {start.round}')
        move = Move('select', selection)
        edge = oracle.selected_edge(position, selection, action)
        plan.append((position, move, edge))
        position = edge.target
        for card in witnesses[0]:
            move = Move('card', selection, card)
            edge = next(edge for choice, edge in oracle.edges(position) if choice == move)
            require(not edge.wrong, 'static card witness does not lead to a win')
            plan.append((position, move, edge))
            position = edge.target
        if position.stage == 'followup':
            move, edge = next((move, edge) for move, edge in oracle.edges(position) if not edge.wrong)
            plan.append((position, move, edge))
            position = edge.target
        require(position.round == start.round + 1, 'static witness did not advance the round')
    return tuple(plan)


def replay(case, pack, oracle, plan, *, allow_penalties=False):
    player = Player(case, pack, oracle)
    for source, move, edge in plan:
        target, penalty = player.apply(source, move, edge)
        require(target == edge.target, 'replay witness reached an unexpected terminal state')
        if not allow_penalties:
            require(penalty == 0, 'replaying a zero-penalty witness took a penalty')
    return player


def failure(oracle, reason, prefix, source=None, move=None):
    diagnostic = {
        'reason': str(reason),
        'prefix': [dict(round=state.round, **oracle.describe(action)) for state, action, _ in prefix],
    }
    if source is not None and move is not None:
        diagnostic['edge'] = {'round': source.round, 'stage': source.stage, **oracle.describe(move)}
    return diagnostic


def play_winning_path(case, pack, oracle):
    winning = {
        'pass': False, 'rounds_won': 0, 'total_penalty_ms': 0, 'actions': 0, 'navigation_actions': 0, 'action_errors': 0,
    }
    blocked = {
        'pass': False, 'declared': 0, 'tested': 0, 'attempted': 0, 'results': Counter(), 'modes': Counter(),
        'action_errors': 0, 'false_wins': 0,
    }
    try:
        plan = winning_plan(oracle)
        winning['witness'] = [dict(round=state.round, **oracle.describe(move)) for state, move, _ in plan]
    except FidelityMismatch as exc:
        winning['counterexample'] = failure(oracle, exc, ())
        blocked['counterexample'] = failure(oracle, 'no static winning path to supply replay prefixes', ())
        return winning, blocked

    prefix, source, move = (), None, None
    try:
        player = Player(case, pack, oracle)
        for index, (source, move, edge) in enumerate(plan):
            prefix = plan[:index]
            target, penalty = player.apply(source, move, edge)
            winning['actions'] += 1
            winning['total_penalty_ms'] += penalty
            require(target == edge.target, 'winning witness reached the wrong position')
            winning['rounds_won'] += target.round - source.round
        require(player.state['status'] == 'won', 'winning witness did not finish the case')
        require(player.state['remaining_ms'] == player.state['budget_ms'], 'winning path consumed time')
        winning['navigation_actions'] = player.navigation_actions
        winning['pass'] = True
    except FidelityMismatch as exc:
        winning['action_errors'] += isinstance(exc, RuntimeActionError)
        winning['counterexample'] = failure(oracle, exc, prefix, source, move)

    paths = [
        (plan[:index], source, selected)
        for index, (source, _, _) in enumerate(plan) if source.stage == 'idle'
        for selected, action in oracle.selections(source.round) if not action.wins
    ]
    blocked['declared'] = len(paths)
    for prefix, source, selected in paths:
        move = Move('select', selected)
        try:
            edge = Edge(oracle.blocked_tag(source.round, source.board, selected), source, True)
            player = replay(case, pack, oracle, prefix)
            blocked['attempted'] += 1
            target, _ = player.apply(source, move, edge)
            require(target == source, 'blocked move did not stay in the idle round')
            blocked['tested'] += 1
            blocked['results'][edge.result] += 1
            blocked['modes'][selected[1]] += 1
        except FidelityMismatch as exc:
            blocked['action_errors'] += isinstance(exc, RuntimeActionError)
            blocked['false_wins'] += isinstance(exc, ResultMismatch) and exc.observed in ('break', 'agree', 'zero_break')
            blocked.setdefault('counterexample', failure(oracle, exc, prefix, source, move))
    blocked['pass'] = blocked['tested'] == blocked['declared']
    return winning, blocked


def exhaust_budget(case, pack, oracle):
    source = Position()
    wrong = next(((move, edge) for move, edge in oracle.edges(source) if edge.wrong), None)
    require(wrong and case.table.trial.penalty_s, 'fixture needs a penalized selection for threshold replay')
    player = Player(case, pack, oracle)
    move, edge = wrong
    charges = []
    while player.state['remaining_ms']:
        target, penalty = player.apply(source, move, edge)
        charges.append(penalty)
        require(penalty > 0, 'repeated wrong choice did not spend time')
    require(target.stage == 'lost', 'zero budget did not enter terminal loss')
    version = player.state['version']
    try:
        player.act('next')
    except FidelityMismatch as exc:
        require(str(exc.__cause__) == 'time_up', 'terminal loss rejected an action for a different reason')
    else:
        raise FidelityMismatch('terminal loss accepted a further action')
    require(player.game.snapshot()['version'] == version, 'rejected terminal action changed the version')
    return {
        'lost': True, 'actions': len(charges), 'penalties_ms': charges,
        'remaining_ms': player.state['remaining_ms'],
        'penalty_cap_reached': any(a == b for a, b in pairwise(charges)),
        'further_action_rejected': True,
    }


def explore(case, pack, oracle):
    """BFS over choice points and exact fixed-clock penalty states, replaying shortest witnesses."""
    penalty_unit = case.table.trial.penalty_s * 1000
    require(penalty_unit > 0, 'timed BFS needs a positive penalty to bound the wrong count')
    start = TimedPosition(Position(), case.table.trial.time_budget_s * 1000)
    prefixes = {start: ()}
    queue = deque([start])
    results = Counter()
    results_by_stage = {}
    examined = set()
    verified = set()
    penalty_losses = Counter()
    deadline_sources = Counter()
    tested = 0
    attempted = 0
    counterexample = None
    while queue:
        timed = queue.popleft()
        source = timed.position
        prefix = prefixes[timed]
        if source.stage in ('won', 'lost'):
            continue
        try:
            for move, edge in oracle.edges(source):
                attempted += 1
                logical_edge = source, move
                examined.add(logical_edge)
                expected, charge = timed.follow(edge, penalty_unit)
                try:
                    player = replay(case, pack, oracle, prefix, allow_penalties=True)
                    require(player.timed(source) == timed, 'runtime replay did not recreate the budget-bearing source')
                    target, penalty = player.apply(source, move, edge)
                    require(penalty == charge and player.timed(target) == expected, 'runtime differs from timed transition model')
                except FidelityMismatch as exc:
                    counterexample = counterexample or failure(oracle, exc, prefix, source, move)
                    continue
                tested += 1
                if logical_edge not in verified:
                    verified.add(logical_edge)
                    results[edge.result] += 1
                    results_by_stage.setdefault(source.stage, Counter())[edge.result] += 1
                if target.stage == 'lost':
                    penalty_losses[source.round, source.stage] += 1
                if expected not in prefixes:
                    prefixes[expected] = (*prefix, (source, move, edge))
                    queue.append(expected)
            player = replay(case, pack, oracle, prefix, allow_penalties=True)
            require(player.timed(source) == timed, 'deadline replay did not recreate the budget-bearing source')
            expired = player.expire(source)
            require(expired == timed.expired(), 'deadline differs from timed transition model')
            deadline_sources[source.round, source.stage] += 1
            prefixes.setdefault(expired, ())
        except FidelityMismatch as exc:
            counterexample = counterexample or failure(oracle, exc, prefix)
    threshold = None
    try:
        threshold = exhaust_budget(case, pack, oracle)
    except FidelityMismatch as exc:
        counterexample = counterexample or failure(oracle, exc, ())
    logical = {state.position for state in prefixes if state.position.stage != 'lost'}
    stages = Counter(position.stage for position in logical)
    timed_stages = Counter(state.position.stage for state in prefixes)
    passed = counterexample is None and stages['won'] > 0 and threshold is not None
    result = {
        'pass': passed, 'states': len(logical), 'edges_attempted': len(examined), 'edges_tested': len(verified),
        'terminal_wins': stages['won'], 'state_counts': dict(stages), 'results': dict(results),
        'results_by_stage': {stage: dict(counts) for stage, counts in results_by_stage.items()},
        'timed_states': len(prefixes), 'timed_state_counts': dict(timed_stages),
        'timed_choice_edges_attempted': attempted, 'timed_choice_edges_tested': tested,
        'penalty_loss_edges': sum(penalty_losses.values()), 'deadline_edges_tested': sum(deadline_sources.values()),
        'loss_edges_by_source': [
            {'round': round_index, 'stage': stage, 'penalty': penalty_losses[round_index, stage],
             'deadline': deadline_sources[round_index, stage]}
            for round_index, stage in sorted(penalty_losses.keys() | deadline_sources.keys())
        ],
        'threshold': threshold,
    }
    if counterexample is not None:
        result['counterexample'] = counterexample
    return result


def run_rq4(fixtures, chapters, pack, *, progress):
    """Run RQ4 on eligible cases. Only labels and proof ordinals may leave the benchmark."""
    runtime_cases = {
        fixture.name: synthetic_case(fixture.data)
        for fixture in fixtures if fixture.name == 'locked_study' or (
            fixture.category == 'eval_positive' and fixture.expected_pass
        )
    }
    for name in ('Case_B', 'Case_D'):
        if name not in chapters:
            continue
        case, player_id, speaker_ids = chapters[name]
        require(player_id == pack.table_setting.player, 'chapter player differs from runtime pack player')
        runtime_cases[name] = case, pack, StaticCase(case, case, speaker_ids)

    wins = {}
    blocks = {}
    for name, (case, case_pack, oracle) in runtime_cases.items():
        progress(f'RQ4 Levels 1–2 {name}')
        wins[name], blocks[name] = play_winning_path(case, case_pack, oracle)
    outcomes = Counter()
    for blocked in blocks.values():
        outcomes.update(blocked['results'])
        blocked['results'] = dict(blocked['results'])
        blocked['modes'] = dict(blocked['modes'])

    differential = {'locked_study': synthetic_case(locked_study()), 'compact': compact_case()}
    explored = {}
    for name, (case, case_pack, oracle) in differential.items():
        progress(f'RQ4 Level 3 {name}')
        explored[name] = explore(case, case_pack, oracle)
    required_results = {'agree', 'backed', 'combo_shift', 'lack', 'wrong_card', 'wrong_followup', 'zero_break'}
    compact_coverage = required_results <= explored['compact']['results'].keys() and (
        explored['compact']['results_by_stage'].get('combo', {}).get('wrong_card', 0) > 0
    )
    return {
        'pass': all(item['pass'] for level in (wins, blocks, explored) for item in level.values()) and compact_coverage,
        'level1': {
            'pass': all(item['pass'] for item in wins.values()),
            'passed_cases': sum(item['pass'] for item in wins.values()),
            'action_errors': sum(item['action_errors'] for item in wins.values()),
            'cases': len(wins), 'per_case': wins,
        },
        'level2': {
            'pass': all(item['pass'] for item in blocks.values()),
            'tested': sum(item['tested'] for item in blocks.values()),
            'declared': sum(item['declared'] for item in blocks.values()),
            'action_errors': sum(item['action_errors'] for item in blocks.values()),
            'false_wins': sum(item['false_wins'] for item in blocks.values()),
            'scope': 'every declared blocked mode at each idle position on the level-1 witness paths',
            'results': dict(outcomes), 'per_case': blocks,
        },
        'level3': {
            'pass': all(item['pass'] for item in explored.values()) and compact_coverage,
            'model': 'round, board, choice substate, remaining time, wrong count; scripted presentation advances automatically',
            'clock': 'fixed during choices; discrete deadline edge tested from each reachable live budget state',
            'moves': 'all available word modes and held cards; ordered combo steps exclude resubmitting the first card',
            'compact_required_branch_coverage': compact_coverage,
            'states': sum(item['states'] for item in explored.values()),
            'edges_tested': sum(item['edges_tested'] for item in explored.values()),
            'timed_states': sum(item['timed_states'] for item in explored.values()),
            'timed_choice_edges_tested': sum(item['timed_choice_edges_tested'] for item in explored.values()),
            'deadline_edges_tested': sum(item['deadline_edges_tested'] for item in explored.values()),
            'penalty_loss_edges': sum(item['penalty_loss_edges'] for item in explored.values()),
            'per_case': explored,
        },
    }
