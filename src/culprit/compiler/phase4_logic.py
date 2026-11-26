"""Phase 4 설계도 계약과 컴파일 진단."""

import re
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from clingo import ast, parse_term

from culprit.board import PASSABLE
from culprit.pack import load_pack
from culprit.story import lint
from culprit.story.case import resolve_card_reference
from culprit.story.lint_input import _card_availability, _uses_rfc002

from .case_v2_checks import INFERENCE, TIME_24H_RE
from .phase4_contracts import (
    CARD_ID, CARD_REF, COMPILE_INSTRUCTIONS, INTRO_IDS, SCHEMA_TYPES, TIME, ZERO_PATTERNS,
    blueprint_contract, compile_contract, schema_failures,
)
from .pipeline_support import check_case
from .skeleton import load_shape

GLOSS_MARKERS = re.compile(r"\b(?:exposes|requires)\s*:|\bcommon\s*=", re.IGNORECASE)
BOARD_META = re.compile(r"말\s*판|칸\s*에서|역할\s*카드|플레이\s*한다|보드\s*게임")
SOLVER_COPY = re.compile(
    r"쓰러진\s*주인(?:님)?과\s*(?:직접\s*)?접촉한\s*(?:사람|인물)은\s*(?:단\s*)?한\s*(?:명|사람)"
    r"|(?:외부\s*침입|사고|살인|범행|탈출|무죄)\s*(?:가설|모델)|(?:탈출|가능한)\s*세계"
    r"|(?:정답|판정|솔버|증명|추론)\s*조건|(?:사건|논리)\s*전제|(?:ground\s*atom|\bASP\b)",
    re.IGNORECASE,
)
CASE_PROTOCOL = re.compile(
    r"(?:^|_)(?:seal(?:ed|ing)?|relock(?:ed|ing)?|mat|habit|routine|protocol|sensor|timer|"
    r"device_behavior|expected|expectation)(?:_|$)"
)
BOARD_PREDICATES = {
    "board_connection", "board_disconnected", "board_key", "board_only_route", "board_opening",
    "board_passable", "board_requires_key",
}
TOPOLOGY_TERMS = set(
    "accessible adjacent connects connected connection disconnected direct door entrance exit from has leads "
    "link neighbor neighbours no only opening passage passable path route stairs through to vent via visible window".split()
)
KEY_TERMS = set("get has key keyed locked need needed needs require required requires with".split())
TIME_TERM = re.compile(r"(?<=[,(])(?:[01]\d|2[0-3])[0-5]\d(?=[,)])")
INVESTIGATION_COPY = re.compile(r"수사\s*중")


def chronicle_failures(entries, card_texts):
    failures = []
    times = []
    observations = {"".join(text.strip().rstrip(".!?").split()) for text in card_texts}
    for index, entry in enumerate(entries):
        if re.fullmatch(TIME["pattern"], entry["time"]):
            times.append(entry["time"])
        elif entry.get("source") != "debate":
            failures.append(f"chronicle[{index}].time: 실제 사건 시각 HH:MM 필요")
        if INVESTIGATION_COPY.search(entry["time"]):
            failures.append(f"chronicle[{index}].time: 수사 시점 표제는 쓸 수 없음")
        summary = entry["summary"].strip()
        if INVESTIGATION_COPY.search(summary) or "".join(summary.rstrip(".!?").split()) in observations:
            failures.append(f"chronicle[{index}]: 수사 시점 표제나 관찰 카드 복사 없이 실제 사건을 기록해야 함")
    if times != sorted(times):
        failures.append("chronicle: 실제 사건 시각 HH:MM의 오름차순 필요")
    return failures


def intro_exposure_failures(counts):
    failures = []
    if counts["b0"]:
        failures.append("E003 b0.exposes: 테이블 도입에는 포석을 둘 수 없음 (0개 필요)")
    for source in INTRO_IDS[1:]:
        if counts[source] > 2:
            failures.append(f"E003 {source}.exposes: 도입 장면당 포석 최대 2개 (현재 {counts[source]}개)")
    total = sum(counts[source] for source in INTRO_IDS)
    if total > 4:
        failures.append(f"E003 briefing.exposes: 도입 전체 포석 최대 4개 (현재 {total}개)")
    return failures


def check_blueprint(blueprint, schema, *, require_zero_evidence=False, require_agree=False):
    failures = schema_failures(blueprint, schema, "blueprint")
    if failures:
        return failures
    cards = blueprint["cards_plan"]
    titles = {card["title"] for card in cards}
    ids = {card["id"] for card in cards}
    rooms = {card["room"] for card in cards}
    roles = {card["role"] for card in cards}
    if len(titles) != len(cards):
        failures.append("cards_plan: 카드 제목은 고유해야 함")
    if len(ids) != len(cards):
        failures.append("cards_plan: 카드 ID는 고유해야 함")
    if not 4 <= len(rooms) <= 6:
        failures.append(f"cards_plan: 말판 방 4–6곳 필요 (현재 {len(rooms)}곳)")
    if "negative" not in roles or not roles & {"trick", "meta"}:
        failures.append("cards_plan: negative와 trick 또는 meta 역할 모두 필요")
    card_fields = schema["properties"]["cards_plan"]["items"]["properties"]
    room_ids = set(card_fields["room"]["enum"])
    person_ids = set(card_fields["speaker"]["anyOf"][0]["enum"])
    for index, card in enumerate(cards):
        path, kind = f"cards_plan[{index}]", card["kind"]
        if kind in ("place", "person") and card["subject"] not in (room_ids if kind == "place" else person_ids):
            failures.append(f"{path}.subject: {kind} 종류에 해당하는 팩 ID 필요")
        if INFERENCE.search(card["observation_summary"]):
            failures.append(f"{path}.observation_summary: 직접 관찰만 기록해야 함")
    for index, premise in enumerate(blueprint["premises_plan"]):
        source = premise["source"]
        if source.startswith("card:") and source.removeprefix("card:") not in ids:
            failures.append(f"premises_plan[{index}].source: 설계도에 있는 카드 ID 필요 ({source!r})")
        if not valid_gloss(premise["gloss"]):
            failures.append(f"premises_plan[{index}].gloss: 작성 메모 없이 자연스러운 한국어 한 줄 필요")
    failures.extend(intro_exposure_failures(Counter(premise["source"] for premise in blueprint["premises_plan"])))
    rounds = blueprint["rounds_plan"]
    speakers = {round_plan["speaker"] for round_plan in rounds}
    patterns = {round_plan["pattern"] for round_plan in rounds}
    non_agree = [round_plan for round_plan in rounds if not round_plan["pattern"].startswith("agree_")]
    has_agree = len(non_agree) < len(rounds)
    if len(speakers) != len(rounds):
        failures.append("rounds_plan: 대표 화자는 라운드마다 달라야 함")
    if not patterns & {"combo_joint", "combo_shift"}:
        failures.append("rounds_plan: 콤보 라운드 최소 하나 필요")
    if not any(round_plan["has_followup"] for round_plan in rounds):
        failures.append("rounds_plan: 후속 질문 최소 하나 필요")
    if require_zero_evidence and not patterns & ZERO_PATTERNS:
        failures.append("rounds_plan: zero_perjury 반박 정답 최소 하나 필요")
    if require_agree and not has_agree:
        failures.append("rounds_plan: agree_* 동의 정답 최소 하나 필요")
    for index, round_plan in enumerate(rounds):
        path = f"rounds_plan[{index}]"
        dual_count, words = round_plan["dual_button_count"], round_plan["red_words_plan"]
        if round_plan["pattern"] in ZERO_PATTERNS and not round_plan["has_followup"]:
            failures.append(f"E008 {path}: 증거 없는 정답에는 목격자를 확인하는 후속 질문 필요")
        if dual_count == 1 or round_plan["pattern"].startswith("agree_") and dual_count < 2:
            failures.append(f"E009 {path}: 동의 버튼은 라운드에 0개 또는 2개 이상이어야 함 (동의 정답에는 최소 2개)")
        if len(set(words)) != len(words) or dual_count > len(words):
            failures.append(f"{path}: 빨간 단어는 고유하며 양 버튼 단어 수는 기존 단어 수 이하여야 함")
    if has_agree and non_agree and not any(round_plan["dual_button_count"] >= 2 for round_plan in non_agree):
        failures.append("W001 rounds_plan: 동의가 정답이 아닌 라운드 중에도 양 버튼 단어 2개 이상 필요")
    failures.extend(chronicle_failures(blueprint["chronicle_plan"], (card["observation_summary"] for card in cards)))
    return failures


def round_winners(debate):
    winners = []
    for link in debate.get("links", ()):
        for action, expect, prefix in ((link, "break", ""), (link.get("agree"), "agree", "agree_")):
            if action is None or action.get("expect") != expect:
                continue
            if action.get("zero_evidence") or action.get("zero_evidence_mode") is not None:
                if prefix or not action.get("zero_evidence") or action.get("zero_evidence_mode") != "perjury":
                    continue
                pattern = "zero_perjury"
            elif combo := action.get("combo"):
                pattern = f"combo_{combo['mode']}"
            else:
                pattern = "card"
            winners.append((prefix + pattern, link))
    return winners


def action_requirement_failures(case, *, require_zero_evidence=False, require_agree=False):
    patterns = {pattern for debate in case.get("debates", ()) for pattern, _ in round_winners(debate)}
    failures = []
    if require_zero_evidence and not patterns & ZERO_PATTERNS:
        failures.append("zero_perjury 반박 정답 최소 하나 필요")
    if require_agree and not any(pattern.startswith("agree_") for pattern in patterns):
        failures.append("agree_* 동의 정답 최소 하나 필요")
    return failures


def normalize_to_card_ids(case):
    """Move legacy title keys and their references to stable card IDs."""
    normalized = deepcopy(case)
    cards = normalized["cards"]
    titles = {key: card.get("title") or key for key, card in cards.items()}
    assigned = {key: key for key in cards if re.fullmatch(CARD_ID["pattern"], key)}
    used = set(assigned)
    number = 1
    for key in cards:
        if key in assigned:
            continue
        while f"c{number}" in used:
            number += 1
        assigned[key] = f"c{number}"
        number += 1

    def card_id(ref):
        return assigned.get(resolve_card_reference(ref, titles), ref)

    def card_ref(ref):
        if isinstance(ref, str) and ref.startswith("card:"):
            return "card:" + card_id(ref.removeprefix("card:"))
        return ref

    def exposure_refs(container):
        for field in ("exposes_by_role", "exposes_by_slot"):
            if isinstance(mapping := container.get(field), dict):
                remapped = {}
                for ref, atoms in mapping.items():
                    new_ref = card_ref(ref)
                    if new_ref in remapped and isinstance(atoms, list) and isinstance(remapped[new_ref], list):
                        remapped[new_ref].extend(atom for atom in atoms if atom not in remapped[new_ref])
                    else:
                        remapped[new_ref] = atoms
                container[field] = remapped
        roles = container.get("roles")
        if isinstance(roles, dict):
            for key, role in roles.items():
                if isinstance(role, str):
                    roles[key] = card_ref(role)
                elif isinstance(role, dict) and "role" in role:
                    role["role"] = card_ref(role["role"])
        elif isinstance(roles, list):
            for role in roles:
                if isinstance(role, dict) and "role" in role:
                    role["role"] = card_ref(role["role"])

    normalized["cards"] = {assigned[key]: {**card, "title": titles[key]} for key, card in cards.items()}
    exposure_refs(normalized)
    for entry in normalized.get("chronicle", []):
        if isinstance(entry.get("after_card"), str):
            entry["after_card"] = card_id(entry["after_card"])
    for scene in normalized.get("scenes", []):
        exposure_refs(scene)
        if "reveals" in scene:
            scene["reveals"] = [card_id(ref) for ref in scene["reveals"]]
        if scene.get("line_refs") is not None:
            scene["line_refs"] = [[card_ref(ref) for ref in refs] for refs in scene["line_refs"]]
        for field in ("introduce", "known", "forbidden"):
            if field in scene:
                scene[field] = [card_ref(ref) for ref in scene[field]]
    for debate in normalized.get("debates", []):
        for link in debate.get("links", []):
            for action in (link, link.get("agree")):
                combo = (action or {}).get("combo") or {}
                if isinstance(shifts := combo.get("shift_by_card"), dict):
                    converted = {card_id(ref): lines for ref, lines in shifts.items()}
                    if len(converted) != len(shifts):
                        raise ValueError(f"{link['word']!r}: combo.shift_by_card의 카드 참조 중복")
                    combo["shift_by_card"] = converted
    return normalized


def normalize_blueprint_card_ids(blueprint, cards):
    normalized = deepcopy(blueprint)
    legacy = any("id" not in card for card in normalized["cards_plan"])
    if not legacy:
        return normalized
    titles = {key: card.get("title") or key for key, card in cards.items()}
    for card in normalized["cards_plan"]:
        if "id" not in card:
            if (key := resolve_card_reference(card["title"], titles)) is None:
                raise ValueError(f"설계도에 대응하는 사건 카드가 없음 {card['title']!r}")
            card["id"] = key
    for premise in normalized["premises_plan"]:
        source = premise["source"]
        if source.startswith("card:"):
            ref = source.removeprefix("card:")
            if (key := resolve_card_reference(ref, titles)) is not None:
                premise["source"] = f"card:{key}"
    # Legacy plans sometimes stored machine notes or the exposure-free table intro as a premise.
    normalized["premises_plan"] = [premise for premise in normalized["premises_plan"]
                                   if premise["source"] != "b0" and valid_gloss(premise["gloss"])]
    return normalized


def _topology_fact(atom, board):
    """Recognize map relation atoms, including compact nullary names such as room_a_room_b_only."""
    head, _, args = atom.partition("(")
    predicate = head.lstrip("-")
    if board is None:
        return predicate in BOARD_PREDICATES
    room_ids = {room.id for room in board.rooms}
    opening_ids = {entry.id for entry in board.openings}
    key_ids = {entry.key for entry in board.openings if entry.key}
    landmark_ids = room_ids | opening_ids | key_ids
    if predicate in BOARD_PREDICATES:
        names = set(re.findall(r"\b[A-Za-z0-9_]+\b", args))
        constants = {name for name in names if not (name[0].isupper() or name.startswith("_"))}
        if not names or constants - landmark_ids - {entry.kind.value for entry in board.openings}:
            return False
        if names != constants:
            return True
        rooms = constants & room_ids
        connected = any(set(entry.rooms) <= rooms for entry in board.openings)
        if predicate == "board_disconnected":
            return len(rooms) == 2 and not connected
        if predicate == "board_only_route":
            return len(rooms) >= 2
        return connected or bool(constants & (opening_ids | key_ids))

    words = "_".join(re.findall(r"[a-z0-9_]+", atom))
    landmarks = "|".join(map(re.escape, sorted(landmark_ids, key=lambda name: (-len(name), name))))
    names = re.findall(rf"(?<![a-z0-9])(?:{landmarks})(?![a-z0-9])", words)
    rooms = set(names) & room_ids
    openings = [entry for entry in board.openings if entry.id in names or set(entry.rooms) <= rooms]
    terms = set(re.sub(rf"(?<![a-z0-9])(?:{landmarks})(?![a-z0-9])", "", words).split("_")) - {""}
    if terms & KEY_TERMS and terms <= TOPOLOGY_TERMS | KEY_TERMS:
        return any(entry.key and (entry.key in names or entry in openings or rooms & set(entry.rooms))
                   for entry in board.openings)
    if not terms or not terms <= TOPOLOGY_TERMS:
        return False
    if "only" in terms and len(rooms) == 2:
        return any(
            {other for entry in board.openings if entry.kind in PASSABLE and room in entry.rooms
             for other in entry.rooms if other != room} == rooms - {room}
            for room in rooms
        ) or bool(openings)
    return len(rooms) >= 2 or any(entry.id in names for entry in openings)


def _gloss_key(gloss):
    return re.sub(r"\s+", "", gloss.strip().rstrip(".!?。"))


def valid_gloss(gloss):
    return (isinstance(gloss, str) and bool(re.search(r"[가-힣]", gloss))
            and not GLOSS_MARKERS.search(gloss) and gloss.splitlines() == [gloss])


def _exposure_failures(case, blueprint, exposed, board, intro_slots):
    failures = []
    intro_by_role = dict(zip(intro_slots, INTRO_IDS))
    counts = Counter()
    for source, atoms in exposed.items():
        if source in INTRO_IDS:
            counts[source] += len(atoms)
        slot = intro_by_role.get(case["roles"].get(source, {}).get("role"))
        if slot and slot != source:
            counts[slot] += len(atoms)
    failures.extend(intro_exposure_failures(counts))

    glosses = case["premise_glosses"]
    premises = blueprint["premises_plan"] if blueprint is not None else ()
    planned_glosses = Counter((premise["source"], _gloss_key(premise["gloss"])) for premise in premises)
    exposed_glosses = Counter(
        (source, _gloss_key(glosses.get(atom, ""))) for source, atoms in exposed.items() for atom in set(atoms)
    )
    for (source, gloss), missing in (planned_glosses - exposed_glosses).items():
        description = next(premise["gloss"] for premise in premises
                           if premise["source"] == source and _gloss_key(premise["gloss"]) == gloss)
        failures.append(f"E003 {source}: 설계도 포석 {description!r} {missing}개를 exposes에 배치해야 함 "
                        "(common=true로 생략할 수 없음)")

    for source, atoms in exposed.items():
        for atom in atoms:
            if _topology_fact(lint._normalize_atom(atom), board):
                failures.append(f"E003 {source}: {atom!r}는 이미 보이는 board_connections 정보라 exposes에 둘 수 없음")
            if atom not in glosses:
                failures.append(f"E003 {source}: 포석 {atom!r}의 premise_glosses 필요")
    for atom, gloss in glosses.items():
        if not valid_gloss(gloss):
            failures.append(f"E003 premise_glosses[{atom!r}]: 작성 메모 없이 자연스러운 한국어 한 줄 필요")
    return failures


class _RuleAtoms(ast.Transformer):
    def __init__(self):
        self.atoms = set()

    def visit_SymbolicAtom(self, atom):
        self.atoms.add(str(atom.symbol))
        return atom


def _common_rule_failures(case, exposed, board, person_ids):
    failures = []
    exposed_atoms = {lint._normalize_atom(atom) for atoms in exposed.values() for atom in atoms}
    case_facts = set(exposed_atoms)
    for asp in [case["open"], *(card["asp"] for card in case["cards"].values())]:
        case_facts.update(lint._normalize_atom(stmt) for stmt, fact in lint._classify_asp_statements(asp, parse=False) if fact)
    case_facts = {atom for atom in case_facts if not _topology_fact(atom, board)}
    case_identifiers = set(case["table"]["participants"]) | set(person_ids)
    if board is not None:
        case_identifiers.update(room.id for room in board.rooms)

    if not any(not rule["common"] and rule["requires"] for rule in case["rules"].values()):
        failures.append("E003 rules: requires를 선언한 common=false 사건 규칙이 최소 하나 필요")
    for name, rule in case["rules"].items():
        path = f"rules[{name!r}]"
        if not rule["common"]:
            if not rule["requires"]:
                failures.append(f"E003 {path}: common=false 규칙에는 requires가 필요함")
            for atom in rule["requires"]:
                if lint._normalize_atom(atom) not in exposed_atoms:
                    failures.append(f"E003 {path}: requires 포석 {atom!r}를 exposes에 배치해야 함")
            continue
        if rule["requires"]:
            failures.append(f"E003 {path}: 사건 포석을 requires에 둔 규칙에는 common=false 필요")
        # A reusable rule can use the same predicate with variables, but cannot rely on a case's named fact.
        asp = rule["asp"]
        visitor = _RuleAtoms()
        ast.parse_string(asp, visitor.visit)
        non_map_atoms = {atom for atom in visitor.atoms if not _topology_fact(atom, board)}
        ground_facts = {lint._normalize_atom(stmt) for stmt, fact in lint._classify_asp_statements(asp, parse=False) if fact}
        concrete_atoms = any(
            case_identifiers.intersection(re.findall(r"\b[a-z][a-z0-9_]*\b", atom.partition("(")[2]))
            or TIME_TERM.search(atom)
            for atom in non_map_atoms
        )
        protocols = any(CASE_PROTOCOL.search(identifier) for identifier in
                        {name, *(atom.partition("(")[0].lstrip("-") for atom in non_map_atoms)})
        false_topology = any(atom.partition("(")[0].lstrip("-") in BOARD_PREDICATES for atom in non_map_atoms)
        if non_map_atoms & (case_facts | ground_facts) or concrete_atoms or protocols or false_topology:
            failures.append(f"E003 {path}: 사건 특수 규칙에는 common=false와 공개 포석 requires가 필요함")
    return failures


def _blueprint_alignment_failures(case, blueprint, *, allow_card_title_edits):
    """ASP 검증과 별개로, 컴파일된 사건이 검증한 설계도를 구현하는지 확인한다."""
    failures = []
    for field in ("title", "scenario_art"):
        if case[field] != blueprint[field]:
            failures.append(f"{field}: 설계도의 {blueprint[field]!r} 필요")
    participants = case["table"]["participants"]
    if participants.get(blueprint["culprit_id"]) != "murderer":
        failures.append(f"table.participants: 설계도의 범인 {blueprint['culprit_id']!r} 필요")
    cards = case["cards"]
    planned_cards = {card["id"]: card for card in blueprint["cards_plan"]}
    if cards.keys() != planned_cards.keys():
        failures.append(f"cards: 설계도 카드 누락 {sorted(planned_cards.keys() - cards.keys())}, "
                        f"여분 {sorted(cards.keys() - planned_cards.keys())}")
    fields = ("room", "kind", "role") if allow_card_title_edits else ("title", "room", "kind", "role")
    for card_id in sorted(cards.keys() & planned_cards.keys()):
        planned = planned_cards[card_id]
        for field in fields:
            if cards[card_id].get(field) != planned[field]:
                failures.append(f"cards[{card_id!r}].{field}: 설계도의 {planned[field]!r} 필요")

    for index, (debate, planned) in enumerate(zip(case["debates"], blueprint["rounds_plan"], strict=True)):
        path = f"debates[{index}]"
        if debate["speaker"] != planned["speaker"]:
            failures.append(f"{path}.speaker: 설계도의 대표 화자 {planned['speaker']!r} 필요")
        winners = round_winners(debate)
        actual = [pattern for pattern, _ in winners]
        if actual != [planned["pattern"]]:
            failures.append(f"{path}: 설계도의 정답 패턴 {planned['pattern']!r} 필요 (현재 {actual})")
        dual_count = sum(link.get("agree") is not None for link in debate["links"])
        if dual_count != planned["dual_button_count"]:
            failures.append(f"{path}: 설계도의 양 버튼 단어 {planned['dual_button_count']}개 필요 (현재 {dual_count})")
        if len(winners) == 1 and bool(debate.get("followup") or winners[0][1].get("followup")) != planned["has_followup"]:
            failures.append(f"{path}: 설계도의 has_followup={planned['has_followup']} 필요")
    return failures


def check_compile(case, blueprint, *, board=None, intro_slots=(), person_ids=(), allow_card_title_edits=False):
    """Check compiled metadata, with optional comparisons to the blueprint."""
    failures = []
    if blueprint is not None:
        failures.extend(_blueprint_alignment_failures(case, blueprint, allow_card_title_edits=allow_card_title_edits))
    participants = case["table"]["participants"]
    if lint._detect_guilty_atom(case["core"], participants) is None:
        culprit = next((name for name, role in participants.items() if role == "murderer"), "인물ID")
        failures.append(f"E000 core: 탈출 가설을 판정할 진범 원자 culprit({culprit}) 또는 cause(murder({culprit})) 필요")
    cards = case["cards"]
    for index, debate in enumerate(case["debates"]):
        path = f"debates[{index}]"
        for link_index, link in enumerate(debate["links"]):
            if match := TIME_24H_RE.search(link["line"]):
                failures.append(f"{path}.links[{link_index}].line: 24시간제 표기 {match[0]!r}를 자연스러운 말로 바꿔야 함")

    for index, paragraph in enumerate(case["briefing"]):
        if index == 0 and (match := SOLVER_COPY.search(paragraph)):
            failures.append(f"briefing[0] (b0): 테이블 도입에 판정 조건 {match[0]!r}를 쓸 수 없음")
        if index > 0 and (match := BOARD_META.search(paragraph)):
            failures.append(f"briefing[{index}] (b{index}): 사건 속 문단에 말판 표현 {match[0]!r}를 쓸 수 없음")
    for source, slot in zip(INTRO_IDS, intro_slots):
        if case["roles"].get(source, {}).get("role") != slot:
            failures.append(f"roles[{source!r}].role: 도입 문단은 {slot!r} 장면에 배치해야 함")
    exposed = {key: role.get("exposes", []) for key, role in case["roles"].items()}
    for source, atoms in case["exposes_by_role"].items():
        if not (re.fullmatch(CARD_REF["pattern"], source) and source.removeprefix("card:") in cards):
            failures.append(f"E003 {source}: exposes_by_role에는 존재하는 카드만 허용")
        else:
            exposed[source] = atoms
    failures.extend(_exposure_failures(case, blueprint, exposed, board, intro_slots))
    failures.extend(_common_rule_failures(case, exposed, board, person_ids))

    failures.extend(chronicle_failures(case["chronicle"], (card["text"] for card in cards.values())))
    for index, entry in enumerate(case["chronicle"]):
        card, debate = entry.get("after_card"), entry.get("after_debate")
        if (entry["source"] == "card" or card is not None) and card not in cards:
            failures.append(f"chronicle[{index}].after_card: 사건 카드 ID 필요")
        if (entry["source"] == "debate" and debate is None) or (
            debate is not None and debate >= len(case["debates"])
        ):
            failures.append(f"chronicle[{index}].after_debate: 사건 내 토론 번호 필요")
    return list(dict.fromkeys(failures))


TIERS = {
    "E000": 1, "E008": 1, "E009": 1, "E010": 1, "E012": 1, "E005": 2, "E006": 2,
    "E001": 3, "E004": 3, "E007": 3, "E011": 3,
}
SCHEMA_PREFIXES = ("schema ", "parse ", "사건 형식 또는 ASP 오류:", "사건 전체가 모순", "StoryCase.validate_pack:")
ASP_PARSE_ERRORS = {"syntax error", "parsing failed"}
ASP_ERROR_PREFIX = "사건 형식 또는 ASP 오류: "
CLINGO_DECODE_PREFIX = "'utf-8' codec can't decode "
CLINGO_DECODE_DETAIL = "Clingo가 잘못된 UTF-8 구문 토큰을 반환함"
LOGIC_FINDING = re.compile(
    r"^토론 \d+(?: '.*?'(?:\.agree)?)?: .*(?:엔진 판정|정답 행동이|동의가 증명되지 않음|깨지지 않음|"
    r"반론이 함께 성립|깨지는 고리|block이 backed/lack|반론 유형|반론 문구가 평서형)"
    r"|^토론 \d+(?: '.*?'(?:\.agree)?)?: 정답 카드가 \d+장"
    r"|^읽어 넣기 .*: (?:켜면 사건이 모순|토론 .* 판정이 바뀜)"
    r"|^진상 .* 증거로 정해지지 않음|^debates(?:\[.*?\])?(?:\.|:)"
    r"|^(?:rules|readings|truth|table\.participants|title|scenario_art): "
    r"|^roles\[.*?\]\.role: "
    r"|^cards(?:\[.*?\])?\.(?:art|form|from_debate|kind|role|room|speaker|subject|text): "
    r"|^cards(?:\[.*?\])?(?:\.(?:title|form|room|kind|role))?: .*설계도"
)
T4_REPLACEMENT_LOCATIONS = {
    "readings": re.compile(r"^읽어 넣기 .+: "),
    "chronicle": re.compile(r"^chronicle(?:\[\d+\](?:\.\w+)?)?: "),
    "briefing": re.compile(r"^briefing(?:\[\d+\](?: \(b\d+\))?)?: |^재판 전 사건 경위\(briefing\)가 없음$"),
}
WORLD_EXAMPLES = 12


def debate_dead_fact(failure):
    return failure.startswith("E002 debates[")


def diagnostic_tier(failure, *, compile_dead_facts=False):
    if failure.startswith("StoryCase.validate_pack: card ") and " map_pin " in failure:
        return 4
    if failure.startswith(SCHEMA_PREFIXES) or LOGIC_FINDING.search(failure):
        return 1
    if (failure.startswith("시간·위치 세계(")
            or failure.startswith("E003 debates[") and "카드 없는 정답의 확정 사실 " in failure
            or compile_dead_facts and debate_dead_fact(failure)):
        return 3
    return TIERS.get(failure.split(" ", 1)[0], 4)


def t4_replacement_fields(active_failures):
    failures = [failure for failure in active_failures if diagnostic_tier(failure) == 4]
    return [field for field, location in T4_REPLACEMENT_LOCATIONS.items()
            if any(location.match(failure) for failure in failures)]


@dataclass(frozen=True)
class Diagnostics:
    failures: list[str]
    solver_checked: bool = False
    compile_dead_facts: bool = False

    def _tier(self, failure):
        return diagnostic_tier(failure, compile_dead_facts=self.compile_dead_facts)

    @property
    def tier(self):
        return min(map(self._tier, self.failures), default=0)

    @property
    def score(self):
        return (5 - self.tier, len(self.failures)) if self.failures else (0, 0)

    @property
    def repair_score(self):
        return (not self.solver_checked, *self.score)

    @property
    def active(self):
        tier = self.tier
        return [failure for failure in self.failures if self._tier(failure) == tier]


def _asp_blocks(case):
    for field in ("core", "open"):
        yield field, case[field]
    for field in ("rules", "readings", "cards"):
        for name, row in case.get(field, {}).items():
            yield f"{field}[{name!r}].asp", row["asp"]
    for index, debate in enumerate(case["debates"]):
        path = f"debates[{index}]"
        for fact_index, fact in enumerate(debate.get("establishes", [])):
            yield f"{path}.establishes[{fact_index}]", fact
        for link_index, link in enumerate(debate["links"]):
            location = f"{path}.links[{link_index}]"
            yield f"{location}.claim", link["claim"]
            yield f"{location}.counter.asp", link["counter"]["asp"]
            for fact_index, fact in enumerate(link.get("establishes", [])):
                yield f"{location}.establishes[{fact_index}]", fact
            for action_path, action in ((location, link), (f"{location}.agree", link.get("agree"))):
                if action and (claim := (action.get("combo") or {}).get("claim")) is not None:
                    yield f"{action_path}.combo.claim", claim


def _non_ascii_agreement_claims(case):
    if "scenes" in case:
        held_rounds = (scene["before_debate"] for scene in case["scenes"] if scene.get("reveals"))
    else:
        held_rounds = (card.get("from_debate", 0) for card in case["cards"].values())
    first_held_round = min(held_rounds, default=len(case["debates"]))
    for index, debate in enumerate(case["debates"]):
        for link_index, link in enumerate(debate["links"]):
            if not (agree := link.get("agree")):
                continue
            location = f"debates[{index}].links[{link_index}]"
            if not agree.get("holds") and not link["claim"].isascii():
                yield f"{location}.claim", link["claim"]
            claim = (agree.get("combo") or {}).get("claim")
            if index >= first_held_round and claim is not None and not claim.isascii():
                yield f"{location}.agree.combo.claim", claim


def _asp_parse_failures(blocks):
    failures = []
    for path, source in blocks:
        messages = []
        # Clingo's Python logger can terminate the process while decoding an invalid lexer token.
        # Its native logger leaves the parser exception available to the caller.
        logger = (lambda _code, message: messages.append(message.strip())) if source.isascii() else None
        try:
            ast.parse_string(source, lambda _node: None, logger=logger)
        except (RuntimeError, UnicodeDecodeError) as exc:
            if isinstance(exc, UnicodeDecodeError):
                detail = CLINGO_DECODE_DETAIL
            else:
                detail = messages[0] if messages else str(exc)
            lines = source.splitlines()
            position = re.match(r"<string>:(\d+):", detail)
            snippet = lines[min(int(position[1]), len(lines)) - 1] if position and lines else source
            failures.append(f"schema {path}: ASP 구문 오류 ({snippet[:160]!r}) — {detail}")
    return failures


def _asp_atom_blocks(case):
    yield "truth", case.get("truth", [])
    for name, rule in case.get("rules", {}).items():
        yield f"rules[{name!r}].requires", rule.get("requires", [])
    for name, role in case.get("roles", {}).items():
        yield f"roles[{name!r}].exposes", role.get("exposes", [])
    for name, exposes in case.get("exposes_by_role", {}).items():
        yield f"exposes_by_role[{name!r}]", exposes
    for index, debate in enumerate(case["debates"]):
        for link_index, link in enumerate(debate["links"]):
            if agree := link.get("agree"):
                yield f"debates[{index}].links[{link_index}].agree.holds", agree.get("holds", [])


def _asp_decode_failures(case):
    failures = _asp_parse_failures(_asp_blocks(case))
    for path, atoms in _asp_atom_blocks(case):
        for index, atom in enumerate(atoms):
            if not atom.isascii():
                try:
                    parse_term(atom.strip().rstrip("."))
                except UnicodeDecodeError:
                    failures.append(f"schema {path}[{index}]: ASP 구문 오류 ({atom[:160]!r}) — {CLINGO_DECODE_DETAIL}")
                except RuntimeError:
                    pass  # Only attribute the original Clingo decoding error during this replay.
    return failures


def _debate_word_failures(case):
    failures = []
    for index, debate in enumerate(case["debates"]):
        words = Counter()
        for link_index, link in enumerate(debate["links"]):
            word = link.get("word")
            if not isinstance(word, str):
                continue
            words[word] += 1
            if isinstance(line := link.get("line"), str) and word not in line:
                failures.append(f"schema debates[{index}].links[{link_index}].word: 대사에 없는 빨간 단어 {word!r}")
        failures.extend(f"debates[{index}]: duplicate word {word!r}" for word, count in words.items() if count > 1)
    return failures


def diagnose_compiled(case, pack_dir, *, blueprint=None, strict_warn=False, board=None,
                      intro_slots=None, person_ids=None, allow_card_title_edits=False, verify=None):
    """Combine compile contract findings and Clingo findings before selecting a tier."""
    if board is None or person_ids is None:
        pack = load_pack(Path(pack_dir))
        board = pack.board if board is None else board
        person_ids = pack.ids("person") if person_ids is None else person_ids
    if intro_slots is None:
        intro_slots = load_shape()["intro_slots"]
    if verify is None:
        verify = check_case
    try:
        if word_failures := _debate_word_failures(case):
            return Diagnostics(word_failures)
        # The agreement extractor uses the Python logger even for imported cases that bypass the schema.
        if parse_failures := _asp_parse_failures(_non_ascii_agreement_claims(case)):
            return Diagnostics(parse_failures)
        failures = check_compile(case, blueprint, board=board, intro_slots=intro_slots, person_ids=person_ids,
                                 allow_card_title_edits=allow_card_title_edits)
        solver_findings = verify(case, stage="logic", v2=True, pack_dir=pack_dir, slo=True, strict_warn=strict_warn)
    except UnicodeDecodeError:
        return Diagnostics(_asp_decode_failures(case) or [f"schema output: ASP 구문 오류 — {CLINGO_DECODE_DETAIL}"])
    except (ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
        if str(exc) in ASP_PARSE_ERRORS and (parse_failures := _asp_parse_failures(_asp_blocks(case))):
            return Diagnostics(parse_failures)
        return Diagnostics([f"schema output: {exc}"])
    # check_c2 returns validation and ASP aborts as findings, even when it cannot reach lint.
    solver_checked = not any(finding.startswith(ASP_ERROR_PREFIX) for finding in solver_findings)
    generic_parse_findings = {f"{ASP_ERROR_PREFIX}{message}" for message in ASP_PARSE_ERRORS}
    decode_findings = {finding for finding in solver_findings
                       if finding.startswith(f"{ASP_ERROR_PREFIX}{CLINGO_DECODE_PREFIX}")}
    if decode_findings:
        parse_failures = _asp_decode_failures(case) or [
            f"schema output: ASP 구문 오류 — {CLINGO_DECODE_DETAIL}"
        ]
        generic_parse_findings.update(decode_findings)
    elif generic_parse_findings.intersection(solver_findings):
        parse_failures = _asp_parse_failures(_asp_blocks(case))
    else:
        parse_failures = []
    if parse_failures:
        solver_findings = [
            *parse_failures, *(failure for failure in solver_findings if failure not in generic_parse_findings),
        ]
    return Diagnostics(list(dict.fromkeys([*failures, *solver_findings])), solver_checked=solver_checked)


def _nonfinal_establishes(case):
    for index, debate in enumerate(case["debates"][:-1]):
        path = f"debates[{index}]"
        for fact_index, _ in enumerate(debate.get("establishes", [])):
            yield f"{path}.establishes[{fact_index}]", index, None, fact_index
        for link_index, link in enumerate(debate["links"]):
            for fact_index, _ in enumerate(link.get("establishes", [])):
                yield f"{path}.{link['word']}.establishes[{fact_index}]", index, link_index, fact_index


def prune_t4_deterministic(case, pack_dir, *, blueprint=None, strict_warn=False, board=None):
    """Drop diagnosed redundant items only when the checked proof still works."""
    def diagnose(candidate):
        return diagnose_compiled(candidate, pack_dir, blueprint=blueprint, strict_warn=strict_warn, board=board,
                                 allow_card_title_edits=True)

    current = diagnose(case)
    notes = []
    if current.tier != 4:
        return case, notes
    while True:
        dead = [finding for finding in current.active if finding.startswith("E002 ")]
        locations = {finding.removeprefix("E002 ").split(": 미사용 확정 사실", 1)[0] for finding in dead}
        for location, index, link_index, fact_index in _nonfinal_establishes(case):
            if location not in locations:
                continue
            candidate = deepcopy(case)
            debate = candidate["debates"][index]
            parent = debate if link_index is None else debate["links"][link_index]
            fact = parent["establishes"].pop(fact_index)
            winners = round_winners(debate)
            if not winners or not all(debate.get("establishes") or winner.get("establishes") for _, winner in winners):
                continue
            checked = diagnose(candidate)
            if checked.tier not in (0, 4) or sum(issue.startswith("E002 ") for issue in checked.failures) >= len(dead):
                continue
            case, current = candidate, checked
            notes.append(f"E002 {location}: {fact}")
            break
        else:
            break

    for reading in list(case.get("readings", {})):
        if len(case["readings"]) <= 1:
            break
        unused = f"읽어 넣기 {reading}: 카드 없이도 지우는 세계가 없음"
        if not any(issue.startswith(unused) for issue in current.active):
            continue
        candidate = deepcopy(case)
        del candidate["readings"][reading]
        checked = diagnose(candidate)
        if checked.tier not in (0, 4) or any(issue.startswith(unused) for issue in checked.failures):
            continue
        case, current = candidate, checked
        notes.append(f"readings[{reading!r}]: 미사용")
    return case, notes


def _world_examples(program, guilty, signatures):
    worlds = lint._escape_worlds(program, guilty, signatures)
    real_worlds = sorted(tuple(sorted(map(str, world))) for world in worlds)
    return {"count": len(real_worlds), "examples": real_worlds[:WORLD_EXAMPLES]}


def survivor_worlds(case, failures):
    """E005/E006 반례의 해당 경로에서 무죄인 Clingo 모델을 추출한다."""
    locations = {match[1] for failure in failures if (match := re.match(r"E00[56] (.+?): ", failure))}
    if not locations:
        return {}
    core, open_text, rules, cards, debates, scenes, guilty, _, _ = lint._normalize(case)
    if guilty is None:
        return {}
    signatures = lint._core_signatures(core, guilty)
    base = [core, open_text, *(rule.asp for rule in rules)]
    card_rounds = _card_availability(cards, scenes if _uses_rfc002(debates) else None, debate_count=len(debates))
    final_hand = [card.asp for name, card in cards.items() if card_rounds[name] < len(debates)]
    full_case = [
        *base, *(card.asp for card in cards.values()),
        *(fact.asp for debate in debates for fact in debate.establishes),
        *(fact for debate in debates for link in debate.links for fact in link.establishes),
    ]
    worlds = {}
    paths = [()]
    for index, debate in enumerate(debates):
        round_location = f"debates[{index}]"
        held = {name: card.asp for name, card in cards.items() if card_rounds[name] <= index}
        next_paths = []
        round_facts = tuple(fact.asp for fact in debate.establishes)
        for path in paths:
            context = [*base, *path]
            winners = []
            for link in debate.links:
                for action, suffix in ((link.refute, ""), (link.agree, ".agree")):
                    if action is None or not action.wins:
                        continue
                    try:
                        claim, shift = lint._action_targets(link, action, full_case, agree=bool(suffix))
                    except ValueError:
                        continue
                    proofs, _ = lint._find_proofs(context, held, action, claim, shift)
                    if not proofs:
                        continue
                    winners.append(link.establishes)
                    location = f"{round_location}.{link.word}{suffix}"
                    if action.zero_evidence and location in locations:
                        worlds.setdefault(location, []).append({
                            "proven_before": path, "added": link.establishes,
                            "before": _world_examples(context, guilty, signatures),
                            "after": _world_examples([*context, *link.establishes], guilty, signatures),
                        })

            for winning_facts in dict.fromkeys(winners or [()]):
                added = (*winning_facts, *round_facts)
                next_paths.append((*path, *added))
                if round_location in locations:
                    worlds.setdefault(round_location, []).append({
                        "proven_before": path, "added": added,
                        "before": _world_examples(context, guilty, signatures),
                        "after": _world_examples([*context, *added], guilty, signatures),
                    })
        paths = list(dict.fromkeys(next_paths))

    if "case" in locations:
        worlds["case"] = [
            {
                "proven": path,
                **_world_examples([*base, *path], guilty, signatures),
                "with_held_cards": _world_examples([*base, *final_hand, *path], guilty, signatures),
            }
            for path in paths
        ]
    return worlds
