"""v2 사건의 팩 참조와 대사 계약을 검사한다."""

import re
from copy import deepcopy

from pydantic import ValidationError

from culprit.pack import PersonRole
from culprit.story.case import Card, Debate, Table, resolve_card_reference
from culprit.table_setting import table_binding_problems

CARD_KINDS = {"item", "place", "person", "record"}
ROOT_DIALOGUE = {"opening": (2, None), "outro": (2, None), "reveal": (2, 4)}
DEBATE_DIALOGUE = {"bridge": (2, None), "loop_lines": (1, 1)}
BREAK_DIALOGUE = {"lead": (2, None), "right": (2, None), "wrong_card": (3, None)}
BLOCK_DIALOGUE = {"rebuttal": (3, None)}
ZERO_DIALOGUE = {"right": (2, None)}
ACTION_DIALOGUE = BREAK_DIALOGUE.keys() | BLOCK_DIALOGUE.keys()
LINK_DIALOGUE = ROOT_DIALOGUE.keys() | DEBATE_DIALOGUE.keys() | ACTION_DIALOGUE | {"reactions"}
STOP_WORDS = set("""
있다 아니다 없다 했다 했다가 사람 시간 장소 당시 그때 지금 모두 하나 어떤 다른 바로 다시
같다 이미 아직 때문 통해 먼저 정말 실제 증거 확인 경우 새로 생겼다 된다 보인다
발견했다 발견된다 생긴 남은 이후 이전 여기 저기 나왔다 있었다 없었다 않았다 것이다
""".split())
PARTICLES = tuple(sorted("""
에게서 으로부터 에서는 에서도 에게는 까지는 부터는 이라고 라고 으로 에서 에게 한테 까지 부터 처럼
이라도 보다 마저 조차 만큼 이랑 하고 께서 으론 에는 에도 만은 은 는 이 가 을 를 의 에 와 과 도 만 로 랑
""".split(), key=len, reverse=True))
LOOP_BANS = ("한 바퀴", "숨 좀", "돌려", "쉬어", "한숨 돌", "힌트")
RETREAT = re.compile(
    r"거두|거둘|거둬|접을|접어|철회|취소|물러|성급|섣불|급했|잘못|틀렸|아닌가|아니었|아니네|아닌데|"
    r"착각|오해|헷갈|인정|다시\s*(?:볼|봐|생각|살펴|확인)|너무\s*(?:딱\s*잘라|자신\s*있|앞서|갔)|"
    r"미안|정정|보류|그건 그렇|그러네|그렇네|그렇군|알겠|알았|짐작|근거가 부족|확실하진|넘겨짚|"
    r"단정|앞서갔|할\s*말이\s*없|괜한|무리(?:였|가\s*있)|안\s*통하|억지|지나쳤|안다고\s*할\s*순\s*없"
)
INFERENCE = re.compile(r"(?:따라서|그러므로|범인은|범인의 정체|범행을 증명|(?:임을|였음을) 입증)")
HINT = re.compile(r"힌트|대신[^.!?\n]{0,45}(?:을|를)\s*(?:봐|보[세자]|살펴|확인|펴|찾)")
TIME_24H_RE = re.compile(r"(?<!\d)(1[3-9]|2[0-4])\s*시|(?<!\d)(1[3-9]|2[0-4]):[0-5]\d")
COMBO_CARD_PATH = ".combo.shift_by_card."


def content_words(text):
    words = set()
    for raw in re.findall(r"[가-힣A-Za-z]{2,}", text):
        if raw in STOP_WORDS:
            continue
        word = next((raw[:-len(p)] for p in PARTICLES if raw.endswith(p) and len(raw) - len(p) >= 2), raw)
        if word not in STOP_WORDS:
            words.add(word)
    return words


def title_leaks(word, counter, title):
    terms = content_words(word) | content_words(counter)
    hits = {term for term in terms if term in title}
    if len(word.strip()) >= 2 and content_words(word) and word.strip() in title:
        hits.add(word.strip())
    return sorted(hits)


def valid_text(value):
    return isinstance(value, str) and bool(value.strip())


def card_titles(cards):
    return {key: card.get("title") or key for key, card in cards.items()}


def combo_card_key_changes(case):
    titles = card_titles(case["cards"])
    for i, debate in enumerate(case["debates"]):
        for j, link in enumerate(debate["links"]):
            prefix = f"debates[{i}].links[{j}]"
            for path, action in ((prefix, link), (f"{prefix}.agree", link.get("agree"))):
                combo = action.get("combo") if isinstance(action, dict) else None
                by_card = combo.get("shift_by_card") if isinstance(combo, dict) else None
                if not isinstance(by_card, dict):
                    continue
                canonical = {}
                for ref, lines in by_card.items():
                    key = resolve_card_reference(ref, titles)
                    location = f"{path}.combo.shift_by_card"
                    if key is None:
                        raise ValueError(f"{location}: 알 수 없는 카드 참조 {ref!r}")
                    if key in canonical:
                        raise ValueError(f"{location}: 같은 카드 중복 참조 {ref!r}")
                    canonical[key] = lines
                yield by_card, canonical


def canonicalize_combo_card_keys(case):
    normalized = deepcopy(case)
    for original, canonical in combo_card_key_changes(normalized):
        original.clear()
        original.update(canonical)
    return normalized


def canonical_dialogue_path(path, titles):
    prefix, separator, ref = path.partition(COMBO_CARD_PATH)
    if separator and (key := resolve_card_reference(ref, titles)) is not None:
        return f"{prefix}{separator}{key}"
    return path


def check_table(case, pack):
    table = Table.model_validate(case["table"])
    failures = []
    if (table.trial.time_budget_s, table.trial.penalty_s) != (900, 0):
        failures.append("table.trial: time_budget_s=900, penalty_s=0 필요")
    if not pack:
        return failures
    cast = {p.id: p.short_name for p in pack.people if p.role == PersonRole.CAST}
    if unknown := table.participants.keys() - cast.keys():
        failures.append(f"table.participants: 팩 출연진 밖 {sorted(unknown)}")
    player = pack.table_setting.player
    if case.get("player") != cast.get(player) or table.participants.get(player) != "citizen":
        failures.append("table.participants: 플레이어는 팩의 테이블 플레이어이며 citizen이어야 함")
    if table.start_room not in pack.ids("place"):
        failures.append(f"table.start_room: 말판에 없는 방 {table.start_room!r}")
    if pack.table_setting.start is None:
        failures.append("table: 팩에 시작 대사(start)가 없음")
    failures.extend(f"table: {p}" for p in table_binding_problems(
        player, set(table.participants), pack, trial=table.trial, include_start=True,
    ))
    if case.get("scenario_art") is not None and pack.scenario_art_path(case["scenario_art"]) is None:
        failures.append(f"scenario_art: 팩에 없는 이미지 {case['scenario_art']!r}")
    return failures


def check_cards(cards, pack):
    failures = []
    if not 7 <= len(cards) <= 9:
        failures.append(f"cards: 카드 수 7–9장 필요 (현재 {len(cards)}장)")
    rooms, kinds, titles = set(), set(), set()
    board_rooms = pack.ids("place") if pack else set()
    people = pack.ids("person") if pack else set()
    has_item = False
    for key, card in cards.items():
        label = f"cards[{key!r}]"
        if not valid_text(key):
            failures.append(f"{label}: 카드 ID가 비어 있음")
        try:
            parsed = Card.model_validate(card)
        except ValidationError as exc:
            for issue in exc.errors():
                field = ".".join(map(str, issue["loc"]))
                failures.append(f"{label}.{field}: {issue['msg']}")
            continue
        title = parsed.display_name(key)
        if title in titles:
            failures.append(f"{label}.title: 카드 표시 제목 중복 {title!r}")
        titles.add(title)
        if type(card.get("from_debate")) is not int or card["from_debate"] != 0:
            failures.append(f"{label}.from_debate: 0 필요 (현재 {card.get('from_debate')!r})")
        room = card.get("room")
        if not valid_text(room) or (pack and room not in board_rooms):
            failures.append(f"{label}.room: 말판 방 ID 필요 (현재 {room!r})")
        else:
            rooms.add(room)
        if not parsed.text.strip() or len(parsed.text) > 120 or parsed.text.replace("\r\n", "\n").replace("\r", "\n").count("\n") > 1:
            failures.append(f"{label}.text: 비어 있지 않은 관찰 1–2줄, 120자 이하 필요")
        if INFERENCE.search(parsed.text):
            failures.append(f"{label}.text: 추론 없이 관찰만 기록해야 함 ({parsed.text!r})")
        if card.get("kind") not in CARD_KINDS:
            failures.append(f"{label}.kind: 종류를 명시해야 함")
        else:
            kinds.add(parsed.kind)
        if parsed.art is not None and (not parsed.art.strip() or pack and pack.item_image_path(parsed.art) is None):
            failures.append(f"{label}.art: 팩의 아이템 이미지가 없음 ({parsed.art!r})")
        elif parsed.kind == "item" and parsed.art:
            has_item = True
        if pack and parsed.subject is not None:
            allowed = board_rooms if parsed.kind == "place" else people if parsed.kind == "person" else people | board_rooms
            if parsed.subject not in allowed:
                failures.append(f"{label}.subject: 팩에 없는 대상 {parsed.subject!r}")
        if pack and parsed.speaker is not None and parsed.speaker not in people:
            failures.append(f"{label}.speaker: 팩에 없는 인물 ID {parsed.speaker!r}")
        if pack and parsed.map_pin is not None:
            if parsed.map_pin.room not in board_rooms:
                failures.append(f"{label}.map_pin.room: 말판에 없는 방 {parsed.map_pin.room!r}")
            if unknown := set(parsed.map_pin.people) - people:
                failures.append(f"{label}.map_pin.people: 팩에 없는 인물 ID {sorted(unknown)}")
            elif unreferenced := [
                pid for pid in parsed.map_pin.people
                if not re.search(rf"\b{re.escape(pid)}\b", parsed.asp)
            ]:
                failures.append(f"{label}.map_pin.people: 카드 ASP에 없는 인물 표시 {unreferenced}")
    if not 4 <= len(rooms) <= 6:
        failures.append(f"cards: 말판 방 4–6곳 필요 (현재 {sorted(rooms)})")
    if len(kinds) < 3:
        failures.append(f"cards: 종류가 3개 이상 필요 (현재 {sorted(kinds)})")
    if not has_item:
        failures.append("cards: 유효한 art를 가진 item 카드가 필요")
    return failures


def check_logic_shape(case, pack, *, slots=None):
    from .skeleton import build_skeleton, load_shape

    failures = check_table(case, pack) + check_cards(case["cards"], pack)
    try:
        list(combo_card_key_changes(case))
    except ValueError as exc:
        failures.append(str(exc))
    if not valid_text(case.get("player")) or not valid_text(case.get("title")):
        failures.append("player/title: 비어 있지 않은 문자열 필요")
    if not case["debates"]:
        failures.append("debates: 토론이 하나 이상 필요")
    elif case["debates"][-1].get("opens") != "":
        failures.append("debates[-1].opens: 마지막 토론은 빈 문자열이어야 함")
    cast = {p.short_name for p in pack.people if p.role == PersonRole.CAST} if pack else None
    mixed = False
    for i, debate in enumerate(case["debates"]):
        core = {k: v for k, v in debate.items() if k not in LINK_DIALOGUE}
        core["links"] = [{k: v for k, v in link.items() if k not in LINK_DIALOGUE} for link in debate["links"]]
        Debate.model_validate(core)
        lead = debate["speaker"]
        if not valid_text(lead) or cast is not None and lead not in cast:
            failures.append(f"debates[{i}].speaker: 출연진 화자 필요 ({lead!r})")
        for j, link in enumerate(debate["links"]):
            speaker = link.get("speaker", lead)
            if not valid_text(speaker) or speaker == case["player"] or cast is not None and speaker not in cast:
                failures.append(f"debates[{i}].links[{j}].speaker: 플레이어 외 출연진 필요 ({speaker!r})")
            elif speaker != lead:
                mixed = True
    if not mixed:
        failures.append("debates: 대표 화자 이외의 출연진이 맡은 고리가 필요")
    for key in ("rules", "readings", "truth"):
        if not case.get(key):
            failures.append(f"{key}: 비어 있으면 안 됨")
    if not isinstance(case.get("briefing"), list) or not case["briefing"] or not all(map(valid_text, case["briefing"])):
        failures.append("briefing: 비어 있지 않은 경위 문단 목록 필요")
    if "roles" in case and pack and not failures:
        seats = [p.short_name for p in pack.people if p.id in case["table"]["participants"]]
        try:
            planned = build_skeleton(case, case["roles"], load_shape(v2=True, pack_dir=pack.directory), seats,
                                     next(p.short_name for p in pack.people if p.id == pack.table_setting.host))
            if slots is not None:
                slots.extend(planned)
        except (ValueError, KeyError, TypeError) as exc:
            failures.append(f"roles: {exc}")
    return failures


def without_trial_dialogue(case):
    def followup_logic(followup):
        if isinstance(followup, dict) and isinstance(followup.get("options"), list):
            return {
                **followup,
                "options": [
                    {k: v for k, v in option.items() if k != "reply"} if isinstance(option, dict) else option
                    for option in followup["options"]
                ],
            }
        return followup

    def action_logic(action):
        logic = {k: v for k, v in action.items() if k not in LINK_DIALOGUE}
        if isinstance(combo := action.get("combo"), dict):
            combo_logic = {k: v for k, v in combo.items() if k not in {"shift", "wrong_card"}}
            if isinstance(by_card := combo.get("shift_by_card"), dict):
                combo_logic["shift_by_card"] = dict.fromkeys(by_card, [])
            logic["combo"] = combo_logic
        return logic

    debates = []
    for debate in case["debates"]:
        logic = {k: v for k, v in debate.items() if k not in DEBATE_DIALOGUE}
        links = []
        for link in debate["links"]:
            link_logic = action_logic(link)
            if isinstance(agree := link.get("agree"), dict):
                link_logic["agree"] = action_logic(agree)
            if "followup" in link:
                link_logic["followup"] = followup_logic(link["followup"])
            links.append(link_logic)
        logic["links"] = links
        if "followup" in debate:
            logic["followup"] = followup_logic(debate["followup"])
        debates.append(logic)
    return {**{k: v for k, v in case.items() if k not in ROOT_DIALOGUE}, "debates": debates}


def action_fields(prefix, action, titles, *, wins):
    fields = BLOCK_DIALOGUE
    if wins:
        fields = ZERO_DIALOGUE if action.get("zero_evidence") else BREAK_DIALOGUE
    for name, bounds in fields.items():
        yield f"{prefix}.{name}", action, name, bounds
    if wins and isinstance(action.get("combo"), dict):
        combo = action["combo"]
        yield f"{prefix}.combo.shift", combo, "shift", (1, None)
        if isinstance(combo.get("shift_by_card"), dict):
            for ref in combo["shift_by_card"]:
                path = canonical_dialogue_path(f"{prefix}{COMBO_CARD_PATH}{ref}", titles)
                yield path, combo["shift_by_card"], ref, (1, None)
        yield f"{prefix}.combo.wrong_card", combo, "wrong_card", (3, None)


def followup_fields(prefix, owner):
    if isinstance(owner.get("followup"), dict):
        for k, option in enumerate(owner["followup"].get("options", [])):
            yield f"{prefix}.followup.options[{k}].reply", option, "reply", (1, None)


def dialogue_fields(case):
    titles = card_titles(case.get("cards", {}))
    for name, bounds in ROOT_DIALOGUE.items():
        yield name, case, name, bounds
    for i, debate in enumerate(case["debates"]):
        prefix = f"debates[{i}]"
        for name, bounds in DEBATE_DIALOGUE.items():
            yield f"{prefix}.{name}", debate, name, bounds
        for j, link in enumerate(debate["links"]):
            link_path = f"{prefix}.links[{j}]"
            yield f"{link_path}.reactions", link, "reactions", (0, None)
            yield from action_fields(link_path, link, titles, wins=link["expect"] == "break")
            agree = link.get("agree")
            if isinstance(agree, dict):
                yield from action_fields(f"{link_path}.agree", agree, titles, wins=agree.get("expect") == "agree")
            yield from followup_fields(link_path, link)
        yield from followup_fields(prefix, debate)


def dialogue_findings(case, pack, answer_titles, *, check_spoken_time: bool = False):
    speakers = {p.short_name for p in pack.people} if pack else None
    cast = {p.short_name for p in pack.people if p.role == PersonRole.CAST} if pack else None
    player = case["player"]
    paths = set()
    for path, owner, name, (minimum, maximum) in dialogue_fields(case):
        paths.add(path)
        lines = owner.get(name, [])
        if not isinstance(lines, list) or not all(
            isinstance(line, (list, tuple)) and len(line) == 2 and all(map(valid_text, line)) for line in lines
        ):
            yield path, "대사는 비어 있지 않은 [화자, 내용] 목록이어야 함"
            continue
        if len(lines) < minimum or maximum is not None and len(lines) > maximum:
            length = f"{minimum}–{maximum}줄" if maximum != minimum and maximum else f"{minimum}줄"
            yield path, f"{length}{' 이상' if maximum is None else ''} 필요 (현재 {len(lines)}줄)"
        if speakers is not None and (unknown := {speaker for speaker, _ in lines} - speakers):
            yield path, f"팩에 없는 화자 {sorted(unknown)}"
        if check_spoken_time:
            for _, text in lines:
                if TIME_24H_RE.search(text):
                    yield path, f"24시간제 시각은 입말로 써야 함 ({text!r})"
        if name == "loop_lines" and lines:
            speaker, text = lines[0]
            if speaker != player or not re.fullmatch(r"\(\s*[^()\s][^()\r\n]*\)", text.strip()):
                yield path, "플레이어의 괄호 속 독백이어야 함"
        if name in {"rebuttal", "wrong_card"} and len(lines) >= 3:
            refuted = any(who != player and (cast is None or who in cast) for who, _ in lines[1:-1])
            if lines[0][0] != player or lines[-1][0] != player or not refuted:
                yield path, "플레이어 주장 → 상대 반박 → 플레이어 철회 순서 필요"
            elif not RETREAT.search(lines[-1][1]):
                yield path, f"마지막 줄에서 플레이어가 주장을 철회해야 함 ({lines[-1][1]!r})"
        if name in {"loop_lines", "rebuttal", "wrong_card"}:
            for _, text in lines:
                banned = any(title in text for title in answer_titles)
                banned |= bool(HINT.search(text))
                compact = re.sub(r"\s+", "", text)
                banned |= name == "loop_lines" and any(word.replace(" ", "") in compact for word in LOOP_BANS)
                if banned:
                    yield path, f"금지 표현 또는 정답 힌트 {text!r}"
    for i, debate in enumerate(case["debates"]):
        if not any(
            isinstance(pair, (tuple, list)) and len(pair) == 2 and isinstance(pair[0], str)
            and pair[0] != link.get("speaker", debate["speaker"])
            for link in debate["links"] if isinstance(link.get("reactions"), list) for pair in link["reactions"]
        ):
            for j in range(len(debate["links"])):
                yield f"debates[{i}].links[{j}].reactions", "토론마다 최소 한 고리에 다른 화자의 반응 대사 필요"
        for j, link in enumerate(debate["links"]):
            prefix = f"debates[{i}].links[{j}]"
            actions = [(prefix, link)]
            if isinstance(link.get("agree"), dict):
                actions.append((f"{prefix}.agree", link["agree"]))
            for action_path, action in actions:
                for name in ACTION_DIALOGUE:
                    path = f"{action_path}.{name}"
                    if path not in paths and action.get(name):
                        yield path, "고리 판정에 해당하지 않는 대사"
