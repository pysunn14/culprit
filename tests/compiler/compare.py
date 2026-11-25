"""계산한 장면 뼈대와 기존 장면을 토론 구간별로 나란히 보여 준다."""

from itertools import zip_longest

from culprit.compiler.case_v2_checks import card_titles
from culprit.compiler.skeleton import build_skeleton, card_ref, input_parser, load_cast, load_shape, normalize_reveals, read_json, read_roles, seated_names


def listing(values):
    return ", ".join(values) or "-"


def describe_slot(slot, titles):
    if not slot:
        return "-"
    revealed = set(map(card_ref, slot["reveals"]))
    briefing = [ref for ref in slot["introduce"] if ref not in revealed]
    parts = ", ".join(f"{part['name']} {part['lines'][0]}~{part['lines'][1]}줄" for part in slot["parts"])
    bits = [f"{slot['id']} {slot['kind']}"]
    if briefing:
        bits.append(f"경위 {listing(briefing)}")
    if parts:
        bits.append(parts)
    if slot["reveals"]:
        bits.append(f"카드 {listing(titles[key] for key in slot['reveals'])}")
    return " / ".join(bits)


def describe_scene(entry, titles):
    if not entry:
        return "-"
    index, scene = entry
    cards = normalize_reveals(scene.get("reveals", []), titles)
    return f"{index} {scene['title']} ({len(scene['lines'])}줄) / 공개 {listing(titles.get(key, key) for key in cards)}"


def scene_pairs(slots, scenes):
    by_slot = {scene["slot"]: (index, scene) for index, scene in scenes if isinstance(scene.get("slot"), str)}
    if len(by_slot) == len(scenes) and by_slot.keys() <= {slot["id"] for slot in slots}:
        yield from ((slot, by_slot.get(slot["id"])) for slot in slots)
        return

    if not any(slot["reveals"] for slot in slots) and not any(scene.get("reveals") for _, scene in scenes):
        yield from zip_longest(slots, scenes)
        return

    for evidence in (False, True):
        selected_slots = [slot for slot in slots if bool(slot["reveals"]) == evidence]
        selected_scenes = [entry for entry in scenes if bool(entry[1].get("reveals")) == evidence]
        yield from zip_longest(selected_slots, selected_scenes)


def comparison(case, slots):
    titles = card_titles(case["cards"])
    report = [f"{case['title']} 장면 비교",
              f"뼈대 {len(slots)}개 | 실제 {len(case['scenes'])}개",
              "슬롯 표기가 없는 구간은 경위와 카드 공개 장면을 나눠 각각 순서대로 배치함"]
    differences = []
    for debate in range(len(case["debates"])):
        planned = [slot for slot in slots if slot["before_debate"] == debate]
        actual = [(index, scene) for index, scene in enumerate(case["scenes"]) if scene["before_debate"] == debate]
        if not (planned or actual):
            continue
        report.append(f"\n토론 {debate} 전 ({len(planned)}개 ↔ {len(actual)}개) | 뼈대 ↔ 실제")
        for slot, entry in scene_pairs(planned, actual):
            report.append(f"{describe_slot(slot, titles)} | {describe_scene(entry, titles)}")

        if len(planned) != len(actual):
            differences.append(f"토론 {debate} 전 장면 수 {len(planned)}개 ↔ {len(actual)}개")
        planned_cards = [slot["reveals"] for slot in planned if slot["reveals"]]
        actual_cards = [normalize_reveals(scene["reveals"], titles) for _, scene in actual if scene.get("reveals")]
        if planned_cards != actual_cards:
            differences.append(f"토론 {debate} 전 카드 묶음이나 순서가 다름 (뼈대 {len(planned_cards)}개, 실제 {len(actual_cards)}개)")
        if planned and actual:
            expected = planned[-1]["last_speaker"]
            last_lines = actual[-1][1]["lines"]
            speaker = last_lines[-1][0] if last_lines else None
            if expected != speaker:
                differences.append(f"토론 {debate} 전 마지막 화자 {expected or '-'} ↔ {speaker or '-'}")

    missing_slots = sum("slot" not in scene for scene in case["scenes"])
    missing_refs = sum("line_refs" not in scene for scene in case["scenes"])
    if missing_slots:
        differences.append(f"실제 장면 {missing_slots}개에 슬롯 표기가 없어 대응과 발견 구획을 확인할 수 없음")
    if missing_refs:
        differences.append(f"실제 장면 {missing_refs}개에 줄별 참조가 없어 사실 배치를 확인할 수 없음")
    return "\n".join([*report, "\n차이", *(differences or ["없음"])])


def main():
    parser = input_parser(__doc__)
    args = parser.parse_args()
    try:
        case = read_json(args.case)
        shape = load_shape(v2=args.v2, pack_dir=args.pack)
        cast, host = load_cast(shape)
        if args.v2:
            seats = seated_names(case, shape)
            cast = [name for name in cast if name in seats]
        slots = build_skeleton(case, read_roles(case, args), shape, cast, host)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(comparison(case, slots))


if __name__ == "__main__":
    main()
