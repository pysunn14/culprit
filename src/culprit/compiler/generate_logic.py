"""수사와 토론에서 검증할 사건 설계도를 생성한다."""

import argparse
import json
import re
import sys
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from culprit import llm
from culprit.board import verify_board
from culprit.pack import PersonRole, load_pack

from .case_v2_checks import CARD_KINDS
from .pipeline_support import (
    BOARD_CONNECTIONS_RULE, array_schema, board_connections, check_case, effort_argument, exit_failure, json_text,
    model_arguments, nullable, object_schema, preview, request, require_pass, run_directory,
    settings_for, string_enum, summarize_run_stats,
)
from .check_c2 import COUNTER_TYPES
from .phase4_contracts import (
    CARD_REF, COMPILE_PATCH_INSTRUCTIONS, T4_PATCH_INSTRUCTIONS, blueprint_contract, compile_contract,
    compile_patch_schema, decode_logic, named_records, schema_failures, t4_patch_schema,
)
from .phase4_logic import (
    T4_REPLACEMENT_LOCATIONS, Diagnostics, action_requirement_failures, check_blueprint, debate_dead_fact,
    diagnose_compiled, normalize_blueprint_card_ids, normalize_to_card_ids, prune_t4_deterministic,
    survivor_worlds, t4_replacement_fields,
)
from .skeleton import load_shape, read_json
from .write_scenes import write_json

LEGACY_MAX_REPAIRS = 2
MAX_BLUEPRINT_REPAIRS = 2
MAX_BLUEPRINT_ATTEMPTS = 2
MAX_REPAIRS = 4
MAX_PATCH_FAILURES = 2
MAX_T4_REPAIRS = 2
TEXT = {"type": "string", "minLength": 1}
STRING = {"type": "string"}


def scenario_emblems(pack):
    index = pack.directory / "scenarios" / "index.json"
    try:
        catalog = read_json(index)
    except FileNotFoundError:
        return {}
    if not isinstance(catalog, dict) or not isinstance(catalog.get("emblems"), list):
        raise ValueError(f"{index}: emblems 배열 필요")
    emblems = {}
    for entry in catalog["emblems"]:
        emblem_id = entry.get("id") if isinstance(entry, dict) else None
        if isinstance(emblem_id, str) and pack.scenario_art_path(emblem_id) is not None:
            emblems[emblem_id] = {key: entry[key] for key in ("name", "mood", "tags") if key in entry}
    return emblems


def logic_contract(pack_dir, debates=3, theme=None):
    directory = Path(pack_dir)
    pack = load_pack(directory)
    table = read_json(directory / "table_setting.json")
    shape = load_shape()
    people = []
    for person in pack.people:
        sheet = read_json(directory / "characters" / f"{person.id}.json")
        people.append({"id": person.id, "cast": person.role == PersonRole.CAST,
                       **{key: sheet[key] for key in ("short_name", "name", "profile") if key in sheet}})
    cast = {person["id"]: person["short_name"] for person in people if person["cast"]}
    player = cast[pack.table_setting.player]
    speakers = set(cast.values()) - {player}
    if not 1 <= debates <= len(speakers):
        raise ValueError(f"--debates는 1–{len(speakers)} 사이여야 함")
    rooms = {place.id: place.name for place in pack.places}
    catalog = read_json(directory / "items" / "index.json")
    pictures = {entry["file"]: entry.get("tags", []) for entry in catalog["pictures"]}
    arts = {item.id: pictures[item.art or item.id] for item in pack.items
            if (item.art or item.id) in pictures and pack.item_image_path(item.id)}
    if len(rooms) < 4 or not arts:
        raise ValueError("팩에 말판 방 4곳 이상과 등록된 아이템 그림이 필요함")
    room = string_enum(rooms)
    person = string_enum(pack.ids("person"))
    rules = array_schema(object_schema(id=TEXT, asp=TEXT), 1)
    card = object_schema(
        title=TEXT, from_debate={"type": "integer", "enum": [0]}, room=room, kind=string_enum(CARD_KINDS),
        art=nullable(string_enum(arts)), subject=nullable(string_enum(set(rooms) | pack.ids("person"))),
        speaker=nullable(person), text={**TEXT, "maxLength": 120, "pattern": r"^[^\r\n]+(?:\n[^\r\n]+)?$"},
        asp=TEXT, map_pin=nullable(object_schema(room=room, people=array_schema(person, 1))),
    )
    roles = array_schema(object_schema(id=TEXT, role=TEXT, place=room, present=nullable(
        {"anyOf": [{"type": "string", "enum": ["all"]}, array_schema(string_enum(cast.values()), 2)]}
    )), 1)
    link = object_schema(
        speaker=string_enum(speakers), word=TEXT, line=TEXT,
        counter=object_schema(asp=TEXT, text={**TEXT, "pattern": r"다\.?$"}, type=string_enum(COUNTER_TYPES)),
        claim=TEXT, expect=string_enum(["block", "break"]), block=nullable(string_enum(["backed", "lack"])),
        form=TEXT, why_blocked=STRING, break_note=STRING,
    )
    trial = object_schema(time_budget_s={"type": "integer", "enum": [900]}, penalty_s={"type": "integer", "enum": [0]})
    emblems = scenario_emblems(pack)
    schema = object_schema(
        title=TEXT, scenario_art=string_enum(emblems) if emblems else {"type": "null"}, player=string_enum([player]),
        table=object_schema(
            participants=object_schema(**{
                person_id: string_enum(["citizen"] if name == player else ["citizen", "murderer"])
                for person_id, name in cast.items()
            }), start_room=room, trial=trial,
        ),
        briefing=array_schema(TEXT, 1), roles=roles,
        core=TEXT, open=STRING, rules=rules, readings=rules, truth=array_schema(TEXT, 1),
        cards=array_schema(card, 7, 9),
        debates=array_schema(object_schema(agenda=TEXT, speaker=string_enum(speakers),
                                          opens=STRING, links=array_schema(link, 2)), debates, debates),
    )
    context = {
        "theme": theme, "debate_count": debates, "frame": pack.frame, "people": people,
        "table": {"host": table["host"], "player": pack.table_setting.player, "seated": cast,
                  "opening": table.get("start")},
        "rooms": rooms, "board_connections": board_connections(directory),
        "item_art_ids_and_tags": arts, "intro_slots": shape["intro_slots"],
    }
    prompt = f"""한국어 살인 추리 사건의 1단계 설계도를 JSON 스키마에 맞춰 작성한다.
말판의 방과 팩 인물만 쓰고 시민 플레이어와 살인범 한 명을 배정한다. 핵심 사건, 갈등, 발견, 진상은 일관되어야 한다.
{BOARD_CONNECTIONS_RULE}
첫 수사에서 서로 다른 말판 방 4–6곳의 카드 7–9장을 모두 얻는다. 카드마다 from_debate=0이며 item, place, person, record를 두루 쓰고,
item에는 목록의 art ID, place/person에는 해당 subject ID, record에는 발언자의 speaker ID를 필요에 따라 넣는다.
사진·기록·알리바이 등에서 누가 어느 방에 있는지 보여 주면 map_pin.room에 그 방 ID, map_pin.people에 그곳에서 확인된 인물 ID를 넣는다.
map_pin.room은 카드를 얻는 방(room)과 다를 수 있다. 방문 여부를 확인하지 못한 사람은 표시하지 않는다. 물건이나 단서만 담은 카드는 map_pin을 null로 둔다.
카드 이름은 평범한 물건·기록 이름으로 붙인다. 정답 카드 제목에 토론의 빨간 단어나 counter.text의 핵심어를 넣지 않는다.
카드 text는 추론이나 요약 없이 직접 관찰되는 내용만 1–2줄, 120자 이내로 쓴다.
briefing은 사건 경위 문단 배열이다. roles에서 모든 b0, b1, …을 intro_slots의 이름 또는 card:카드제목에 연결한다.
역할마다 말판 room ID를 place에 지정한다. 첫 시나리오 낭독, 준비와 이동, 직전 신호, 사망 발견에 각 경위를 배정한다.
core는 시간·위치나 물건 상태를 타입이 있는 선택 원자로 표현하고, open은 시작부터 아는 사실이다.
ASP의 rules와 cards가 사건 전체를 모순 없이 좁히며 truth의 모든 원자를 강제해야 한다.
rules 중 적어도 3분의 1에서 core의 선택 원자를 쓰고, readings는 카드를 빼면 가능성 일부를 없애지만 카드가 있는 각 판정을 바꾸지 않는 제약으로 쓴다.
모든 토론에서 모든 카드를 들고 판정한다. 토론마다 대표 화자를 다르게 하고, 고리에는 대표 화자와 다른 출연진도 섞는다. 플레이어는 고리와 토론의 화자가 될 수 없다.
word는 line에 그대로 등장한다. claim과 counter.asp는 서로 배제되는 ASP 제약이고 counter.text는 평서형 ‘다’ 어미로 끝난다.
토론당 결론 이외의 고리 하나만 break이며, 다른 카드 없이 규칙과 정확히 한 장의 정답 카드로만 깨져야 한다.
block은 반론이 이미 배제되면 backed, 주장과 반론이 둘 다 가능하면 lack이다. break에는 block=null로 둔다.
why_blocked와 break_note는 이후 대사를 쓰는 사람이 볼 짧은 근거다. 마지막 토론 opens는 빈 문자열이다.
재판 대사와 장면은 다음 단계에서 쓰므로 이 응답에는 넣지 않는다."""
    if emblems:
        context["scenario_emblems"] = emblems
        prompt += ("\nscenario_art에는 scenario_emblems에서 사건 제목과 분위기에 어울리는 표지 문양 ID 하나를 고른다. "
                   "범인, 범행 수법, 핵심 증거를 암시하는 스포일러는 피한다.")
    return prompt, schema, context


def generate_logic(
    pack_dir, debates=3, theme=None, *, settings=None, root=None, dry_run=False, slo=False,
    require_zero_evidence=False, require_agree=False, strict_warn=False, logic_effort="high", dialogue_effort="medium",
):
    settings = replace(settings, effort=logic_effort) if settings is not None else None
    if slo:
        return generate_slo_logic(
            pack_dir, debates, theme, settings=settings, root=root, dry_run=dry_run,
            require_zero_evidence=require_zero_evidence, require_agree=require_agree, strict_warn=strict_warn,
            dialogue_effort=dialogue_effort,
        )
    if require_zero_evidence or require_agree:
        raise ValueError("--require-zero-evidence와 --require-agree는 --slo에서 사용해야 함")
    instructions, schema, data = logic_contract(pack_dir, debates, theme)
    if dry_run:
        preview("logic", instructions + "\n\n" + json_text(data), schema)
        return None
    for attempt in range(LEGACY_MAX_REPAIRS + 1):
        output = request("logic", attempt, instructions + "\n\n" + json_text(data), schema, root, settings)
        try:
            case = decode_logic(output, debates, scenario_emblems=data.get("scenario_emblems", ()))
            failures = check_case(case, stage="logic", v2=True, pack_dir=pack_dir)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            failures = [str(exc)]
        if not failures:
            return case
        data["repair"] = {"failures": failures, "previous_output": output,
                          "instruction": "실패 목록의 각 반례를 수정한다. 나머지는 유지하고 완전한 응답을 반환한다."}
        print(f"logic 검사 실패 {len(failures)}", flush=True)
    require_pass(f"logic 복구 {LEGACY_MAX_REPAIRS}회 소진", failures)


def structured_request(stage, attempt, instructions, schema, data, root, settings):
    try:
        return request(stage, attempt, instructions + "\n\n" + json_text(data), schema, root, settings), []
    except json.JSONDecodeError as exc:
        return None, [f"parse {stage}: {exc}"]
    except llm.ModelError as exc:
        if any(message in str(exc) for message in (
            "output is not JSON", "output is not a valid JSON object", "error_max_structured_output_retries"
        )):
            return None, [f"parse {stage}: {exc}"]
        raise


def cegis_diagnostics(output, schema, blueprint, compile_data, pack_dir, *, strict_warn, parse_errors=(), board=None):
    if parse_errors:
        return None, Diagnostics(list(parse_errors))
    if failures := schema_failures(output, schema):
        return None, Diagnostics(failures)
    try:
        case = decode_logic(
            output, compile_data["debate_count"], scenario_emblems=compile_data.get("scenario_emblems", ()), slo=True,
        )
    except (ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
        return None, Diagnostics([f"schema output: {exc}"])
    return case, diagnose_compiled(
        case, pack_dir, blueprint=blueprint, board=board, strict_warn=strict_warn,
        intro_slots=compile_data["intro_slots"], person_ids=(person["id"] for person in compile_data["people"]),
        verify=check_case,
    )


def _reject_extra_fields(patch, allowed):
    if extras := patch.keys() - allowed:
        raise ValueError(f"패치에서 지원하지 않는 필드 {sorted(extras)}")


def apply_compile_patch(output, patch):
    """Apply a localized update to a raw structured compile response."""
    allowed = {"open", "rules_upsert", "rules_remove", "readings_upsert", "readings_remove", "cards_upsert",
               "debates_replace", "truth"}
    _reject_extra_fields(patch, allowed)
    candidate = deepcopy(output)
    for field in ("open", "truth"):
        if patch.get(field) is not None:
            candidate[field] = deepcopy(patch[field])
    for field in ("rules", "readings", "cards"):
        upsert = patch.get(f"{field}_upsert", [])
        remove = patch.get(f"{field}_remove", [])
        if not upsert and not remove:
            continue
        edited = named_records(upsert, field)
        existing = candidate.get(field, [])
        if not isinstance(existing, list):
            raise ValueError(f"{field}: 패치할 기준 배열 필요")
        if (duplicates := set(edited) & set(remove)) or len(remove) != len(set(remove)):
            raise ValueError(f"{field}: 중복 편집 ID {sorted(duplicates or remove)}")
        if unknown := set(remove) - {row.get("id") for row in existing}:
            raise ValueError(f"{field}: 삭제할 레코드가 없음 {sorted(unknown)}")
        updates = {row["id"]: row for row in upsert}
        rows = [updates.get(row.get("id"), row) for row in existing if row.get("id") not in remove]
        existing_ids = {row.get("id") for row in existing}
        rows.extend(row for key, row in updates.items() if key not in existing_ids)
        candidate[field] = deepcopy(rows)
    seen = set()
    for row in patch.get("debates_replace", []):
        index = row["index"]
        if index in seen or not 0 <= index < len(candidate["debates"]):
            raise ValueError(f"debates_replace: 중복되었거나 범위를 벗어난 토론 {index}")
        seen.add(index)
        candidate["debates"][index] = deepcopy(row["debate"])
    return candidate


def apply_t4_patch(case, patch, *, active_failures=()):
    """Apply local updates and replace only arrays with an active T4 failure."""
    sections = {
        "card_titles": ("cards", {"title"}), "card_map_pins": ("cards", {"map_pin"}),
        "roles_exposes": ("roles", {"exposes"}), "rule_scopes": ("rules", {"common", "requires"}),
    }
    _reject_extra_fields(patch, sections.keys() | T4_REPLACEMENT_LOCATIONS.keys() | {"exposes_by_role", "premise_glosses"})
    candidate = deepcopy(case)
    for field, (target, keys) in sections.items():
        rows = named_records(patch.get(field, []), field)
        for record_id, updates in rows.items():
            if updates.keys() != keys or record_id not in candidate[target]:
                raise ValueError(f"{field}: {record_id!r} 편집에 기존 ID와 {sorted(keys)} 필요")
            record = candidate[target][record_id]
            if field == "rule_scopes" and not record.get("common", False) and updates["common"]:
                raise ValueError(f"rule_scopes: {record_id!r} 규칙은 common=false에서 common=true로 바꿀 수 없음")
            record.update(deepcopy(updates))
    for field, key in (("premise_glosses", "gloss"), ("exposes_by_role", "exposes")):
        for record_id, row in named_records(patch.get(field, []), field).items():
            if row.keys() != {key}:
                raise ValueError(f"{field}: {record_id!r} 편집에 {key} 필요")
            target = candidate.setdefault(field, {})
            if field == "exposes_by_role" and not (
                re.fullmatch(CARD_REF["pattern"], record_id)
                and (record_id.removeprefix("card:") in candidate["cards"] or (record_id in target and not row[key]))
            ):
                raise ValueError(f"exposes_by_role: 존재하는 카드 참조 필요 ({record_id!r})")
            if key == "exposes" and not row[key]:
                target.pop(record_id, None)
            else:
                target[record_id] = deepcopy(row[key])
    for field in t4_replacement_fields(active_failures):
        if (value := patch.get(field)) is not None:
            if field == "readings":
                value = named_records(value, field)
            candidate[field] = deepcopy(value)
    return candidate


def _frozen_logic(case):
    return json_text({
        "core": case["core"], "open": case["open"],
        "rules": {key: value["asp"] for key, value in case["rules"].items()},
        "cards": {key: value["asp"] for key, value in case["cards"].items()},
        "debates": case["debates"],
    }).encode("utf-8")


class _CompileDebateRepairRequired(ValueError):
    """Deterministic pruning could not resolve errors in frozen debates."""


def repair_t4_patch(case, pack_dir, *, blueprint=None, strict_warn=False, board=None, settings=None, root=None,
                    dialogue_effort="medium", dry_run=False, compile_schema=None, settings_factory=None):
    case = normalize_to_card_ids(case)
    if blueprint is not None:
        blueprint = normalize_blueprint_card_ids(blueprint, case["cards"])
    if compile_schema is None:
        _, legacy, context = logic_contract(pack_dir, len(case["debates"]))
        _, compile_schema, _ = compile_contract(legacy, context)
    patch_schema = t4_patch_schema(compile_schema)
    if settings is not None:
        settings = replace(settings, effort=dialogue_effort)

    def diagnose(candidate):
        return diagnose_compiled(candidate, pack_dir, blueprint=blueprint, strict_warn=strict_warn, board=board,
                                 allow_card_title_edits=True, verify=check_case)

    def prune(candidate):
        return prune_t4_deterministic(candidate, pack_dir, blueprint=blueprint, strict_warn=strict_warn, board=board)

    best = diagnose(case)
    if best.tier == 0:
        return case
    if best.tier != 4:
        require_pass(f"T4를 시작하려면 T{best.tier} 검사 통과 필요", best.active)

    case, notes = prune(case)
    if notes:
        print(f"logic-t4-prune | 확정 사실 {sum(note.startswith('E002 ') for note in notes)}개, "
              f"읽어 넣기 {sum(note.startswith('readings[') for note in notes)}개 제거", flush=True)
        best = diagnose(case)
    if not best.failures:
        return case
    if blocked := [failure for failure in best.active if debate_dead_fact(failure)]:
        raise _CompileDebateRepairRequired(
            "logic-t4-patch | 확정 사실을 컴파일 단계에서 수정해야 함\n" + "\n".join(blocked)
        )

    if not dry_run and settings is None and settings_factory is not None:
        settings = settings_factory()
    feedback = []
    for attempt in range(MAX_T4_REPAIRS):
        active_failures = best.active
        replacement_fields = t4_replacement_fields(active_failures)
        data = {"candidate": case, "failures": active_failures, "replacement_fields": replacement_fields,
                "previous_patch_failures": feedback}
        if blueprint is not None:
            data["blueprint"] = blueprint
        if dry_run:
            preview("logic-t4-patch", T4_PATCH_INSTRUCTIONS + "\n\n" + json_text(data), patch_schema)
            return None
        output, feedback = structured_request(
            "logic-t4-patch", attempt, T4_PATCH_INSTRUCTIONS, patch_schema, data, root, settings,
        )
        if isinstance(output, dict):
            inactive_fields = T4_REPLACEMENT_LOCATIONS.keys() - set(replacement_fields)
            output = {field: None if field in inactive_fields else value for field, value in output.items()}
        feedback = feedback or schema_failures(output, patch_schema)
        if feedback:
            continue
        try:
            candidate = apply_t4_patch(case, output, active_failures=active_failures)
        except (ValueError, KeyError, TypeError) as exc:
            feedback = [str(exc)]
            continue
        if _frozen_logic(candidate) != _frozen_logic(case):
            feedback = ["T4 고정 필드가 바뀜 (core, open, rules/cards ASP 또는 debates)"]
            continue
        checked = diagnose(candidate)
        if checked.tier not in (0, 4):
            feedback = checked.active
            continue
        if checked.score < best.score:
            case, best = candidate, checked
            if not best.failures:
                return case
        else:
            feedback = checked.active
    require_pass(f"logic-t4-patch 복구 {MAX_T4_REPAIRS}회 소진", best.active)


def repair_context(diagnostics, output, case):
    locations = []
    for finding in diagnostics.active:
        location = finding.partition(": ")[0]
        locations.append(re.sub(r"^(?:schema |[EW]\d+ )", "", location))
    context = {
        "tier": f"T{diagnostics.tier}", "failures": diagnostics.active,
        "locations": list(dict.fromkeys(locations)), "previous_output": output,
    }
    if diagnostics.tier == 2 and case is not None and (worlds := survivor_worlds(case, diagnostics.active)):
        context["survivor_worlds"] = worlds
    return context


def generate_slo_logic(
    pack_dir, debates, theme, *, settings, root, dry_run, require_zero_evidence, require_agree, strict_warn,
    dialogue_effort="medium",
):
    minimum_rounds = 1 + int(require_zero_evidence) + int(require_agree)
    if debates < minimum_rounds:
        raise ValueError(f"SLO 정답 패턴 요구를 충족하려면 토론 {minimum_rounds}개 이상 필요")
    pack = load_pack(Path(pack_dir))
    board_report = verify_board(pack)
    require_pass("SLO 말판", [issue.message for issue in board_report.issues])
    _, legacy_schema, data = logic_contract(pack_dir, debates, theme)
    requirements = {"require_zero_evidence": require_zero_evidence, "require_agree": require_agree}
    blueprint_prompt, blueprint_schema = blueprint_contract(legacy_schema, data, **requirements)
    compile_prompt, compile_schema, compile_data = compile_contract(legacy_schema, data)
    blueprint_data = {**data, **requirements}
    if dry_run:
        preview("logic-blueprint", blueprint_prompt + "\n\n" + json_text(blueprint_data), blueprint_schema)
        preview("logic-compile", compile_prompt + "\n\n" + json_text(compile_data), compile_schema)
        return None

    calls = Counter()
    patch_schema = compile_patch_schema(compile_schema)
    redraw = None
    for _ in range(MAX_BLUEPRINT_ATTEMPTS):
        plan_data = dict(blueprint_data)
        if redraw is not None:
            plan_data["redraw"] = redraw
        for _ in range(MAX_BLUEPRINT_REPAIRS + 1):
            blueprint, parse_errors = structured_request(
                "logic-blueprint", calls["logic-blueprint"], blueprint_prompt, blueprint_schema, plan_data, root, settings,
            )
            calls["logic-blueprint"] += 1
            failures = parse_errors or check_blueprint(blueprint, blueprint_schema, **requirements)
            if not failures:
                break
            plan_data["repair"] = {
                "failures": failures, "previous_output": blueprint,
                "instruction": "실패한 설계도를 고치고 완전한 설계도를 반환한다.",
            }
            print(f"logic-blueprint 검사 실패 {len(failures)}", flush=True)
        require_pass(f"logic-blueprint 복구 {MAX_BLUEPRINT_REPAIRS}회 소진", failures)

        best_diagnostics = best_output = best_case = None
        patch_failures = 0
        for _ in range(MAX_REPAIRS + 1):
            candidate_data = {**compile_data, "blueprint": blueprint}
            if best_diagnostics is not None:
                candidate_data["repair"] = repair_context(best_diagnostics, best_output, best_case)
            unpatchable = best_diagnostics is not None and best_diagnostics.tier == 1 and any(
                re.search(r"\b(?:chronicle|roles|briefing)\b", failure) for failure in best_diagnostics.active
            )
            localized = best_output is not None and patch_failures < MAX_PATCH_FAILURES and not unpatchable
            if localized:
                stage = "logic-compile-patch"
                patch, parse_errors = structured_request(
                    stage, calls[stage], COMPILE_PATCH_INSTRUCTIONS, patch_schema, candidate_data, root, settings,
                )
                calls[stage] += 1
                output = None
                empty_patch = isinstance(patch, dict) and patch.keys() <= patch_schema["properties"].keys() and all(
                    value is None or value == [] or (field == "open" and value == best_output.get("open") == "")
                    for field, value in patch.items()
                )
                if not parse_errors and empty_patch:
                    patch_failures = MAX_PATCH_FAILURES
                    print(f"{stage} | 변경 사항 없이 반환되어 전체 컴파일로 전환", flush=True)
                    continue
                if not parse_errors:
                    parse_errors = schema_failures(patch, patch_schema, "patch")
                if not parse_errors:
                    try:
                        output = apply_compile_patch(best_output, patch)
                    except (ValueError, KeyError, TypeError, AttributeError) as exc:
                        parse_errors = [f"schema patch: {exc}"]
            else:
                stage = "logic-compile"
                patch_failures = 0
                if best_diagnostics is not None:
                    candidate_data["repair"]["instruction"] = "현재 설계도를 지키고 반례를 고친 완전한 사건을 반환한다."
                output, parse_errors = structured_request(
                    stage, calls[stage], compile_prompt, compile_schema, candidate_data, root, settings,
                )
                calls[stage] += 1
            case, diagnostics = cegis_diagnostics(
                output, compile_schema, blueprint, compile_data, pack_dir,
                strict_warn=strict_warn, parse_errors=parse_errors, board=pack.board,
            )
            if not diagnostics.failures:
                return case
            if diagnostics.tier == 4:
                try:
                    return repair_t4_patch(case, pack_dir, blueprint=blueprint, strict_warn=strict_warn,
                                           board=pack.board, settings=settings, root=root,
                                           dialogue_effort=dialogue_effort, compile_schema=compile_schema)
                except _CompileDebateRepairRequired:
                    # Keep the diagnostics paired with the unpruned compiler output.
                    diagnostics = replace(diagnostics, compile_dead_facts=True)
            improves = (best_diagnostics is not None and diagnostics.tier >= best_diagnostics.tier
                        and diagnostics.repair_score < best_diagnostics.repair_score)
            if (best_diagnostics is None or improves
                    or (best_output is None and isinstance(output, dict))):
                best_diagnostics, best_output, best_case = diagnostics, output if isinstance(output, dict) else None, case
                patch_failures = 0
            elif localized:
                patch_failures += 1
            print(f"{stage} T{diagnostics.tier} 검사 실패 {len(diagnostics.failures)}", flush=True)
        redraw = {
            "reason": f"T{best_diagnostics.tier} {best_diagnostics.active[0][:180]}",
            "instruction": "직전 설계도를 다시 쓰지 말고 이 문제가 생기지 않는 새 인과 설계도를 작성한다.",
        }
    require_pass(f"logic-compile 설계도 {MAX_BLUEPRINT_ATTEMPTS}개와 복구 {MAX_REPAIRS}회씩 소진",
                 best_diagnostics.active)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--debates", type=int, default=3)
    parser.add_argument("--theme")
    parser.add_argument("--slo", action="store_true", help="Phase 4 SLO 설계도를 생성하고 검증")
    parser.add_argument("--require-zero-evidence", action="store_true", help="SLO 설계도에 증거 없는 반박 요구")
    parser.add_argument("--require-agree", action="store_true", help="SLO 설계도에 동의 정답 요구")
    parser.add_argument("--strict-warn", action="store_true", help="SLO 경고도 실패로 처리")
    parser.add_argument("--repair-t4", type=Path, metavar="CANDIDATE", help="이미 컴파일된 사건의 T4 검사와 보정")
    parser.add_argument("--blueprint", type=Path, help="T4 보정 중 비교할 원래 인과 설계도")
    effort_argument(parser, "--logic-effort")
    effort_argument(parser, "--dialogue-effort", default="medium")
    model_arguments(parser)
    args = parser.parse_args(argv)
    root = None
    try:
        if not args.dry_run:
            root = run_directory(args.out)
        options = {"slo": args.slo, "require_zero_evidence": args.require_zero_evidence,
                   "require_agree": args.require_agree, "strict_warn": args.strict_warn,
                   "logic_effort": args.logic_effort, "dialogue_effort": args.dialogue_effort}
        if args.blueprint is not None and args.repair_t4 is None:
            raise ValueError("--blueprint는 --repair-t4와 함께 사용해야 함")
        if args.repair_t4 is not None:
            if args.repair_t4.resolve() == args.out.resolve() or (args.blueprint and args.blueprint.resolve() == args.out.resolve()):
                raise ValueError("--out은 입력 경로와 달라야 함")
            case = read_json(args.repair_t4)
            if isinstance(case.get("cards"), list):
                emblems = scenario_emblems(load_pack(args.pack))
                case = decode_logic(case, len(case["debates"]), scenario_emblems=emblems, slo=True)
            blueprint = read_json(args.blueprint) if args.blueprint is not None else None
            case = repair_t4_patch(case, args.pack, blueprint=blueprint, strict_warn=args.strict_warn, root=root,
                                   dialogue_effort=args.dialogue_effort, dry_run=args.dry_run,
                                   settings_factory=lambda: settings_for(args, effort=args.dialogue_effort))
            if not args.dry_run:
                require_pass("최종 정답 행동 검사", action_requirement_failures(
                    case, require_zero_evidence=args.require_zero_evidence, require_agree=args.require_agree,
                ))
                write_json(args.out, case)
        elif args.dry_run:
            generate_logic(args.pack, args.debates, args.theme, dry_run=True, **options)
        else:
            settings = settings_for(args, effort=args.logic_effort)
            case = generate_logic(args.pack, args.debates, args.theme, settings=settings, root=root, **options)
            write_json(args.out, case)
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, llm.ModelError) as exc:
        return exit_failure(exc)
    finally:
        if root is not None:
            summarize_run_stats(root)


if __name__ == "__main__":
    sys.exit(main())
