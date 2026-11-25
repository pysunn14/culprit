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
from .phase4_logic import (
    BOOLEAN, BRIEFING_ID, CARD_ID, CARD_REF, COUNT, GLOSS_INSTRUCTIONS, T4_REPLACEMENT_LOCATIONS, Diagnostics,
    action_requirement_failures, blueprint_contract, check_blueprint, compile_contract, debate_dead_fact,
    diagnose_compiled, normalize_blueprint_card_ids, normalize_to_card_ids, prune_t4_deterministic,
    schema_failures, survivor_worlds, t4_replacement_fields,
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


def named_records(rows, field):
    if not isinstance(rows, list):
        raise ValueError(f"{field} 레코드 배열 필요")
    output = {}
    for row in rows:
        key = "title" if field == "cards" and isinstance(row, dict) and "id" not in row else "id"
        if not isinstance(row, dict) or not isinstance(row.get(key), str) or not row[key].strip():
            raise ValueError(f"{field}: 각 레코드는 {key}가 필요함")
        if field == "cards" and key == "id" and not re.fullmatch(CARD_ID["pattern"], row[key]):
            raise ValueError(f"cards: 올바른 카드 ID 필요 ({row[key]!r})")
        if field == "cards" and (not isinstance(row.get("title"), str) or not row["title"].strip()):
            raise ValueError("cards: 각 레코드는 표시 제목이 필요함")
        if row[key] in output:
            raise ValueError(f"{field}: 중복 {key} {row[key]!r}")
        output[row[key]] = {name: value for name, value in row.items() if name != key}
    return output


def decode_logic(output, debate_count, *, scenario_emblems=(), slo=False):
    required = {"title", "scenario_art", "player", "table", "briefing", "roles", "core", "open",
                "rules", "readings", "truth", "cards", "debates"}
    if slo:
        required.update(("premise_glosses", "exposes_by_role", "chronicle"))
    if not isinstance(output, dict) or set(output) != required:
        actual = output.keys() if isinstance(output, dict) else set()
        raise ValueError(f"설계도 키 누락 {sorted(required - actual)}, 여분 {sorted(actual - required)}")
    case = {**output, **{key: named_records(output[key], key) for key in ("roles", "rules", "readings", "cards")}}
    if not isinstance(case["debates"], list) or len(case["debates"]) != debate_count:
        raise ValueError(f"토론 수 {debate_count}개 필요")
    if list(case["table"]["participants"].values()).count("murderer") != 1:
        raise ValueError("table.participants: 살인범 한 명 필요")
    emblem = case["scenario_art"]
    if scenario_emblems:
        if not isinstance(emblem, str) or emblem not in scenario_emblems:
            raise ValueError(f"scenario_art: 등록된 표지 문양 ID 하나 필요 (현재 {emblem!r})")
    elif emblem is not None:
        raise ValueError("scenario_art: null 필요")
    if slo:
        for key, value_field in (("premise_glosses", "gloss"), ("exposes_by_role", "exposes")):
            case[key] = {name: value[value_field] for name, value in named_records(output[key], key).items()}
    return case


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


COMPILE_PATCH_INSTRUCTIONS = """컴파일 실패 위치와 검증 반례를 보고 필요한 설계도 조각만 수정한다. 허용된 필드만 반환한다.
open과 truth 전체를 바꿀 때만 값을 넣고 유지할 때는 null을 쓴다. 배열은 변경이 없으면 빈 배열이다.
rules_upsert, readings_upsert, cards_upsert에는 고칠 기존 ID 또는 새 ID의 완전한 레코드를 넣는다. 삭제는 rules_remove와 readings_remove에 ID를 쓴다. 카드 ID와 설계도 정답 패턴은 유지한다.
debates_replace에는 바꿀 토론의 0부터 시작하는 index와 완전한 debate 레코드를 넣는다. 기존 토론 순서를 유지한다. 생존 세계가 주어지면 제시된 세계를 기각할 근거와 판정만 고친다."""

T4_PATCH_INSTRUCTIONS = f"""T1–T3 검증을 통과한 사건의 T4 실패 목록에 나온 문제만 고친다.
카드 제목은 정답 단어나 반론의 핵심어를 드러내지 않는 물건·기록 이름으로 쓴다. card_titles와 card_map_pins의 id에는 c1 같은 기존 카드 ID를 쓴다. map_pin에는 카드가 직접 확인한 말판 위치와 인물 ID만 둔다. 그런 위치가 없으면 null을 쓴다.
exposes_by_role의 id는 card:c1 같은 기존 카드 참조다. roles_exposes의 id는 b1 같은 기존 briefing 역할 ID다. 각각 수정할 곳의 노출 원자 목록을 반환한다. 카드의 노출을 모두 지우려면 빈 exposes를 준다. b0에서 포석을 공개할 수 없고 b1·b2·b3은 각 2개, 도입 전체 4개 이하다.
{GLOSS_INSTRUCTIONS} premise_glosses의 id에는 노출하는 ground atom을 쓴다. rule_scopes에서는 기존 규칙 ID의 common 및 requires만 바꿀 수 있다. 보편 규칙과 말판 공개 정보에만 common=true를 쓰고 사건 특수 규칙의 requires를 앞서 공개한다.
readings, chronicle, briefing은 각각 failures에 해당 필드의 오류가 있어 replacement_fields에 이름이 포함된 경우에만 새 배열을 반환한다. 목록에 없거나 수정할 필요가 없으면 해당 배열에 null을 쓴다. 수정하지 않는 항목은 새 배열에도 그대로 둔다.
readings는 T4 읽어 넣기 실패가 있을 때만 수정한다. 각 항목에 id와 asp를 쓰고 카드를 빼면 가능성 일부를 없애면서 각 카드 판정을 보존하는 제약을 하나 이상 남긴다.
briefing.exposes 실패는 roles_exposes로 고친다. chronicle.after_card는 c1 같은 카드 ID다. 수정할 것이 없는 다른 배열은 비워 둔다.
core, open, 규칙·카드의 ASP, debates와 증명 경로는 현재 상태로 고정한다."""


def compile_patch_schema(compile_schema):
    fields = compile_schema["properties"]
    debates = fields["debates"]
    return object_schema(
        open=nullable(fields["open"]),
        rules_upsert=array_schema(fields["rules"]["items"]), rules_remove=array_schema(TEXT),
        readings_upsert=array_schema(fields["readings"]["items"]), readings_remove=array_schema(TEXT),
        cards_upsert=array_schema(fields["cards"]["items"]),
        debates_replace=array_schema(object_schema(index={**COUNT, "maximum": debates["maxItems"] - 1},
                                                   debate=debates["items"])),
        truth=nullable(fields["truth"]),
    )


def t4_patch_schema(compile_schema):
    fields = compile_schema["properties"]
    card = fields["cards"]["items"]["properties"]
    reading_item = object_schema(id=TEXT, asp=TEXT)
    return object_schema(
        card_titles=array_schema(object_schema(id=CARD_ID, title=card["title"])),
        card_map_pins=array_schema(object_schema(id=CARD_ID, map_pin=card["map_pin"])),
        exposes_by_role=array_schema(object_schema(id=CARD_REF, exposes=array_schema(TEXT))),
        roles_exposes=array_schema(object_schema(id={**TEXT, "pattern": f"^{BRIEFING_ID.pattern}$"},
                                                 exposes=array_schema(TEXT))),
        premise_glosses=fields["premise_glosses"],
        rule_scopes=array_schema(object_schema(id=TEXT, common=BOOLEAN, requires=array_schema(TEXT))),
        readings=nullable(array_schema(reading_item, 1)),
        chronicle=nullable(fields["chronicle"]), briefing=nullable(fields["briefing"]),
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
            candidate[target][record_id].update(deepcopy(updates))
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
