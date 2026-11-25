"""단일 조사 장면과 테이블 정보 공개 순서를 검사한다."""

import re
from collections import Counter

from .case_v2_checks import PARTICLES, content_words
from .skeleton import normalize_reveals

SCENARIO_COMMON = set("""
그날 오늘 내일 함께 손님 손님들 진행자 모두 저마다 가요 했어요 있어요 없어요
가장 먼저 괜찮 이번 우리 여러분 각자 열린다 시작한다 향했다 쓰러진 발견된다
""".split())
TABLE_RULES = (
    "테이블에서는 진행자가 시나리오를 읽는다. 저택 주인을 부를 때는 ‘저택 주인’이라고 쓴다. "
    "다른 참가자는 진행자가 같은 장면 앞줄에서 직접 언급한 인물·장소·사건 명사에만 반응한다. "
    "예를 들어 진행자가 ‘저택 주인이 정원으로 초대했대요’라고 읽은 뒤에야 "
    "다른 참가자가 ‘정원이라면 밖이네?’라고 묻는다."
)


def scenario_terms(case, shape):
    briefing = " ".join(case.get("briefing", []))
    named = {"저택 주인", *shape.get("board_rooms", {}).values(), *shape.get("people_names", ())}
    words = {word for word in content_words(briefing) - SCENARIO_COMMON
             if not word.endswith(("다", "는다", "했다", "했다가", "모습", "네요", "세요", "으로"))}
    return sorted(words | {name for name in named if len(name) >= 2 and name in briefing} | {"저택 주인"})


NOUN_ENDINGS = "|".join((*PARTICLES, "이라면", "이라서", "이잖아", "이야", "이네", "인데", "인가", "입니다", "예요", "이죠"))


def mentions(term, text):
    name = re.escape(term).replace(r"\ ", r"\s*")
    return re.search(rf"(?<![\w]){name}(?:(?:{NOUN_ENDINGS})(?:요)?)?(?![\w])", text) is not None


def table_findings(index, lines, terms, host, finding):
    introduced = set()
    for line, pair in enumerate(lines):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not all(isinstance(x, str) for x in pair):
            continue
        speaker, text = pair
        if "주인님" in text:
            yield finding("테이블 호칭", index, line, "‘저택 주인’으로 표기해야 함")
        mentioned = {term for term in terms if mentions(term, text)}
        if speaker == host:
            introduced.update(mentioned)
        elif premature := mentioned - introduced:
            yield finding("테이블 공개 순서", index, line, "진행자가 먼저 말하지 않음 " + ", ".join(sorted(premature)))


def scene_findings(case, slots, shape, host, section, finding, titles):
    rooms = shape["board_rooms"]
    terms = scenario_terms(case, shape)
    room_ids = set()
    revealed = Counter()
    for index, scene in enumerate(case["scenes"]):
        slot = slots.get(scene.get("slot"))
        at_table = scene.get("at_table") is True
        pile = scene.get("pile")
        cards = normalize_reveals(scene.get("reveals", []), titles)
        if type(scene.get("before_debate")) is not int or scene["before_debate"] != 0:
            yield finding("단일 수사", index, None, "before_debate는 0이어야 함")
        if slot is not None and at_table != slot["at_table"]:
            yield finding("테이블 위치", index, None, "슬롯의 at_table과 일치해야 함")
        evidence = bool(cards or pile or slot and slot["kind"] == shape["evidence_kind"])
        if evidence:
            if len(cards) != 1:
                yield finding("카드 공개", index, None, "증거 장면당 카드 한 장 필요")
            room = pile.get("room") if isinstance(pile, dict) else None
            if not isinstance(room, str) or room not in rooms:
                yield finding("말판 방", index, None, f"pile.room에 말판 방 ID 필요 ({room!r})")
            else:
                room_ids.add(room)
                for card in cards:
                    if case["cards"].get(card, {}).get("room") != room:
                        title = titles.get(card, card)
                        yield finding("말판 방", index, None, f"{title!r} 카드의 room과 pile.room이 다름")
                if scene.get("place") != rooms[room] or not scene.get("time_label"):
                    yield finding("인터타이틀", index, None, "말판 방 이름(place)과 시각(time_label) 필요")
            revealed.update(cards)
        if at_table or evidence:
            kind = shape["stakes_kind"] if at_table else shape["evidence_kind"]
            minimum, maximum = shape["line_bounds"][kind]
            if not minimum <= len(scene["lines"]) <= maximum:
                yield finding("장면 길이", index, None, f"{kind} {minimum}–{maximum}줄 필요 (현재 {len(scene['lines'])}줄)")
        if at_table:
            yield from table_findings(index, scene["lines"], terms, host, finding)
    if not section:
        if not any(scene.get("at_table") is True for scene in case["scenes"]):
            yield finding("테이블 위치", None, None, "시나리오를 읽는 테이블 장면 필요")
        if not 4 <= len(room_ids) <= 6:
            yield finding("말판 방", None, None, f"수사 방 4–6곳 필요 (현재 {len(room_ids)}곳)")
        for card, count in revealed.items():
            if count > 1:
                title = titles.get(card, card)
                yield finding("카드 공개", None, None, f"{title!r}가 {count}번 공개됨")
