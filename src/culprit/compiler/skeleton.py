"""사건 설계도에서 장면 뼈대와 이해 계약을 계산한다."""

import argparse
import json
import re
from collections import defaultdict
from itertools import zip_longest
from pathlib import Path

from culprit.story.case import resolve_card_reference

from .case_v2_checks import card_titles

HERE = Path(__file__).resolve().parent
CLOCK_TIME_RE = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
EVIDENCE_HANDOFF = (
    "증거 확인 장면의 끝줄은 확인한 내용을 정리하거나 다음에 살필 일을 예고해 수사 말판 복귀를 자연스럽게 잇는다. "
    "곁에 있는 인물에게 당장 대답을 요구하는 직접 질문으로 끝내지 않는다."
)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_pack_metadata(shape):
    if not (pack := shape.get("pack")):
        return None, {}
    pack_dir = HERE / pack
    try:
        return pack_dir, read_json(pack_dir / "pack.json")
    except OSError:
        return pack_dir, {}


def pack_person_names(pack_dir, people):
    names = {}
    for person in people:
        person_id = person["id"]
        try:
            character = read_json(pack_dir / "characters" / f"{person_id}.json")
        except OSError:
            character = {}
        if name := character.get("short_name") or person.get("name"):
            names[person_id] = name
    return names


def load_shape(*, v2=False, pack_dir=None):
    shape = read_json(HERE / "shape.json")
    overrides = shape.pop("v2")
    if pack_dir is not None:
        shape["pack"] = Path(pack_dir).resolve()
    elif shape["pack"] is None:
        checkout_pack = HERE.parents[2] / "content" / "sample"
        installed_pack = HERE.parent / "content" / "sample"
        shape["pack"] = installed_pack if installed_pack.is_dir() else checkout_pack
    if v2:
        from culprit.pack import load_pack

        pack = load_pack(HERE / shape["pack"])
        shape.update(overrides, v2=True, board_rooms={place.id: place.name for place in pack.places},
                     people_names=[person.short_name for person in pack.people])
    return shape


def load_cast(shape):
    pack = HERE / shape["pack"]
    people = read_json(pack / "pack.json")["people"]
    table = read_json(pack / "table_setting.json")
    names = {
        person["id"]: read_json(pack / "characters" / f"{person['id']}.json")["short_name"]
        for person in people if person["role"] == "cast"
    }
    return list(names.values()), names[table["host"]]


def seated_names(case, shape):
    directory = HERE / shape["pack"]
    return {read_json(directory / "characters" / f"{person}.json")["short_name"]
            for person in case["table"]["participants"]}


def card_ref(key):
    return f"card:{key}"


def normalize_card_ref(ref, titles):
    if isinstance(ref, str) and ref.startswith("card:"):
        key = resolve_card_reference(ref.removeprefix("card:"), titles)
        if key is not None:
            return card_ref(key)
    return ref


def normalize_reveals(reveals, titles):
    return [resolve_card_reference(ref, titles) or ref for ref in reveals]


def resolve_present(raw, kind, cast, player, host):
    if raw is None:
        if kind == "직전 신호":
            return list(dict.fromkeys([player, host]))
        return list(cast)
    if raw == "all":
        return list(cast)
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"present는 'all' 또는 비어 있지 않은 목록이어야 함: {raw!r}")
    mapping = {"player": player, "host": host}
    resolved = []
    for item in raw:
        name = mapping.get(item, item)
        if name not in cast:
            raise ValueError(f"present에 알 수 없는 화자 {item!r}")
        if name not in resolved:
            resolved.append(name)
    if len(resolved) == 1:
        companion = host if resolved[0] != host else player
        if companion in cast and companion != resolved[0]:
            resolved.append(companion)
    return resolved


def parse_role_entry(fact_id, entry, case, shape):
    if isinstance(entry, str):
        target, place, present = entry, None, None
    elif isinstance(entry, dict) and isinstance(entry.get("role"), str):
        target = entry["role"]
        place = entry.get("place")
        present = entry.get("present")
        if place is not None and not isinstance(place, str):
            raise ValueError(f"{fact_id}의 place는 문자열이어야 함")
        if place is not None:
            place = place.strip()
    else:
        raise ValueError(f"{fact_id}의 경위 역할 형식이 올바르지 않음: {entry!r}")

    if target.startswith("card:"):
        key = resolve_card_reference(target.removeprefix("card:"), card_titles(case["cards"]))
        if key is None:
            raise ValueError(f"{fact_id}에 사건에 없는 카드 대상 {target!r}")
        return ("card", key, place, present)
    if target in shape["intro_slots"]:
        return ("kind", target, place, present)
    raise ValueError(f"{fact_id}에 알 수 없는 경위 역할 {target!r}")


def format_clock_label(hh_mm):
    if not CLOCK_TIME_RE.fullmatch(hh_mm):
        raise ValueError(f"올바르지 않은 시각: {hh_mm!r}")
    hour, minute = map(int, hh_mm.split(":"))
    period = "저녁" if hour >= 18 else "오후" if hour >= 12 else "오전"
    minutes = " 반" if minute == 30 else f" {minute}분" if minute else ""
    return f"{period} {hour % 12 or 12}시{minutes}"


def briefing_time_label(paragraph):
    """문단 첫 시각이 장면을 열고, 뒤에 나온 시각은 장면 속 사건에 남는다."""
    clock = re.match(r"\s*(\d{1,2})시\s*(\d{1,2})분(?:\s*(무렵|쯤))?", paragraph)
    if clock is None:
        return None
    try:
        label = format_clock_label(f"{int(clock[1]):02d}:{int(clock[2]):02d}")
    except ValueError as error:
        raise ValueError(f"올바르지 않은 경위 시각: {clock[0]!r}") from error
    qualifier = " 무렵" if clock[3] == "무렵" else clock[3] or ""
    return f"{label}{qualifier}"


def chronicle_time_label(chronicle, scene_index):
    times = (
        clock for entry in chronicle
        if entry.get("source") == "scene" and entry.get("after_scene") == scene_index
        and isinstance(clock := entry.get("time"), str) and CLOCK_TIME_RE.fullmatch(clock)
    )
    earliest = min(times, default=None)
    return format_clock_label(earliest) if earliest is not None else None


def scene_intertitle(slot):
    if slot.get("continues_place") and not slot.get("v2"):
        return {}
    return {key: slot[key] for key in ("time_label", "place") if slot.get(key)}


def group_briefing(case, roles, shape):
    if not isinstance(roles, dict):
        raise ValueError("경위 역할은 경위 ID를 슬롯 이름이나 card:카드ID에 연결하는 JSON 객체여야 함")
    ids = [f"b{index}" for index in range(len(case["briefing"]))]
    if set(ids) != roles.keys():
        raise ValueError(f"경위 역할 누락 {sorted(set(ids) - roles.keys())}, 여분 {sorted(roles.keys() - set(ids))}")
    grouped = defaultdict(list)
    by_card = defaultdict(list)
    meta = {}
    for fact_id, paragraph in zip(ids, case["briefing"], strict=True):
        mode, target, place, present = parse_role_entry(fact_id, roles[fact_id], case, shape)
        meta[fact_id] = {"place": place, "present": present, "time_label": briefing_time_label(paragraph)}
        if mode == "card":
            by_card[target].append(fact_id)
        else:
            grouped[target].append(fact_id)
    return grouped, by_card, meta


def group_cards(case):
    groups = defaultdict(list)
    for key, data in case["cards"].items():
        index = data["from_debate"]
        if type(index) is not int or not 0 <= index < len(case["debates"]):
            label = data.get("title") or key
            raise ValueError(f"{label!r}의 from_debate {index!r}에 해당하는 토론이 없음")
        groups[index].append(key)
    return groups


def scene_groups(items, limits, label):
    minimum, maximum = limits
    if not 1 <= minimum <= maximum:
        raise ValueError(f"{label} 배정 범위가 올바르지 않음: {limits}")
    count = (len(items) + maximum - 1) // maximum
    if len(items) < count * minimum:
        raise ValueError(f"{label} {len(items)}개를 장면 범위 {limits}에 배정할 수 없음")
    groups = []
    start = 0
    for remaining in reversed(range(count)):
        end = min(start + maximum, len(items) - remaining * minimum)
        groups.append(items[start:end])
        start = end
    return groups


def evidence_groups(briefing, cards, by_card, shape):
    # 경위 문단과 카드의 호흡은 따로 센다. 특정 카드에 지정된 경위는 해당 카드 슬롯에 바로 붙인다.
    reveals_list = scene_groups(cards, shape["cards_per_evidence_scene"], "카드")
    generic_facts = scene_groups(briefing, shape["facts_per_scene"], "증거 확인 경위")
    pairs = []
    for facts, reveals in zip_longest(generic_facts, reveals_list, fillvalue=[]):
        attached = [fact_id for card in reveals for fact_id in by_card.get(card, ())]
        pairs.append(([*facts, *attached], reveals))
    return pairs


def min_lines_for(kind, parts, shape):
    if parts:
        return sum(part["lines"][0] for part in parts)
    return shape.get("min_lines_by_kind", {}).get(kind, 0)


def next_focus_for(slot, next_slot, debate):
    evidence_guide = EVIDENCE_HANDOFF if slot.get("v2") and "pile" in slot else ""
    if next_slot is None or next_slot["before_debate"] != slot["before_debate"]:
        focus = {"type": "debate", "speaker": debate["speaker"]}
        if evidence_guide:
            focus["guide"] = evidence_guide
        if debate.get("agenda"):
            focus["agenda"] = debate["agenda"]
        return focus
    kind = next_slot["kind"]
    notes = {
        "준비와 이동": "다음 장면의 준비와 이동으로 넘어가는 계기를 남긴다.",
        "직전 신호": "다음 장면의 사건 직전 신호로 자연스럽게 이어지게 한다.",
        "발견과 정적": "다음 장면에서 이상을 확인하러 가는 계기를 남긴다.",
        "증거 확인": "다음 장면에서 추가 기록이나 화면을 확인해야 할 이유를 남긴다. 아직 공개되지 않은 카드 이름은 미리 말하지 않는다.",
    }
    guide = notes.get(kind, "다음 장면으로 자연스럽게 이어지게 한다.")
    if evidence_guide:
        guide += " " + evidence_guide
    return {"type": "scene", "next_kind": kind, "guide": guide}


def attach_premise_reveals(case, roles, slots):
    glosses = case.get("premise_glosses", {})
    if not isinstance(glosses, dict):
        raise ValueError("premise_glosses는 전제 ID를 설명에 연결하는 객체여야 함")

    targets = defaultdict(list)
    for slot in slots:
        for key in dict.fromkeys([slot["id"], slot["kind"], *slot["introduce"]]):
            targets[key].append(slot["id"])

    by_slot = defaultdict(dict)
    resolved_glosses = {}
    references = {ref for slot in slots for ref in slot["introduce"]}

    titles = card_titles(case["cards"])

    def assign(target, entries, source):
        if not isinstance(entries, list):
            raise ValueError(f"{source}: 공개 전제는 목록이어야 함")
        if not entries:
            return
        matches = targets.get(normalize_card_ref(target, titles), [])
        if len(matches) != 1:
            raise ValueError(f"{source}: {target!r}의 장면을 하나로 확정할 수 없음 ({matches})")
        for entry in entries:
            atom = entry.get("atom") if isinstance(entry, dict) else entry
            if not isinstance(atom, str) or not atom.strip() or atom in references:
                raise ValueError(f"{source}: 올바른 전제 ID 필요 ({atom!r})")
            gloss = entry.get("gloss", glosses.get(atom)) if isinstance(entry, dict) else glosses.get(atom)
            if not isinstance(gloss, str) or not gloss.strip():
                raise ValueError(f"{source}: 전제 {atom!r}의 한국어 설명 필요")
            gloss = gloss.strip()
            if resolved_glosses.setdefault(atom, gloss) != gloss:
                raise ValueError(f"{source}: 전제 {atom!r}에 서로 다른 설명이 배정됨")
            by_slot[matches[0]][atom] = gloss

    for field in ("exposes_by_slot", "exposes_by_role"):
        mapping = case.get(field, {})
        if not isinstance(mapping, dict):
            raise ValueError(f"{field}는 장면 대상을 공개 전제에 연결하는 객체여야 함")
        for target, entries in mapping.items():
            assign(target, entries, f"{field}[{target!r}]")
    for fact_id, role in roles.items():
        if isinstance(role, dict) and "exposes" in role:
            assign(fact_id, role["exposes"], f"roles[{fact_id!r}].exposes")
    for name, card in case["cards"].items():
        if "exposes" in card:
            assign(card_ref(name), card["exposes"], f"cards[{name!r}].exposes")

    if not by_slot:
        return
    known = {}
    for slot in slots:
        slot["known"] = list(known)
        if exposed := by_slot.get(slot["id"]):
            slot["exposes"] = list(exposed)
            slot["expose_glosses"] = exposed
            slot["introduce"].extend(exposed)
        known.update(dict.fromkeys(slot["introduce"]))


def build_skeleton(case, roles, shape, cast, host):
    if not case["debates"]:
        raise ValueError("장면을 배치할 토론이 없음")
    briefing, by_card, meta = group_briefing(case, roles, shape)
    cards = group_cards(case)
    v2 = shape.get("v2", False)
    if v2 and any(index != 0 for index in cards):
        raise ValueError("v2의 모든 카드는 토론 0 전에 배치해야 함")
    if v2:
        rooms = shape["board_rooms"]
        room_ids = set(rooms) | set(rooms.values())
        for fact_id, values in meta.items():
            if values["place"] and values["place"] not in room_ids:
                raise ValueError(f"{fact_id}의 place {values['place']!r}는 말판에 없음")
        for name, card in case["cards"].items():
            if card.get("room") not in rooms:
                label = card.get("title") or name
                raise ValueError(f"{label!r}의 room {card.get('room')!r}은 말판에 없음")
    evidence = shape["evidence_kind"]
    stakes = [name for name in cast if name not in {host, case["player"]}]
    slots = []
    known = []
    remaining_cards = dict.fromkeys(case["cards"])

    for index, debate in enumerate(case["debates"]):
        group = []
        if index == 0:
            for kind in shape["intro_slots"]:
                if kind == evidence:
                    evidence_slots = evidence_groups(briefing[kind], cards[index], by_card, shape)
                    if v2 and any(not reveals for _, reveals in evidence_slots):
                        raise ValueError("증거 확인 경위는 카드가 있는 장면에 배정해야 함")
                    group.extend((kind, ids, reveals) for ids, reveals in (
                        evidence_slots if v2 else evidence_slots or [([], [])]
                    ))
                elif v2 and kind == shape["stakes_kind"]:
                    group.append((kind, briefing[kind], []))
                else:
                    paragraphs = scene_groups(briefing[kind], shape["facts_per_scene"], kind)
                    group.extend((kind, ids, []) for ids in paragraphs or [[]])
        else:
            group.extend((evidence, ids, reveals) for ids, reveals in evidence_groups([], cards[index], by_card, shape))
        for position, (kind, ids, reveals) in enumerate(group):
            for card in reveals:
                del remaining_cards[card]
            introduce = [*ids, *map(card_ref, reveals)]
            parts = shape["parts_by_kind"].get(kind, [])
            first_meta = next((meta[fid] for fid in ids if fid in meta), {})
            place = first_meta.get("place") or ""
            present = resolve_present(first_meta.get("present"), kind, cast, case["player"], host)
            at_table = kind == shape["stakes_kind"]
            time_label = first_meta.get("time_label")
            if time_label is None and index == 0 and not at_table and kind != evidence:
                time_label = chronicle_time_label(case.get("chronicle") or (), len(slots))
            v2_fields = {}
            if v2:
                room = case["cards"][reveals[0]]["room"] if reveals else None
                place = rooms.get(room or place or case["table"]["start_room"], place)
                time_label = "수사 중" if room else time_label or "사건 당일"
                minimum, maximum = shape["line_bounds"].get(kind, (min_lines_for(kind, parts, shape), None))
                v2_fields = {
                    "v2": True,
                    "max_lines": maximum,
                    "min_lines": minimum,
                }
                if room:
                    v2_fields["pile"] = {"room": room}
            slots.append({
                "id": f"d{index}-{position}",
                "before_debate": index,
                "kind": kind,
                "place": place,
                "time_label": time_label,
                "continues_place": bool(slots and place and slots[-1]["place"] == place
                                        and slots[-1]["at_table"] == at_table),
                "present": present,
                "at_table": at_table,
                "parts": parts,
                "min_lines": min_lines_for(kind, parts, shape),
                "introduce": introduce,
                "known": known.copy(),
                # Only the cards still ahead. The truth and the debates' words stay out of the writer's prompt:
                # naming the culprit to the writer tilts every line they give that person.
                "forbidden": list(map(card_ref, remaining_cards)),
                "reveals": reveals,
                "last_speaker": debate["speaker"] if position == len(group) - 1 else None,
                "stakes": stakes if kind == shape["stakes_kind"] else [],
                "facts_per_scene": shape["facts_per_scene"],
                "detective_thoughts_per_scene": shape["detective_thoughts_per_scene"],
                **v2_fields,
            })
            known.extend(introduce)

    attach_premise_reveals(case, roles, slots)
    for i, slot in enumerate(slots):
        next_slot = slots[i + 1] if i + 1 < len(slots) else None
        slot["next_focus"] = next_focus_for(slot, next_slot, case["debates"][slot["before_debate"]])
    return slots


def attach_intertitles(case, slots):
    remaining = {slot["id"]: slot for slot in slots}
    scenes = []
    for scene in case["scenes"]:
        slot_id = scene.get("slot")
        if slot_id not in remaining:
            raise ValueError(f"장면의 슬롯이 없거나 중복됨: {slot_id!r}")
        fields = {key: value for key, value in scene.items() if key not in {"time_label", "place"}}
        scenes.append({**fields, **scene_intertitle(remaining.pop(slot_id))})
    return {**case, "scenes": scenes}


def input_parser(description):
    parser = argparse.ArgumentParser(description=description)
    add_input_arguments(parser)
    return parser


def add_input_arguments(parser, *, require_pack=False):
    parser.add_argument("case", type=Path)
    parser.add_argument("--roles", type=Path, help="Separate file containing scene roles")
    parser.add_argument("--v2", action="store_true")
    parser.add_argument("--pack", type=Path, required=require_pack)


def read_roles(case, args):
    if args.roles is not None:
        return read_json(args.roles)
    if args.v2 and "roles" in case:
        return case["roles"]
    raise ValueError("--roles 또는 v2 사건의 roles가 필요함")


def main():
    parser = input_parser(__doc__)
    args = parser.parse_args()
    try:
        case = read_json(args.case)
        shape = load_shape(v2=args.v2, pack_dir=args.pack)
        cast, host = load_cast(shape)
        if args.v2:
            cast = [name for name in cast if name in seated_names(case, shape)]
        slots = build_skeleton(case, read_roles(case, args), shape, cast, host)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    rows = (json.dumps(slot, ensure_ascii=False) for slot in slots)
    print("[\n  " + ",\n  ".join(rows) + "\n]")


if __name__ == "__main__":
    main()
