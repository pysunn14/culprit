"""Phase 4 설계도 계약과 컴파일 진단."""

import re
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from clingo import ast

from culprit.board import PASSABLE
from culprit.pack import load_pack
from culprit.story import lint
from culprit.story.case import resolve_card_reference
from culprit.story.naf import NAF_TEMPLATES

from .case_v2_checks import INFERENCE, TIME_24H_RE
from .pipeline_support import (
    BOARD_CONNECTIONS_RULE, array_schema, check_case, nullable, object_schema, string_enum,
)
from .skeleton import load_shape

TEXT = {"type": "string", "minLength": 1}
BOOLEAN = {"type": "boolean"}
COUNT = {"type": "integer", "minimum": 0}
SCHEMA_TYPES = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool, "null": type(None)}
TIME = {**TEXT, "pattern": r"^(?:[01]\d|2[0-3]):[0-5]\d$"}
CARD_ROLES = ("alibi", "trick", "meta", "negative", "context")
PATTERNS = (
    "card", "combo_shift", "combo_joint", "zero_perjury", "agree_card", "agree_zero_perjury",
)
ZERO_PATTERNS = {"zero_perjury", "agree_zero_perjury"}
BRIEFING_ID = re.compile(r"b(?:0|[1-9][0-9]*)")
INTRO_IDS = ("b0", "b1", "b2", "b3")
CARD_ID = {**TEXT, "pattern": r"^c[1-9][0-9]*$"}
CARD_TITLE = {**TEXT, "pattern": r"[가-힣]"}
CARD_REF = {**TEXT, "pattern": r"^card:c[1-9][0-9]*$"}
PREMISE_SOURCE = {**TEXT, "pattern": r"^(?:b[1-3]|card:c[1-9][0-9]*)$"}
GLOSS_MARKERS = re.compile(r"\b(?:exposes|requires)\s*:|\bcommon\s*=", re.IGNORECASE)
GLOSS_INSTRUCTIONS = "gloss에는 플레이어가 그 자리에서 알아차리는 포석 하나를 자연스러운 한국어 한 줄로 쓴다. exposes:, common=, requires: 같은 작성 메모나 ASP 원자를 넣지 않는다."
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
COMMON_INSTRUCTIONS = """common=true는 UI의 board_connections에서 이미 보이는 고정 방 연결·통행·열쇠 조건과 모든 사건에 적용되는 보편적 세계·논리·판정 규칙에만 쓴다. 방 연결은 공개된 말판 정보이므로 premises_plan이나 exposes에 싣지 않는다.
장치 작동 방식, 피해자의 습관, 봉인이나 잠금장치의 작동·기록 절차, 매트 절차, 부재를 추론하는 사건별 정상 기대치는 common=false다. 그런 규칙마다 requires에 필요한 ground atom을 명시하고 각 원자를 앞서 보여 주는 브리핑이나 카드의 exposes에 싣는다."""
BRIEFING_INSTRUCTIONS = """브리핑 b0은 테이블에서 읽는 저녁 모임의 시작과 갈등이다. 논리 판정 조건이나 ‘쓰러진 주인과 접촉한 사람은 한 명’ 같은 진상 전제를 말하지 않으며 exposes는 0개다.
b1은 손님들이 흩어지고 각자 구체적인 행동을 하는 문단이다. 방 연결을 순서대로 설명하지 않는다. b2는 범행 직전의 신호나 사건, b3은 발견 순간과 등장인물의 충격을 그린다.
b1부터는 사건 속 인물이 겪은 일만 서술하고 ‘말판’, ‘칸에서’, ‘역할 카드’, ‘플레이한다’, ‘보드게임’ 등 테이블 표현을 쓰지 않는다. b1·b2·b3에 공개하는 독립 포석은 각 2개 이하, 도입 전체 4개 이하다. 그 밖의 포석은 카드에서 보여 준다."""
FOLLOWUP_INSTRUCTIONS = """후속 질문은 질문하기 전에 플레이어가 이미 보거나 들은 사실(V_t) 또는 앞 라운드에서 칠판에 확정한 사실(Gamma_t)만 확인한다. 정답과 오답 선택지 모두 새 목격담이나 아직 공개되지 않은 증언을 들려주는 데 쓰지 않는다. 답을 골라야 처음 알 수 있는 사실을 묻지 않는다.
perjury 정답의 establishes에는 앞서 공개됐거나 이미 증명되는 사실, 가설을 기각하는 제약, 또는 입증된 위증을 표시하는 lied, perjury, contradicted, false_claim, exposed_lie 원자만 쓴다."""
E011_INSTRUCTIONS = """E011을 피하려면 카드 한 장으로 용의자 3명 이상을 한꺼번에 제외하지 않는다. 최종 라운드는 alibi 카드만으로 풀리지 않게 한다. trick, meta, negative 중 하나 이상의 카드를 정답에 쓰거나 증거 없는 위증 정답(zero_perjury)으로 마무리한다."""
COMPILE_INSTRUCTIONS = f"""검증된 Phase 4 설계도(blueprint)를 RFC-002 사건 JSON으로 컴파일한다. 제목, 표지 문양, 범인, 카드 ID·제목·종류·역할·말판 방과 라운드별 대표 화자·정답 패턴·공방 수를 유지한다.
{BOARD_CONNECTIONS_RULE}
core에는 범행 시각·장소·방법과 cause(murder(팩인물ID)) 또는 culprit(팩인물ID) 같은 선택 원자를 둔다. 처음에는 서로 다른 무죄 탈출 모델을 남기고, 최종 칠판에서 진범 모델만 성립하게 한다.
open의 관찰 사실과 카드 ASP는 사건 세계의 독립 사실 조각이다. cards는 전부 from_debate=0이며, text에는 직접 관찰만 1–2줄 120자 이내로 쓴다. 카드 제목에서 정답 단어와 반론의 핵심어를 피한다.
rules에 사건 인과 규칙을 준다. rules 중 적어도 3분의 1은 core의 선택 원자를 참조하고, requires를 명시한 common=false 규칙을 최소 하나 포함한다.
{COMMON_INSTRUCTIONS}
naf_templates는 실제 엔진의 NAF 기본값 예시다. 세계관에 적용할 수 있는 규칙을 골라 조정한다. 예외를 입증하면 기본 추론이 철회되어야 한다. 기본값 규칙의 결론 자체를 establishes에 하드 팩트로 쓰면 안 된다.
readings는 카드를 빼면 가능성 일부를 없애되 각 카드 판정은 보존하는 제약이다. truth에는 모두 증명되는 ground atom만 적는다.
briefing은 사건 경위 문단 배열이다. roles는 b0, b1, …별로 말판 방, 등장인물, intro_slots의 이름 또는 card:c1 형태의 카드 참조를 지정한다.
{BRIEFING_INSTRUCTIONS}
premises_plan의 장면 포석을 해당 roles의 exposes에 ground atom으로 싣고, 카드 포석은 exposes_by_role의 id에 card:c1처럼 카드 ID를 써서 exposes에 싣는다.
premise_glosses의 id는 exposes에 실은 ground atom이다. 설계도에서 정한 각 포석의 한국어 gloss를 그대로 유지한다. {GLOSS_INSTRUCTIONS} open에 숨어 있는 사건 전제나 requires의 기대치 포석을 빠뜨리지 않는다.
토론마다 대표 화자를 달리하고 다른 팩 출연진도 고리에 섞는다. 플레이어는 화자가 될 수 없다. 빨간 단어를 line에 그대로 넣고, 결론 고리는 정답으로 삼지 않는다. link.line의 시간은 ‘저녁 여덟 시 반’처럼 말하는 한국어로 쓰고 20:30이나 20시 30분 같은 24시간제 표기는 쓰지 않는다. 마지막 토론의 opens는 빈 문자열이다.
한 라운드의 정답 행동은 반박(expect=break)과 동의(agree.expect=agree)를 합쳐 정확히 하나다. 같은 단어에 반박·동의 양 버튼이 있으면 두 판정에서 같은 증거 조합을 정답으로 쓰지 않는다.
반박 오답은 expect=block이며 block=backed(반론이 배제됨) 또는 lack(둘 다 가능)이다. 정답의 block은 null이다. claim과 counter.asp는 상호 배제되는 ASP 제약이다. counter.text는 독립 문장으로 ‘다’로 끝난다.
agree가 null이면 그 단어에는 동의 버튼이 없다. agree가 있으면 holds에는 발언이 단언하는 ground atom을 적고 text에는 그 확인 문구를 쓴다. 오답 동의는 expect=block으로 둔다.
카드 정답은 카드 제출 전 성립하지 않아야 한다. 카드 한 장으로 끝나는 반박은 앞 라운드 칠판의 독립 사실이 없으면 정답이 될 수 없다.
combo_joint는 mode=joint와 claim=null을 쓰고 첫째나 둘째 카드 단독으로는 같은 주장을 깨지 못하게 한다. combo_shift는 mode=shift에 새로운 두 번째 claim을 쓰고 첫 카드가 첫 주장만, 둘째 카드가 새 주장을 깨게 한다.
증거 없는 정답은 zero_perjury와 agree_zero_perjury만 쓴다. 반박 링크나 agree에 zero_evidence=true와 zero_evidence_mode=perjury를 쓰고 카드나 combo 없이 칠판에서 검증한다. 링크가 증명한 establishes만으로 생존 모델이 줄어야 한다.
증거 없는 반박에는 링크의 followup을 반드시 채운다. 증거 없는 동의에는 링크 또는 라운드의 followup을 채운다. followup의 options는 고유한 문구, 정확히 한 correct=true를 가져야 한다. 인물을 묻는 옵션의 person은 팩 인물 ID다. 선택지에 따라 답하는 실제 대사는 다음 단계에서 쓴다.
{FOLLOWUP_INSTRUCTIONS}
라운드의 정답 링크 establishes와 라운드 자체 establishes를 누적한다. 오답에서는 사실을 더하지 않는다. 비최종 확정 사실은 이후 증명에서 실제로 필요해야 한다. 모든 라운드 종료 때 직전 무죄 탈출 모델의 진부분집합만 살아남아야 한다.
E004를 피하려고 가짜 중계 규칙, 같은 관찰을 복제한 사실, 직접 정답을 적은 BRIEFING/카드를 만들지 않는다. 보이는 독립 사실 최소 두 개와 의미 있는 인과 규칙을 제거하면 각각 증명이 무너져야 한다.
E005/E006을 피하려고 가설을 지우는 전용 플래그, 이유 없는 무결성 제약, 사실과 무관한 더미 선택지, 마지막 라운드의 범인 강제나 직접 유죄 선언을 넣지 않는다. 실제 가설을 기각한 인과와 관측으로 살아 있는 세계를 줄인다.
{E011_INSTRUCTIONS}
why_blocked와 break_note는 추후 대사 작성에 쓰는 짧은 근거다. 사실을 바꿀 때 카드 text, briefing, break_note와 chronicle을 함께 수정하고 포석·단어·판정을 다시 맞춘다.
chronicle은 사건 세계에서 실제 일어난 준비·행동·발견을 HH:MM 순으로 기록한다. 수사 중이라는 표제, 카드 text 복사, 플레이어가 카드를 열어 본 행위는 넣지 않는다.
place는 말판 방 ID, source는 노출 경로(scene/card/debate)이고 after_scene, after_card, after_debate는 필요한 노출 조건만 쓴다. after_debate는 0부터 시작하는 토론 인덱스이며 범위는 0부터 debate_count-1까지다. 토론 결론 행은 source=debate, after_debate와 함께 ‘1라운드 논파’ 같은 표시 시각을 쓸 수 있다. 카드에 실린 사건 시각은 source=card이며 after_card에 c1 같은 카드 ID를 넣는다. 숨겨진 진상은 해당 토론 이후에 공개한다.
재판 대사, 반응 대사, 장면 본문은 여기서 생성하지 않는다."""


def blueprint_contract(legacy_schema, context, *, require_zero_evidence, require_agree):
    fields = legacy_schema["properties"]
    room = string_enum(context["rooms"])
    other_cast = {
        person["id"]: person["short_name"] for person in context["people"]
        if person["cast"] and person["id"] != context["table"]["player"]
    }
    card_fields = fields["cards"]["items"]["properties"]
    card = object_schema(
        id=CARD_ID, title=CARD_TITLE,
        **{key: card_fields[key] for key in ("room", "kind", "art", "subject", "speaker", "map_pin")},
        role=string_enum(CARD_ROLES), observation_summary=card_fields["text"],
    )
    premise = object_schema(source=PREMISE_SOURCE, gloss=TEXT)
    round_plan = object_schema(
        agenda=TEXT, speaker=string_enum(other_cast.values()), eliminated_escape_hypotheses=array_schema(TEXT, 1),
        establishes_summary=TEXT, pattern=string_enum(PATTERNS), has_followup=BOOLEAN,
        dual_button_count=COUNT, red_words_plan=array_schema(TEXT, 4),
    )
    chronicle = object_schema(time=TIME, place=room, summary=TEXT)
    schema = object_schema(
        title=TEXT, scenario_art=fields["scenario_art"], culprit_id=string_enum(other_cast),
        crime_room=room, core_crime=object_schema(method=TEXT, time=TIME, victim_routine=TEXT),
        cover_up_loops=array_schema(object_schema(
            threat=TEXT, operator=TEXT, layer=TEXT, meta_evidence=TEXT, negative_evidence_diff=TEXT,
        ), 2),
        cards_plan=array_schema(card, 7, 9), premises_plan=array_schema(premise, 1),
        rounds_plan=array_schema(round_plan, context["debate_count"], context["debate_count"]),
        chronicle_plan=array_schema(chronicle, 1),
    )
    prompt = f"""한국어 추리 사건의 Phase 4 1A 인과 설계도를 작성한다. 진범과 원형 범행을 먼저 정하고, 범인을 위협하는 증거마다 은폐 조작을 적용한다. 그 조작에 필요한 행적, 새로 생기는 메타 증거, 정상 기대치와 실제 사이의 차이를 구체적으로 적는다. 은폐 루프를 두 번 이상 돌리고 재판에서 바깥 은폐부터 역순으로 벗긴다.
{BOARD_CONNECTIONS_RULE}
{COMMON_INSTRUCTIONS}
{BRIEFING_INSTRUCTIONS}
core_crime의 time과 chronicle_plan의 time은 24시간제 HH:MM이다. chronicle_plan은 사건 세계의 실제 준비·행동·발견만 시간순으로 적는다. '수사 중' 항목이나 증거 카드를 베껴 넣지 않는다.
cards_plan은 말판 방 4–6곳의 카드 7–9장이다. id에는 c1, c2, …처럼 서로 다른 카드 ID를 주고 title에는 화면에 보여 줄 한국어 이름을 쓴다. 종류를 세 가지 이상 쓰고 item에는 art, place/person에는 해당 subject를 넣는다. 목격 기록의 speaker와 확인된 사실만 담은 map_pin을 필요에 따라 사용한다. 관찰 한두 개를 1–2줄, 120자 이내로 적고 카드 제목에 답을 넣지 않는다.
카드의 role은 alibi, trick, meta, negative, context 중 하나다. negative와 trick 또는 meta를 실제 추리에 쓴다. 부재를 추론하게 하는 정상 기대치와 사건 특수 전제는 앞서 공개할 briefing 문단 b1·b2·b3이나 card:c1 형태의 카드 참조에 두고 premises_plan에 source와 한국어 gloss를 하나씩 적는다. {GLOSS_INSTRUCTIONS}
rounds_plan은 요청된 라운드 수를 그대로 쓰고 각 라운드에서 정답 고리 하나, 그 고리가 없애는 구체적 무죄 가설, 새 확정 사실, 대표 화자, 빨간 단어 최소 4개와 공방 버튼 수를 설계한다. 앞에서 확정한 사실은 다음 추리에 필요해야 한다. 첫 라운드에는 단독 반박 카드 대신 콤보 또는 별개의 독립 사실에 기대는 다른 패턴을 쓴다.
{E011_INSTRUCTIONS}
콤보(combo_joint 또는 combo_shift)와 후속 질문(has_followup)을 각각 최소 한 라운드에 넣는다. 증거 없이 답하는 패턴은 zero_perjury와 agree_zero_perjury만 허용한다. 두 패턴은 각각 has_followup=true를 두고 답을 확인할 목격자를 계획하며 링크에서 확정하는 사실만으로 무죄 가설이 줄어야 한다.
{FOLLOWUP_INSTRUCTIONS}
dual_button_count는 한 단어에 반박과 동의 버튼이 모두 있는 빨간 단어 수다. 라운드별 0개 또는 2개 이상이며 동의가 정답인 라운드에는 최소 2개가 필요하다. 동의 정답과 비동의 정답이 섞이면 비동의 라운드 중에도 최소 하나에 2개 이상의 양 버튼 단어를 둔다.
scenario_art는 목록의 사건 분위기에 맞는 표지 문양 하나를 고른다. 목록이 없으면 null이다. 제목·표지에는 진상 스포일러를 넣지 않는다.
이 응답에서는 ASP, 재판 대사, 장면 본문을 쓰지 않는다."""
    if require_zero_evidence:
        prompt += "\n반박 증거 없음 정답(zero_perjury)을 최소 한 라운드에 둔다."
    if require_agree:
        prompt += "\n동의 정답(agree_* 패턴)을 최소 한 라운드에 둔다."
    return prompt, schema


def compile_contract(legacy_schema, context):
    fields = legacy_schema["properties"]
    room = string_enum(context["rooms"])
    person = string_enum(person["id"] for person in context["people"])
    combo = nullable(object_schema(mode=string_enum(("shift", "joint")), claim=nullable(TEXT), prompt=nullable(TEXT)))
    followup = object_schema(
        prompt=TEXT,
        options=array_schema(object_schema(label=TEXT, correct=BOOLEAN, person=nullable(person)), 2),
    )
    null = {"type": "null"}
    zero = {"zero_evidence": {**BOOLEAN, "enum": [True]}, "zero_evidence_mode": string_enum(("perjury",))}
    ordinary = {"zero_evidence": {**BOOLEAN, "enum": [False]}, "zero_evidence_mode": null}
    agree_fields = {"text": TEXT, "holds": array_schema(TEXT, 1), "expect": string_enum(("agree", "block"))}
    agree = {"anyOf": [object_schema(**agree_fields, combo=null, **zero),
                       object_schema(**agree_fields, combo=combo, **ordinary), null]}
    debate_fields = fields["debates"]["items"]["properties"]
    link_fields = debate_fields["links"]["items"]["properties"]
    link = {"anyOf": [
        object_schema(**link_fields, establishes=array_schema(TEXT), combo=null, followup=followup, agree=agree, **zero),
        object_schema(**link_fields, establishes=array_schema(TEXT), combo=combo, followup=nullable(followup),
                      agree=agree, **ordinary),
    ]}
    role = object_schema(**{
        **fields["roles"]["items"]["properties"],
        "role": {"anyOf": [string_enum(context["intro_slots"]), CARD_REF]},
        "exposes": array_schema(TEXT),
    })
    rule = object_schema(id=TEXT, asp=TEXT, common=BOOLEAN, requires=array_schema(TEXT))
    card = object_schema(id=CARD_ID, **{**fields["cards"]["items"]["properties"], "title": CARD_TITLE},
                         role=string_enum(CARD_ROLES))
    chronicle = object_schema(
        time=TEXT, place=nullable(room), summary=TEXT, source=string_enum(("scene", "card", "debate")),
        after_scene=nullable(COUNT), after_card=nullable(CARD_ID),
        after_debate=nullable({"type": "integer", "enum": list(range(context["debate_count"]))}),
    )
    schema = object_schema(**{
        **fields, "roles": array_schema(role, 1), "rules": array_schema(rule, 1), "cards": array_schema(card, 7, 9),
        "debates": array_schema(object_schema(**{
            **debate_fields, "links": array_schema(link, 4), "establishes": array_schema(TEXT),
            "followup": nullable(followup),
        }), context["debate_count"], context["debate_count"]),
        "premise_glosses": array_schema(object_schema(id=TEXT, gloss=TEXT)),
        "exposes_by_role": array_schema(object_schema(id=CARD_REF, exposes=array_schema(TEXT, 1))),
        "chronicle": array_schema(chronicle, 1),
    })
    return COMPILE_INSTRUCTIONS, schema, {**context, "naf_templates": NAF_TEMPLATES}


def schema_failures(value, schema, path="output"):
    """모델의 구조화 응답을 읽기 전에 이 계약에서 사용하는 타입과 범위를 검사한다."""
    if alternatives := schema.get("anyOf"):
        attempts = [(option, schema_failures(value, option, path)) for option in alternatives]
        if any(not failures for _, failures in attempts):
            return []
        if isinstance(value, dict) and type(value.get("zero_evidence")) is bool:
            for option, failures in attempts:
                mode = option.get("properties", {}).get("zero_evidence", {}).get("enum", ())
                if value["zero_evidence"] in mode:
                    return failures
        matching = [failures for option, failures in attempts if type(value) is SCHEMA_TYPES.get(option.get("type"))]
        return min(matching, key=len) if matching else [f"schema {path}: 허용된 형식과 일치하지 않음"]
    kind = schema["type"]
    if type(value) is not SCHEMA_TYPES[kind]:
        return [f"schema {path}: {kind} 형식 필요"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"schema {path}: 허용 목록에 없는 값 {value!r}"]
    if kind == "object":
        props = schema["properties"]
        if value.keys() != props.keys():
            return [f"schema {path}: 키 누락 {sorted(props.keys() - value.keys())}, "
                    f"여분 {sorted(value.keys() - props.keys())}"]
        return [failure for key, prop in props.items() for failure in schema_failures(value[key], prop, f"{path}.{key}")]
    if kind == "array":
        minimum, maximum = schema.get("minItems", 0), schema.get("maxItems", len(value))
        if not minimum <= len(value) <= maximum:
            return [f"schema {path}: 배열 길이 범위 {minimum}–{maximum} (현재 {len(value)})"]
        return [failure for index, item in enumerate(value)
                for failure in schema_failures(item, schema["items"], f"{path}[{index}]")]
    if kind == "string":
        minimum = schema.get("minLength", 0)
        if len(value.strip()) < minimum or len(value) > schema.get("maxLength", len(value)):
            return [f"schema {path}: 문자열이 비어 있거나 너무 김"]
        if schema in (CARD_ID, CARD_REF, PREMISE_SOURCE):
            pattern_matches = re.fullmatch(schema["pattern"], value)
        else:
            pattern_matches = re.search(schema.get("pattern", ""), value)
        if not pattern_matches:
            return [f"schema {path}: 텍스트 형식 불일치 ({value!r})"]
    if kind == "integer" and value < schema.get("minimum", value):
        return [f"schema {path}: {schema['minimum']} 이상 필요"]
    if kind == "integer" and value > schema.get("maximum", value):
        return [f"schema {path}: {schema['maximum']} 이하 필요"]
    return []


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
    kinds = {card["kind"] for card in cards}
    roles = {card["role"] for card in cards}
    if len(titles) != len(cards):
        failures.append("cards_plan: 카드 제목은 고유해야 함")
    if len(ids) != len(cards):
        failures.append("cards_plan: 카드 ID는 고유해야 함")
    if not 4 <= len(rooms) <= 6:
        failures.append(f"cards_plan: 말판 방 4–6곳 필요 (현재 {len(rooms)}곳)")
    if len(kinds) < 3 or "item" not in kinds:
        failures.append("cards_plan: item 포함 서로 다른 종류 3개 이상 필요")
    if "negative" not in roles or not roles & {"trick", "meta"}:
        failures.append("cards_plan: negative와 trick 또는 meta 역할 모두 필요")
    card_fields = schema["properties"]["cards_plan"]["items"]["properties"]
    room_ids = set(card_fields["room"]["enum"])
    person_ids = set(card_fields["speaker"]["anyOf"][0]["enum"])
    for index, card in enumerate(cards):
        path, kind = f"cards_plan[{index}]", card["kind"]
        if kind == "item" and card["art"] is None:
            failures.append(f"{path}.art: item에 등록된 이미지 ID 필요")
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
    if require_zero_evidence and "zero_perjury" not in patterns:
        failures.append("rounds_plan: zero_* 반박 정답 최소 하나 필요")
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
            if action.get("zero_evidence"):
                pattern = f"zero_{action.get('zero_evidence_mode')}"
            elif combo := action.get("combo"):
                pattern = f"combo_{combo['mode']}"
            else:
                pattern = "card"
            winners.append((prefix + pattern, link))
    return winners


def action_requirement_failures(case, *, require_zero_evidence=False, require_agree=False):
    patterns = {pattern for debate in case.get("debates", ()) for pattern, _ in round_winners(debate)}
    failures = []
    if require_zero_evidence and not patterns & {"zero_perjury", "zero_lemma"}:
        failures.append("zero_* 반박 정답 최소 하나 필요")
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
        for field in fields:
            if cards[card_id][field] != planned_cards[card_id][field]:
                failures.append(f"cards[{card_id!r}].{field}: 설계도의 {planned_cards[card_id][field]!r} 필요")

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
            if ((link.get("agree") or {}).get("zero_evidence")
                    and not (link.get("followup") or debate.get("followup"))):
                failures.append(f"E008 {path}.{link['word']}.agree: 증거 없는 동의에 후속 질문(followup)이 없습니다.")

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
    "E000": 1, "E008": 1, "E009": 1, "E010": 1, "E005": 2, "E006": 2,
    "E001": 3, "E004": 3, "E007": 3, "E011": 3,
}
SCHEMA_PREFIXES = ("schema ", "parse ", "사건 형식 또는 ASP 오류:", "사건 전체가 모순", "StoryCase.validate_pack:")
ASP_PARSE_ERRORS = {"syntax error", "parsing failed"}
LOGIC_FINDING = re.compile(
    r"^토론 \d+(?: '.*?'(?:\.agree)?)?: .*(?:엔진 판정|정답 행동이|동의가 증명되지 않음|깨지지 않음|"
    r"반론이 함께 성립|깨지는 고리|block이 backed/lack|반론 유형|반론 문구가 평서형)"
    r"|^토론 \d+(?: '.*?'(?:\.agree)?)?: 정답 카드가 \d+장"
    r"|^읽어 넣기 .*: (?:켜면 사건이 모순|토론 .* 판정이 바뀜)"
    r"|^진상 .* 증거로 정해지지 않음|^debates(?:\[.*?\])?(?:\.|:)"
    r"|^(?:rules|readings|truth|table\.participants|title|scenario_art): "
    r"|^roles\[.*?\]\.role: "
    r"|^cards(?:\[.*?\])?\.(?:art|from_debate|kind|role|room|speaker|subject|text): "
    r"|^cards(?:\[.*?\])?(?:\.(?:title|room|kind|role))?: .*설계도"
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


def _asp_parse_failures(case):
    failures = []
    for path, source in _asp_blocks(case):
        messages = []
        try:
            ast.parse_string(source, lambda _node: None,
                             logger=lambda _code, message: messages.append(message.strip()))
        except RuntimeError as exc:
            detail = messages[0] if messages else str(exc)
            lines = source.splitlines()
            position = re.match(r"<string>:(\d+):", detail)
            snippet = lines[min(int(position[1]), len(lines)) - 1] if position and lines else source
            failures.append(f"schema {path}: ASP 구문 오류 ({snippet[:160]!r}) — {detail}")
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
        failures = check_compile(case, blueprint, board=board, intro_slots=intro_slots, person_ids=person_ids,
                                 allow_card_title_edits=allow_card_title_edits)
        solver_findings = verify(case, stage="logic", v2=True, pack_dir=pack_dir, slo=True, strict_warn=strict_warn)
    except (ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
        if str(exc) in ASP_PARSE_ERRORS and (parse_failures := _asp_parse_failures(case)):
            return Diagnostics(parse_failures)
        return Diagnostics([f"schema output: {exc}"])
    generic_parse_findings = {f"사건 형식 또는 ASP 오류: {message}" for message in ASP_PARSE_ERRORS}
    if generic_parse_findings.intersection(solver_findings) and (parse_failures := _asp_parse_failures(case)):
        solver_findings = [
            *parse_failures, *(failure for failure in solver_findings if failure not in generic_parse_findings),
        ]
    return Diagnostics(list(dict.fromkeys([*failures, *solver_findings])), solver_checked=True)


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
    core, open_text, rules, cards, debates, _, guilty, _ = lint._normalize(case)
    if guilty is None:
        return {}
    signatures = lint._core_signatures(core, guilty)
    base = [core, open_text, *(rule.asp for rule in rules)]
    full_case = [
        *base, *(card.asp for card in cards.values()),
        *(fact.asp for debate in debates for fact in debate.establishes),
        *(fact for debate in debates for link in debate.links for fact in link.establishes),
    ]
    worlds = {}
    paths = [()]
    for index, debate in enumerate(debates):
        round_location = f"debates[{index}]"
        held = {name: card.asp for name, card in cards.items() if card.from_debate <= index}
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
                    if action.zero_evidence_mode == "perjury" and location in locations:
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
        worlds["case"] = [{"proven": path, **_world_examples([*base, *path], guilty, signatures)} for path in paths]
    return worlds
