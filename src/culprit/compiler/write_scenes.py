"""사건 뼈대를 토론 구간별 대사로 쓴다."""

import argparse
import fcntl
import hashlib
import json
import sys
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from culprit import llm
from culprit.llm import ModelError
from .case_v2_checks import card_titles
from .pipeline_support import effort_argument, model_arguments, run_recorded_model, settings_for
from .scene_check import Finding, check_scenes
from .scene_prompt import load_voices, section_prompt
from .skeleton import (
    HERE, add_input_arguments, build_skeleton, load_shape, normalize_card_ref, normalize_reveals, read_json, read_roles,
    scene_groups, scene_intertitle, seated_names,
)

MAX_REPAIRS = 2

STRING = {"type": "string"}
STRINGS = {"type": "array", "items": STRING}
TURN_ROLES = ["anchor", "question", "fact", "meaning", "banter", "handoff"]
TURN_SCHEMA = {
    "type": "object",
    "required": ["speaker", "role", "text", "refs", "effect"],
    "additionalProperties": False,
    "properties": {
        "speaker": STRING,
        "role": {"type": "string", "enum": TURN_ROLES},
        "text": STRING,
        "refs": STRINGS,
        "effect": {"anyOf": [{"type": "string", "enum": ["discovery"]}, {"type": "null"}]},
    },
}
OUTPUT_SCENE_FIELDS = {
    "title": STRING,
    "slot": STRING,
    "turns": {"type": "array", "items": TURN_SCHEMA, "minItems": 1},
    "reveals": STRINGS,
}
SECTION_SCHEMA = {
    "type": "object",
    "required": ["scenes", "carryover"],
    "additionalProperties": False,
    "properties": {
        "scenes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": OUTPUT_SCENE_FIELDS,
                "required": list(OUTPUT_SCENE_FIELDS),
                "additionalProperties": False,
            },
        },
        "carryover": STRINGS,
    },
}


def run_model(prompt, schema, call_dir, settings, heartbeat):
    return llm.run_model(prompt, schema, call_dir, settings, heartbeat)


def split_sections(slots, shape, debate_count):
    if shape.get("v2"):
        if any(slot["before_debate"] != 0 for slot in slots):
            raise ValueError("모든 v2 장면은 토론 0 전에 배치해야 함")
        sections = {"intro-discovery": [slot for slot in slots if not slot.get("pile")]}
        evidence = [slot for slot in slots if slot.get("pile")]
        for i, group in enumerate(scene_groups(evidence, shape["evidence_per_section"], "증거 장면"), 1):
            sections[f"investigation-{i}"] = group
        return sections
    sections = {f"before-debate{i}": [] for i in range(debate_count)}
    for slot in slots:
        sections[f"before-debate{slot['before_debate']}"].append(slot)
    return sections


def select_slots(slots, selectors, titles=None):
    slot_ids = {slot["id"] for slot in slots}
    selected = set()
    unmatched = []
    for selector in selectors:
        index = selector.removeprefix("scene:")
        if selector in slot_ids:
            matches = {selector}
        elif index.isdecimal():
            position = int(index)
            matches = {slots[position]["id"]} if position < len(slots) else set()
        elif selector.startswith("card:"):
            ref = normalize_card_ref(selector, titles or {})
            key = ref.removeprefix("card:")
            matches = {
                slot["id"] for slot in slots if key in slot["reveals"] or ref in slot["introduce"]
            }
        else:
            matches = set()
        if not matches:
            unmatched.append(repr(selector))
        selected.update(matches)
    if unmatched:
        raise ValueError("--only-slot에 일치하는 장면이 없음 " + ", ".join(unmatched))
    return selected


def list_slots(sections, titles):
    indexed = ((name, slot) for name, slots in sections.items() for slot in slots)
    for index, (name, slot) in enumerate(indexed):
        at_table = "true" if slot["at_table"] else "false"
        reveals = ", ".join(titles[key] for key in slot["reveals"]) or "-"
        introduce = ", ".join(slot["introduce"]) or "-"
        print(f"{index} | {slot['id']} | {name} | place={slot['place'] or '-'} | at_table={at_table}"
              f" | reveals={reveals} | introduce={introduce}")


def existing_slot_scenes(case, slots, selected):
    rows = case.get("scenes")
    if not isinstance(rows, list) or not rows:
        raise ValueError("--only-slot에는 입력 사건의 기존 장면(scenes)이 필요함")
    fixed = {}
    for scene in rows:
        slot_id = scene.get("slot") if isinstance(scene, dict) else None
        if not isinstance(slot_id, str):
            raise ValueError(f"기존 장면에 슬롯 ID가 필요함 ({slot_id!r})")
        if slot_id in selected:
            continue
        if slot_id in fixed:
            raise ValueError(f"선택하지 않은 장면 {slot_id} | 기존 장면이 중복됨")
        fixed[slot_id] = scene
    expected = {slot["id"] for slot in slots} - selected
    if missing := expected - fixed.keys():
        raise ValueError("선택하지 않은 슬롯의 기존 장면이 없음 " + ", ".join(sorted(missing)))
    if unexpected := fixed.keys() - expected:
        raise ValueError("기존 장면에 알 수 없는 슬롯이 있음 " + ", ".join(sorted(unexpected)))
    for slot_id, scene in fixed.items():
        refs = scene.get("line_refs")
        exposes = scene.get("exposes", [])
        if not (type(scene.get("before_debate")) is int
                and isinstance(scene.get("title"), str)
                and isinstance(scene.get("lines"), list)
                and isinstance(scene.get("reveals"), list)
                and all(isinstance(name, str) for name in scene["reveals"])
                and isinstance(exposes, list)
                and all(isinstance(atom, str) for atom in exposes)
                and isinstance(refs, list)
                and all(isinstance(row, list) and all(isinstance(ref, str) for ref in row) for row in refs)):
            raise ValueError(f"선택하지 않은 장면 {slot_id} | 기존 장면 형식이 올바르지 않음")
    return fixed


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temp:
        temporary = Path(temp.name)
        try:
            json.dump(data, temp, ensure_ascii=False, indent=2)
            temp.write("\n")
            temp.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def unpack_scene_lines(scene):
    if "turns" in scene:
        turns = scene["turns"]
        if not (isinstance(turns, list) and turns and all(
            isinstance(t, dict)
            and isinstance(t.get("speaker"), str)
            and isinstance(t.get("role"), str)
            and isinstance(t.get("text"), str)
            and isinstance(t.get("refs"), list)
            and all(isinstance(r, str) for r in t["refs"])
            for t in turns
        )):
            return None, None, None, None
        lines = [[t["speaker"], t["text"]] for t in turns]
        line_refs = [t["refs"] for t in turns]
        line_roles = [t["role"] for t in turns]
        beats = [
            {"line": index, "effect": "discovery", "label": "사건 발생"}
            for index, turn in enumerate(turns) if turn.get("effect") == "discovery"
        ]
        return lines, line_refs, line_roles, beats
    refs = scene.get("line_refs")
    if (isinstance(scene.get("lines"), list) and scene["lines"] and isinstance(refs, list)
            and all(isinstance(row, list) and all(isinstance(ref, str) for ref in row) for row in refs)):
        return scene["lines"], refs, scene.get("line_roles"), scene.get("beats", [])
    return None, None, None, None


def pack_repair_draft(scene):
    roles = scene.get("line_roles") or ["banter"] * len(scene["lines"])
    discoveries = {beat["line"] for beat in scene.get("beats") or () if beat["effect"] == "discovery"}
    return {
        "slot": scene["slot"],
        "title": scene["title"],
        "turns": [
            {"speaker": pair[0], "role": role, "text": pair[1], "refs": refs,
             "effect": "discovery" if index in discoveries else None}
            for index, (pair, role, refs) in enumerate(zip(scene["lines"], roles, scene["line_refs"]))
        ],
        "reveals": scene["reveals"],
    }


def draft_scenes(output, slots, titles=None, *, model_output=False):
    expected = {slot["id"]: slot for slot in slots}
    drafts = {}
    problems = []
    rows = output.get("scenes") if isinstance(output, dict) else None
    if not isinstance(rows, list):
        return {}, [(None, Finding("응답 형식", None, None, "scenes 배열이 없음"))]
    for scene in rows:
        slot_id = scene.get("slot") if isinstance(scene, dict) else None
        if not isinstance(slot_id, str) or slot_id not in expected:
            problems.append((None, Finding("슬롯", None, None, f"요청에 없는 슬롯 {slot_id!r}")))
            continue
        if slot_id in drafts:
            problems.append((slot_id, Finding("슬롯", None, None, f"중복 슬롯 {slot_id!r}")))
            continue
        if model_output and "turns" not in scene:
            problems.append((slot_id, Finding("응답 형식", None, None, "turns 배열이 없음")))
            continue
        lines, line_refs, line_roles, beats = unpack_scene_lines(scene)
        if not (isinstance(scene.get("title"), str) and lines is not None and line_refs is not None
                and isinstance(scene.get("reveals"), list)
                and all(isinstance(card, str) for card in scene["reveals"])):
            problems.append((slot_id, Finding("응답 형식", None, None, "장면 필드가 없거나 형식이 맞지 않음")))
            continue
        reveals = scene["reveals"]
        if titles is not None:
            reveals = normalize_reveals(reveals, titles)
            line_refs = [[normalize_card_ref(ref, titles) for ref in row] for row in line_refs]
        slot = expected[slot_id]
        # Saved scenes can predate turn effects. Keep their stored beats as-is.
        if "turns" in scene:
            for index, turn in enumerate(scene["turns"]):
                if model_output and "effect" not in turn:
                    problems.append((slot_id, Finding("응답 형식", None, index, "effect 필드가 없음")))
                elif turn.get("effect") not in (None, "discovery"):
                    problems.append((slot_id, Finding(
                        "응답 형식", None, index, 'effect는 "discovery" 또는 null이어야 함',
                    )))
            if slot.get("kind") == "발견과 정적" or slot.get("role") == "발견과 정적":
                if len(beats) != 1:
                    problems.append((slot_id, Finding(
                        "발견 효과", None, None, f'"discovery" 태그가 한 개여야 함 (현재 {len(beats)}개)',
                    )))
                elif len(lines) > 3 and beats[0]["line"] < 3:
                    problems.append((slot_id, Finding(
                        "발견 효과", None, beats[0]["line"], '접근 3줄 뒤에 "discovery" 태그를 붙여야 함',
                    )))
            elif beats:
                problems.append((slot_id, Finding(
                    "발견 효과", None, beats[0]["line"], '"discovery" 태그는 발견과 정적 슬롯에만 허용됨',
                )))
        entry = {
            "before_debate": slot["before_debate"],
            "title": scene["title"],
            **scene_intertitle(slot),
            "slot": slot_id,
            "lines": lines,
            "line_refs": line_refs,
            "reveals": reveals,
        }
        if slot["at_table"]:
            entry["at_table"] = True
        if pile := slot.get("pile"):
            entry["pile"] = dict(pile)
        if exposes := slot.get("exposes"):
            entry["exposes"] = list(exposes)
        if line_roles is not None:
            entry["line_roles"] = line_roles
        if beats:
            entry["beats"] = beats
        drafts[slot_id] = entry
    for slot_id in expected:
        if slot_id not in drafts:
            problems.append((slot_id, Finding("슬롯", None, None, f"슬롯 {slot_id}의 장면이 없음")))
    return drafts, problems


def extract_carryover(output):
    if not isinstance(output, dict):
        return []
    raw = output.get("carryover")
    if isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        return [item.strip() for item in raw if item.strip()]
    return []


def ordered_scenes(slots, drafts):
    return [drafts[slot["id"]] for slot in slots if slot["id"] in drafts]


def target_context(slots, targets, drafts, earlier):
    positions = [slots.index(target) for target in targets]
    first = positions[0]
    gaps = {
        slots[end]["id"]: scenes
        for start, end in zip(positions, positions[1:])
        if (scenes := ordered_scenes(slots[start + 1:end], drafts))
    }
    return {
        "earlier": [*earlier, *ordered_scenes(slots[:first], drafts)],
        "include_transition": first == 0,
        "preserved_before": gaps,
    }


def section_findings(case, slots, shape, cast, host, scenes, earlier):
    findings = check_scenes({**case, "scenes": scenes}, slots, shape, cast, host=host, earlier=earlier)
    return [(scenes[f.scene]["slot"] if f.scene is not None else None, f) for f in findings]


def finding_lines(problems):
    return [f"{slot or '구간'} {finding}" for slot, finding in problems]


def fixed_scene_failures(problems, selected):
    return [
        f"선택하지 않은 장면 {slot} | {finding}"
        for slot, finding in problems if slot is not None and slot not in selected
    ]


def section_summary(name, started, problems):
    skipped = sum(finding.skipped for _, finding in problems)
    suffix = f"실패 {len(problems) - skipped} / 확인 안 함 {skipped}"
    print(f"{name} {time.monotonic() - started:.1f}초 | {suffix}", flush=True)


def write_section(case, name, slots, shape, voices, earlier, carryover, section_dir, settings, *,
                  existing=None, editorial_note=None):
    cast = [person["short_name"] for person in voices["people"]]
    host = voices["host"]
    titles = card_titles(case["cards"])
    section_dir.mkdir(parents=True, exist_ok=True)
    number = max((int(path.name) for path in section_dir.iterdir() if path.name.isdecimal()), default=0)
    started = time.monotonic()
    drafts = {slot["id"]: existing[slot["id"]] for slot in slots if existing is not None and slot["id"] in existing}
    editable = [slot for slot in slots if slot["id"] not in drafts]
    editable_ids = {slot["id"] for slot in editable}
    target = editable
    section_carryover = []
    repair = None
    for attempt in range(MAX_REPAIRS + 1):
        number += 1
        call_dir = section_dir / str(number)
        call_dir.mkdir()
        context = {"earlier": earlier} if existing is None else target_context(slots, target, drafts, earlier)
        prompt = section_prompt(case, name, target, shape, voices, repair=repair, carryover=carryover,
                                editorial_note=editorial_note, **context)

        def heartbeat(elapsed):
            print(f"{name} 호출 {number} 진행 중 {elapsed:.1f}초", flush=True)

        try:
            result = run_recorded_model(prompt, SECTION_SCHEMA, call_dir, settings, heartbeat, run_model=run_model)
        except (ModelError, OSError) as error:
            problems = [(None, Finding("모델 호출", None, None, str(error)))]
            break

        replacements, problems = draft_scenes(result.output, target, titles, model_output=True)
        drafts.update(replacements)
        notes = extract_carryover(result.output)
        if notes:
            section_carryover = notes
        scenes = ordered_scenes(slots, drafts)
        problems += section_findings(case, slots, shape, cast, host, scenes, earlier)
        if not problems:
            break
        failures = fixed_scene_failures(problems, editable_ids)
        repairable = [(slot, finding) for slot, finding in problems if slot is None or slot in editable_ids]
        # A broken replacement can cause a later scene to reference evidence that has not yet been revealed.
        if failures and (attempt == MAX_REPAIRS or not any(slot is not None for slot, _ in repairable)):
            raise ValueError("\n".join(failures))
        for line in finding_lines(problems):
            print(f"{name} 호출 {number} | {line}", flush=True)
        if attempt < MAX_REPAIRS:
            failing = {slot for slot, _ in repairable}
            target = [slot for slot in editable if None in failing or slot["id"] in failing]
            repair = {
                "findings": finding_lines(repairable),
                "drafts": [pack_repair_draft(scene) for scene in ordered_scenes(target, drafts)],
            }

    if problems and problems[0][1].rule == "모델 호출":
        print(f"{name} 호출 {number} | {finding_lines(problems)[0]}", flush=True)
    section_summary(name, started, problems)
    return ordered_scenes(slots, drafts), section_carryover, not problems


def case_key(case):
    body = {key: value for key, value in case.items() if key != "scenes"}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False).encode("utf-8")).hexdigest()


def load_saved(key, sections, selected, root, titles):
    saved = {}
    saved_carryover = {}
    for name in sections:
        checkpoint = root / name / "section.json"
        if name in selected or not checkpoint.is_file():
            continue
        entry = read_json(checkpoint)
        if entry["case_key"] != key:
            raise ValueError(f"{name} 저장본의 사건 본체가 입력과 다름")
        drafts, problems = draft_scenes(entry, sections[name], titles)
        scenes = ordered_scenes(sections[name], drafts)
        if problems:
            raise ValueError(f"{name} 저장본 오류: " + "; ".join(finding_lines(problems)))
        saved[name] = scenes
        saved_carryover[name] = extract_carryover(entry)
    return saved, saved_carryover


def generate(case, sections, selected, shape, voices, root, settings, out, *, pack_dir=None, editorial_note=None):
    key = case_key(case)
    results, carryovers = load_saved(key, sections, selected, root, card_titles(case["cards"]))
    names = list(sections)
    for name in names[:max(names.index(name) for name in selected)]:
        if name not in selected and name not in results:
            raise ValueError(f"{name}의 선행 구간 저장본이 없음. --only에 포함해야 함")

    earlier = []
    carryover = []
    success = True
    cast = [person["short_name"] for person in voices["people"]]
    for name, slots in sections.items():
        if name in selected:
            scenes, notes, success = write_section(
                case, name, slots, shape, voices, earlier, carryover, root / name, settings,
                editorial_note=editorial_note,
            )
            results[name] = scenes
            carryovers[name] = notes
            if not success:
                break
            write_json(root / name / "section.json", {"case_key": key, "scenes": scenes, "carryover": notes})
        elif name in results:
            problems = section_findings(case, slots, shape, cast, voices["host"], results[name], earlier)
            if problems:
                raise ValueError(f"{name} 저장본 검사 실패 | " + " / ".join(finding_lines(problems)))
        earlier.extend(results.get(name, []))
        carryover = carryovers.get(name, [])

    scenes = [scene for name in sections for scene in results.get(name, [])]
    if shape.get("v2"):
        if not success:
            return 1
        if sections.keys() - results.keys():
            print("전체 장면이 모이면 사건 파일을 저장합니다.", flush=True)
            return 0
        candidate = {**case, "scenes": scenes}
        slots = [slot for chunk in sections.values() for slot in chunk]
        findings = check_scenes(candidate, slots, shape, cast, host=voices["host"], v2=True, pack_dir=pack_dir)
        if findings:
            raise ValueError("장면 최종 검사 실패\n" + "\n".join(map(str, findings)))
    else:
        debates = [{key: value for key, value in debate.items() if key != "hint"} for debate in case["debates"]]
        candidate = {**case, "debates": debates, "scenes": scenes}
    write_json(out, candidate)
    return int(not success)


def generate_slots(case, sections, selected, existing, shape, voices, root, settings, out, *,
                   v2=False, pack_dir=None, editorial_note=None):
    scenes = []
    carryover = []
    slots_in_order = []
    for name, slots in sections.items():
        slots_in_order.extend(slots)
        if any(slot["id"] in selected for slot in slots):
            chunk, carryover, success = write_section(
                case, name, slots, shape, voices, scenes, carryover, root / "slots" / name, settings,
                existing=existing, editorial_note=editorial_note,
            )
            if not success:
                return 1
        else:
            chunk = ordered_scenes(slots, existing)
            carryover = []
        scenes.extend(chunk)
    candidate = {**case, "scenes": scenes}
    cast = [person["short_name"] for person in voices["people"]]
    findings = check_scenes(candidate, slots_in_order, shape, cast, host=voices["host"], v2=v2, pack_dir=pack_dir)
    if findings:
        problems = [(scenes[f.scene]["slot"] if f.scene is not None else None, f) for f in findings]
        messages = fixed_scene_failures(problems, selected) or finding_lines(problems)
        raise ValueError("장면 최종 검사 실패\n" + "\n".join(messages))
    write_json(out, candidate)
    return 0


def dry_run(case, sections, selected, shape, voices, root, *, editorial_note=None):
    saved, carryovers = load_saved(case_key(case), sections, selected, root, card_titles(case["cards"]))
    if shape.get("v2"):
        print("=== scenes schema ===\n" + json.dumps(SECTION_SCHEMA, ensure_ascii=False, indent=2))
    earlier = []
    carryover = []
    pending = []
    for name, slots in sections.items():
        if name in selected:
            prompt = section_prompt(case, name, slots, shape, voices, earlier, pending, carryover=carryover,
                                    editorial_note=editorial_note)
            print(f"=== {name} ({len(prompt)} characters) ===\n{prompt}\n")
        if name in saved:
            earlier.extend(saved[name])
            carryover = carryovers.get(name, [])
        else:
            pending.extend(ref for slot in slots for ref in slot["introduce"])


def dry_run_slots(case, sections, selected, existing, shape, voices, *, editorial_note=None):
    if shape.get("v2"):
        print("=== scenes schema ===\n" + json.dumps(SECTION_SCHEMA, ensure_ascii=False, indent=2))
    earlier = []
    pending = []
    for name, slots in sections.items():
        targets = [slot for slot in slots if slot["id"] in selected]
        if targets:
            context = target_context(slots, targets, existing, earlier)
            prompt = section_prompt(case, name, targets, shape, voices, pending=pending,
                                    editorial_note=editorial_note, **context)
            print(f"=== {name} ({len(prompt)} characters) ===\n{prompt}\n")
        earlier.extend(ordered_scenes(slots, existing))
        pending.extend(ref for slot in targets for ref in slot["introduce"])


def prepare_v2(case, pack_dir, roles=None):
    shape = load_shape(v2=True, pack_dir=pack_dir)
    voices = load_voices(shape)
    seats = seated_names(case, shape)
    voices["people"] = [person for person in voices["people"] if person["short_name"] in seats]
    cast = [person["short_name"] for person in voices["people"]]
    roles = case["roles"] if roles is None else roles
    slots = build_skeleton(case, roles, shape, cast, voices["host"])
    return shape, voices, slots


def add_arguments(parser, *, require_pack=False):
    add_input_arguments(parser, require_pack=require_pack)
    parser.add_argument("--out", type=Path, help="Output case JSON (required when rewriting scenes)")
    model_arguments(parser)
    effort_argument(parser, default="medium")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--only", action="extend", nargs="+", help="Rewrite the named scene sections")
    target.add_argument("--only-slot", action="extend", nargs="+",
                        help="Select by slot ID, zero-based scene number (scene:7), or card ID or title (card:c1).")
    parser.add_argument("--list-slots", action="store_true", help="List scene numbers and slot IDs")
    parser.add_argument("--note", type=str, help="Editing directions for the model")


def run(args):
    if not args.list_slots and args.out is None:
        args.command_parser.error("--out is required when rewriting scenes")
    try:
        if not args.list_slots and args.out.resolve() in {
            path.resolve() for path in (args.case, args.roles) if path is not None
        }:
            raise ValueError("--out은 사건 및 역할 입력과 다른 파일이어야 함")
        case = read_json(args.case)
        roles = read_roles(case, args)
        if args.v2:
            shape, voices, slots = prepare_v2(case, args.pack, roles)
        else:
            shape = load_shape(pack_dir=args.pack)
            voices = load_voices(shape)
            cast = [person["short_name"] for person in voices["people"]]
            slots = build_skeleton(case, roles, shape, cast, voices["host"])
        sections = split_sections(slots, shape, len(case["debates"]))
        if args.list_slots:
            list_slots(sections, card_titles(case["cards"]))
            return 0
        slot_targets = bool(args.only_slot)
        if slot_targets:
            selected = select_slots(slots, args.only_slot, card_titles(case["cards"]))
        else:
            selected = set(args.only or sections)
            if unknown := selected - sections.keys():
                raise ValueError(f"--only has unknown sections: {', '.join(sorted(unknown))}")
            if args.only and case.get("scenes") and getattr(args, "rewrite", False):
                slot_targets = True
                selected = {slot["id"] for name in selected for slot in sections[name]}
        if slot_targets:
            existing = existing_slot_scenes(case, slots, selected)
            if args.dry_run:
                dry_run_slots(case, sections, selected, existing, shape, voices, editorial_note=args.note)
                return 0
        if args.dry_run and not args.model:
            args.model = "dry-run"
        settings = settings_for(args)
        root = settings.home.resolve() / "compiler" / args.case.stem
        if args.v2:
            root = root / "v2" / case_key(case)
        if args.dry_run:
            dry_run(case, sections, selected, shape, voices, root, editorial_note=args.note)
            return 0
        root.mkdir(parents=True, exist_ok=True)
        with (root / "run.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if slot_targets:
                return generate_slots(case, sections, selected, existing, shape, voices, root, settings, args.out,
                                      v2=args.v2,
                                      pack_dir=(HERE / shape["pack"]) if args.v2 else args.pack,
                                      editorial_note=args.note)
            return generate(case, sections, selected, shape, voices, root, settings, args.out,
                            pack_dir=(HERE / shape["pack"]) if args.v2 else None, editorial_note=args.note)
    except (OSError, ValueError, KeyError, ModelError) as error:
        print(f"실패 | {error}", file=sys.stderr)
        return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="Rewrite investigation scenes")
    add_arguments(parser)
    args = parser.parse_args(argv)
    args.command_parser = parser
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
