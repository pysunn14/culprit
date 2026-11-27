"""Model-facing Stage 1A and 1B contracts, separate from case verification."""

import re

from culprit.story.naf import NAF_TEMPLATES

from .pipeline_support import BOARD_CONNECTIONS_RULE, array_schema, nullable, object_schema, string_enum

TEXT = {"type": "string", "minLength": 1}
ASP_PROGRAM = {**TEXT, "pattern": r"^[ -~\r\n]+$"}
ASP_OPEN = {"type": "string", "pattern": r"^[ -~\r\n]*$"}
ASP_STATEMENT = {**TEXT, "pattern": r"^[ -~]+\.[ \t]*$"}
ASP_QUERY = {**TEXT, "pattern": r"^[ \t\r\n]*:-[ -~\r\n]+\.[ \t\r\n]*$"}
COMBO_OBJECT = object_schema(mode=string_enum(("shift", "joint")), claim=nullable(ASP_QUERY), prompt=nullable(TEXT))
# Escape literal brackets and backslashes so every displayed line can round-trip.
ESCAPED_MARKUP = r"\\[\[\]\\]"
MARKUP_CHAR = rf"(?:[^\[\]\\]|{ESCAPED_MARKUP})"
MARKUP_NONSPACE = rf"(?:[^\s\[\]\\]|{ESCAPED_MARKUP})"
MARKED_LINE = {**TEXT, "pattern": rf"^({MARKUP_CHAR}*)\[\[(\s*{MARKUP_NONSPACE}{MARKUP_CHAR}*)\]\]({MARKUP_CHAR}*)$"}
BOOLEAN = {"type": "boolean"}
COUNT = {"type": "integer", "minimum": 0}
SCHEMA_TYPES = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool, "null": type(None)}
TIME = {**TEXT, "pattern": r"^(?:[01]\d|2[0-3]):[0-5]\d$"}
CARD_ROLES = ("alibi", "trick", "meta", "negative", "context")
PATTERNS = ("card", "combo_shift", "combo_joint", "zero_perjury", "agree_card")
ZERO_PATTERNS = {"zero_perjury"}
BRIEFING_ID = re.compile(r"b(?:0|[1-9][0-9]*)")
INTRO_IDS = ("b0", "b1", "b2", "b3")
CARD_ID = {**TEXT, "pattern": r"^c[1-9][0-9]*$"}
CARD_TITLE = {**TEXT, "pattern": r"[가-힣]"}
CARD_REF = {**TEXT, "pattern": r"^card:c[1-9][0-9]*$"}
PREMISE_SOURCE = {**TEXT, "pattern": r"^(?:b[1-3]|card:c[1-9][0-9]*)$"}
GLOSS_INSTRUCTIONS = "gloss에는 플레이어가 그 자리에서 알아차리는 포석 하나를 자연스러운 한국어 한 줄로 쓴다. exposes:, common=, requires: 같은 작성 메모나 ASP 원자를 넣지 않는다."

COMMON_INSTRUCTIONS = """common=true는 UI의 board_connections에서 이미 보이는 고정 방 연결·통행·열쇠 조건과 모든 사건에 적용되는 보편적 세계·논리·판정 규칙에만 쓴다. 방 연결은 공개된 말판 정보이므로 premises_plan이나 exposes에 싣지 않는다.
장치 작동 방식, 피해자의 습관, 봉인이나 잠금장치의 작동·기록 절차, 매트 절차, 부재를 추론하는 사건별 정상 기대치는 common=false다. 그런 규칙마다 requires에 필요한 ground atom을 명시하고 각 원자를 앞서 보여 주는 브리핑이나 카드의 exposes에 싣는다."""
BRIEFING_INSTRUCTIONS = """브리핑 b0은 테이블에서 읽는 저녁 모임의 시작과 갈등이다. 논리 판정 조건이나 ‘쓰러진 주인과 접촉한 사람은 한 명’ 같은 진상 전제를 말하지 않으며 exposes는 0개다.
b1은 손님들이 흩어지고 각자 구체적인 행동을 하는 문단이다. 방 연결을 순서대로 설명하지 않는다. b2는 범행 직전의 신호나 사건, b3은 발견 순간과 등장인물의 충격을 그린다.
b1부터는 사건 속 인물이 겪은 일만 서술하고 ‘말판’, ‘칸에서’, ‘역할 카드’, ‘플레이한다’, ‘보드게임’ 등 테이블 표현을 쓰지 않는다. b1·b2·b3에 공개하는 독립 포석은 각 2개 이하, 도입 전체 4개 이하다. 그 밖의 포석은 카드에서 보여 준다."""
FOLLOWUP_INSTRUCTIONS = """후속 질문은 질문하기 전에 플레이어가 이미 보거나 들은 사실(V_t) 또는 앞 라운드에서 칠판에 확정한 사실만 확인한다. 정답과 오답 선택지 모두 새 목격담이나 아직 공개되지 않은 증언을 들려주는 데 쓰지 않는다. 답을 골라야 처음 알 수 있는 사실을 묻지 않는다."""
E012_INSTRUCTIONS = """E012를 피하려면 정답 링크와 라운드의 establishes에는 정답 행동 직전의 문맥(Gamma_t)에 실제로 제출한 카드를 더했을 때 그 문맥의 모든 안정 모델에서 성립하는 양의 ground atom과 무결성 제약만 쓴다. Gamma_t에는 공개된 전제, 공개 조건을 충족한 규칙, 앞 라운드에서 칠판에 확정한 사실이 포함된다. 같은 라운드에 정답으로 인정되는 모든 카드 조합에서 성립해야 한다. 손에 있어도 제출하지 않은 카드나 아직 확정되지 않은 결론을 근거로 쓰지 않는다. 동의 정답에는 카드를 제출한다.
증거 없이 위증을 입증하는 반박 정답 zero_perjury에서만 lied, perjury, contradicted, false_claim, exposed_lie 술어로 새 위증 사건을 기록할 수 있다. 정답 링크와 라운드의 establishes를 합해 위증 원자는 최대 한 개이며, 첫 인수는 반박당한 고리의 화자 인물 ID다. 위증 원자를 추가한 문맥은 모순이 없어야 하며, 다른 확정 사실과 제약은 각각 그 문맥에서 기존 규칙으로 도출되어야 한다. 같은 행동에서 추가되는 다른 결론을 근거로 쓰지 않는다."""
E006_INSTRUCTIONS = """E006을 피하려면 최종 칠판 문맥(Gamma_T)과 그 문맥에 마지막 토론 시작 때 실제로 보유한 카드(H_{T-1})를 더한 문맥에서 각각 진범의 유죄 모델이 성립하고 무죄 탈출 모델이 없어야 한다. 장면이 확정되면 마지막 토론까지 실제 공개된 카드만 보유한 카드에 포함한다."""
E011_INSTRUCTIONS = """E011을 피하려면 카드 한 장으로 용의자 3명 이상을 한꺼번에 제외하지 않는다. 최종 라운드는 alibi 카드만으로 풀리지 않게 한다. trick, meta, negative 중 하나 이상의 카드를 정답에 쓰거나 증거 없는 위증 정답(zero_perjury)으로 마무리한다."""
ASP_INSTRUCTIONS = """core, open, rules·readings·cards의 asp와 각 링크의 claim, counter.asp, combo.claim, agree.combo.claim에는 출력 가능한 ASCII 문자와 줄바꿈만 사용해 Clingo ASP를 쓴다. 시각 상수는 21:10 대신 t2110처럼 쓴다.
claim, counter.asp, null이 아닌 combo.claim과 agree.combo.claim에는 무결성 제약만 쓴다. 모든 문장은 :- 로 시작하고 마침표로 끝난다. 예: claim은 ":- not atom.", counter.asp는 ":- atom."으로 쓴다.
링크와 라운드의 establishes에는 항목마다 ASCII ASP 문장 하나를 한 줄에 쓰고 마침표로 끝낸다. 마침표 뒤에는 공백이나 탭만 허용한다. exposes, requires, holds, truth에는 마침표 없이 ground atom을 쓴다."""
LINK_INSTRUCTIONS = r"""line에서 빨간 단어를 [[장부]]처럼 한 곳만 표시한다. 예: "그때 [[장부]]를 펼쳤어요." 별도 word 필드는 없다. 문자 그대로의 대괄호와 역슬래시는 \[, \], \\로 표시한다.
한 라운드의 정답 행동은 반박(expect=break)과 동의(agree.expect=agree)를 합쳐 정확히 하나다. 같은 단어에 반박·동의 양 버튼이 있으면 두 판정에서 같은 증거 조합을 정답으로 쓰지 않는다.
반박 정답은 expect=break, block=null이다. 반박 오답은 expect=block이며 block=backed(반론이 배제됨) 또는 lack(둘 다 가능)이고 링크의 combo는 null이다. agree_card에서는 링크의 expect=block, agree.expect=agree를 쓴다. agree가 있으면 holds에는 발언이 단언하는 ground atom을 적고 text에는 그 확인 문구를 쓴다. 오답 동의는 agree.expect=block으로 두며, 동의 버튼이 없으면 agree=null이다. 두 행동이 모두 오답인 링크의 followup은 null이다."""
RULE_SCOPE_INSTRUCTIONS = """카드의 관찰 술어 및 중간 결론에 일반적으로 적용되는 추론 규칙은 common=true, requires=[]로 둔다. 예: dries(X) :- wet(X), warm(X).
사건에만 적용되는 절차나 습관은 common=false로 두고 requires에 해당 절차나 습관을 밝힌 ground atom만 적는다. 예: requires=["local_schedule(evening)"]. 그 원자를 반드시 exposes에서 먼저 공개한다. 규칙 본문의 중간 결론이나 core의 선택 원자를 requires로 복사하지 않는다."""
GLOSS_PAIR_INSTRUCTIONS = """roles와 exposes_by_role의 exposes를 모두 모아 서로 다른 원자와 premise_glosses의 id가 일대일로 대응하는지 확인한다. 원자를 추가하거나 바꾸면 같은 id의 gloss도 함께 적는다."""
DUAL_BUTTON_INSTRUCTIONS = """라운드마다 debates[i].links에서 agree가 null이 아닌 항목을 세고, 그 개수가 blueprint.rounds_plan[i].dual_button_count와 일치하는지 반환 전에 각각 확인한다."""
COMPILE_INSTRUCTIONS = f"""검증된 Phase 4 설계도(blueprint)를 RFC-002 사건 JSON으로 컴파일한다. 제목, 표지 문양, 범인, 카드 ID·제목·종류·역할·말판 방과 라운드별 대표 화자·정답 패턴·공방 수를 유지한다.
{BOARD_CONNECTIONS_RULE}
{ASP_INSTRUCTIONS}
core에는 범행 시각·장소·방법과 cause(murder(팩인물ID)) 또는 culprit(팩인물ID) 같은 선택 원자를 둔다. 처음에는 서로 다른 무죄 탈출 모델을 남긴다.
{E006_INSTRUCTIONS}
open의 관찰 사실과 카드 ASP는 사건 세계의 독립 사실 조각이다. cards는 전부 from_debate=0이며, text에는 직접 관찰만 1–2줄 120자 이내로 쓴다. 카드 제목에서 정답 단어와 반론의 핵심어를 피한다.
rules에 사건 인과 규칙을 준다. rules 중 적어도 3분의 1은 core의 선택 원자를 참조하고, requires를 명시한 common=false 규칙을 최소 하나 포함한다.
{COMMON_INSTRUCTIONS}
{RULE_SCOPE_INSTRUCTIONS}
naf_templates는 실제 엔진의 NAF 기본값 예시다. 세계관에 적용할 수 있는 규칙을 골라 조정한다. 예외를 입증하면 기본 추론이 철회되어야 한다. 기본값 규칙의 결론 자체를 establishes에 하드 팩트로 쓰면 안 된다.
readings는 카드를 빼면 가능성 일부를 없애되 각 카드 판정은 보존하는 제약이다. truth에는 모두 증명되는 ground atom만 적는다.
briefing의 네 문단에 해당하는 roles의 id는 b0, b1, b2, b3이다. 각 항목에서 말판 방, 등장인물, 해당 intro_slots 이름을 지정한다.
{BRIEFING_INSTRUCTIONS}
premises_plan의 장면 포석을 해당 roles의 exposes에 ground atom으로 싣고, 카드 포석은 exposes_by_role의 id에 card:c1처럼 카드 ID를 써서 exposes에 싣는다.
premise_glosses의 id는 exposes에 실은 ground atom이다. 설계도에서 정한 각 포석의 한국어 gloss를 그대로 유지한다. {GLOSS_INSTRUCTIONS} open에 숨어 있는 사건 전제나 requires의 기대치 포석을 빠뜨리지 않는다.
{GLOSS_PAIR_INSTRUCTIONS}
토론마다 대표 화자를 달리하고 다른 팩 출연진도 고리에 섞는다. 플레이어는 화자가 될 수 없다. 결론 고리는 정답으로 삼지 않는다. link.line의 시간은 ‘저녁 여덟 시 반’처럼 말하는 한국어로 쓰고 20:30이나 20시 30분 같은 24시간제 표기는 쓰지 않는다. 마지막 토론의 opens는 빈 문자열이다.
{LINK_INSTRUCTIONS}
{DUAL_BUTTON_INSTRUCTIONS}
claim과 counter.asp는 상호 배제되는 ASP 제약이다. counter.text는 독립 문장으로 ‘다’로 끝난다.
카드 정답은 카드 제출 전 성립하지 않아야 한다. 카드 한 장으로 끝나는 반박은 앞 라운드 칠판의 독립 사실이 없으면 정답이 될 수 없다.
combo_joint는 mode=joint와 claim=null을 쓰고 첫째나 둘째 카드 단독으로는 같은 주장을 깨지 못하게 한다. combo_shift는 mode=shift에 새로운 두 번째 claim을 쓴다. 첫 카드로 첫 주장을 배제하되 두 번째 주장은 가능해야 한다. 둘째 카드를 더하면 첫 주장의 배제가 유지되고 두 번째 주장도 배제되어야 한다.
증거 없는 정답은 위증 반박(zero_perjury)만 쓴다. 반박 링크에 zero_evidence=true와 zero_evidence_mode=perjury를 쓰고 카드나 combo 없이 칠판에서 검증한다. 링크가 증명한 establishes만으로 생존 무죄 모델이 엄격하게 줄어야 한다. agree의 zero_evidence는 false, zero_evidence_mode는 null이다.
증거 없는 반박에는 링크의 followup을 반드시 채운다. followup의 options는 고유한 문구, 정확히 한 correct=true를 가져야 한다. 인물을 묻는 옵션의 person은 팩 인물 ID다. 선택지에 따라 답하는 실제 대사는 다음 단계에서 쓴다.
{FOLLOWUP_INSTRUCTIONS}
{E012_INSTRUCTIONS}
라운드의 정답 링크 establishes와 라운드 자체 establishes를 누적한다. 오답에서는 사실을 더하지 않는다. 비최종 확정 사실은 이후 증명에서 실제로 필요해야 한다. 모든 라운드 종료 때 직전 무죄 탈출 모델의 진부분집합만 살아남아야 한다.
E004를 피하려면 정답 판정에 보이는 독립 사실 두 개 이상과 의미 있는 인과 규칙이 필요해야 한다. 가짜 중계 규칙, 같은 관찰을 복제한 사실, 직접 정답을 적은 BRIEFING/카드를 만들지 않는다.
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
cards_plan은 말판 방 4–6곳의 카드 7–9장이다. id에는 c1, c2, …처럼 서로 다른 카드 ID를 주고 title에는 화면에 보여 줄 한국어 이름을 쓴다. place/person에는 해당 subject를 넣는다. 확인된 사실을 지도에 표시할 때만 map_pin을 쓴다. 관찰 한두 개를 1–2줄, 120자 이내로 적고 카드 제목에 답을 넣지 않는다.
카드의 role은 alibi, trick, meta, negative, context 중 하나다. negative와 trick 또는 meta를 실제 추리에 쓴다. 부재를 추론하게 하는 정상 기대치와 사건 특수 전제는 앞서 공개할 briefing 문단 b1·b2·b3이나 card:c1 형태의 카드 참조에 두고 premises_plan에 source와 한국어 gloss를 하나씩 적는다. {GLOSS_INSTRUCTIONS}
rounds_plan은 요청된 라운드 수를 그대로 쓰고 각 라운드에서 정답 고리 하나, 그 고리가 없애는 구체적 무죄 가설, 새 확정 사실, 대표 화자, 빨간 단어 최소 4개와 공방 버튼 수를 설계한다. 앞에서 확정한 사실은 다음 추리에 필요해야 한다. 첫 라운드에는 단독 반박 카드 대신 콤보 또는 별개의 독립 사실에 기대는 다른 패턴을 쓴다.
{E011_INSTRUCTIONS}
콤보(combo_joint 또는 combo_shift)와 후속 질문(has_followup)을 각각 최소 한 라운드에 넣는다. 증거 없이 답하는 패턴은 위증 반박(zero_perjury)만 허용한다. 위증 반박은 has_followup=true로 두고 답을 확인할 목격자를 계획한다.
정답을 낼 때까지 칠판에 확정된 사실과 그 정답 행동에 제출한 증거에서 결론이 나와야 한다. 증거 없이 위증을 입증하는 반박(zero_perjury)에서는 그 화자의 위증을 사실 하나로 확정할 수 있다. 동의 정답은 카드를 제출하는 agree_card로 계획한다.
{FOLLOWUP_INSTRUCTIONS}
dual_button_count는 한 단어에 반박과 동의 버튼이 모두 있는 빨간 단어 수다. 라운드별 0개 또는 2개 이상이며 동의가 정답인 라운드에는 최소 2개가 필요하다. 동의 정답과 비동의 정답이 섞이면 비동의 라운드 중에도 최소 하나에 2개 이상의 양 버튼 단어를 둔다.
scenario_art는 목록의 사건 분위기에 맞는 표지 문양 하나를 고른다. 목록이 없으면 null이다. 제목·표지에는 진상 스포일러를 넣지 않는다.
이 응답에서는 ASP, 재판 대사, 장면 본문을 쓰지 않는다."""
    if require_zero_evidence:
        prompt += "\n반박 증거 없음 정답(zero_perjury)을 최소 한 라운드에 둔다."
    if require_agree:
        prompt += "\n동의 정답(agree_card)을 최소 한 라운드에 둔다."
    return prompt, schema


def compile_contract(legacy_schema, context):
    fields = legacy_schema["properties"]
    room = string_enum(context["rooms"])
    person = string_enum(person["id"] for person in context["people"])
    null = {"type": "null"}
    combo = nullable(COMBO_OBJECT)
    followup = object_schema(
        prompt=TEXT,
        options=array_schema(object_schema(label=TEXT, correct=BOOLEAN, person=nullable(person)), 2),
    )
    zero = {"zero_evidence": {**BOOLEAN, "enum": [True]}, "zero_evidence_mode": string_enum(("perjury",))}
    ordinary = {"zero_evidence": {**BOOLEAN, "enum": [False]}, "zero_evidence_mode": null}
    agree_fields = {"text": TEXT, "holds": array_schema(TEXT, 1)}
    agree_winner = object_schema(**agree_fields, expect=string_enum(("agree",)), combo=combo, **ordinary)
    agree_decoy = nullable(object_schema(**agree_fields, expect=string_enum(("block",)), combo=combo, **ordinary))
    debate_fields = fields["debates"]["items"]["properties"]
    link_fields = dict(debate_fields["links"]["items"]["properties"])
    del link_fields["word"]
    counter = object_schema(**{**link_fields["counter"]["properties"], "asp": ASP_QUERY})
    link_fields.update(line=MARKED_LINE, claim=ASP_QUERY, counter=counter, establishes=array_schema(ASP_STATEMENT))
    refute_winner = {**link_fields, "expect": string_enum(("break",)), "block": null}
    refute_decoy = {**link_fields, "expect": string_enum(("block",))}
    link = {"anyOf": [
        object_schema(**refute_winner, combo=null, followup=followup, agree=agree_decoy, **zero),
        object_schema(**refute_winner, combo=combo, followup=nullable(followup), agree=agree_decoy, **ordinary),
        object_schema(**refute_decoy, combo=null, followup=nullable(followup), agree=agree_winner, **ordinary),
        object_schema(**refute_decoy, combo=null, followup=null, agree=agree_decoy, **ordinary),
    ]}
    role = object_schema(**{
        **fields["roles"]["items"]["properties"],
        "id": string_enum(INTRO_IDS),
        "role": {"anyOf": [string_enum(context["intro_slots"]), CARD_REF]},
        "exposes": array_schema(TEXT),
    })
    rule = object_schema(id=TEXT, asp=ASP_PROGRAM, common=BOOLEAN, requires=array_schema(TEXT))
    readings = {
        **fields["readings"],
        "items": object_schema(**{**fields["readings"]["items"]["properties"], "asp": ASP_PROGRAM}),
    }
    card = object_schema(id=CARD_ID, **{**fields["cards"]["items"]["properties"], "title": CARD_TITLE, "asp": ASP_PROGRAM},
                         role=string_enum(CARD_ROLES))
    chronicle = object_schema(
        time=TEXT, place=nullable(room), summary=TEXT, source=string_enum(("scene", "card", "debate")),
        after_scene=nullable(COUNT), after_card=nullable(CARD_ID),
        after_debate=nullable({"type": "integer", "enum": list(range(context["debate_count"]))}),
    )
    schema = object_schema(**{
        **fields, "core": ASP_PROGRAM, "open": ASP_OPEN, "roles": array_schema(role, 1), "rules": array_schema(rule, 1),
        "readings": readings, "cards": array_schema(card, 7, 9),
        "debates": array_schema(object_schema(**{
            **debate_fields, "links": array_schema(link, 4), "establishes": array_schema(ASP_STATEMENT),
            "followup": nullable(followup),
        }), context["debate_count"], context["debate_count"]),
        "premise_glosses": array_schema(object_schema(id=TEXT, gloss=TEXT)),
        "exposes_by_role": array_schema(object_schema(id=CARD_REF, exposes=array_schema(TEXT, 1))),
        "chronicle": array_schema(chronicle, 1),
    })
    return COMPILE_INSTRUCTIONS, schema, {**context, "naf_templates": NAF_TEMPLATES}


def _link_discriminator_score(value, properties):
    agree = value.get("agree")
    agreement = properties["agree"]
    agree_matches = any(
        agree is None and option["type"] == "null"
        or isinstance(agree, dict) and option["type"] == "object"
        and agree.get("expect") in option["properties"]["expect"]["enum"]
        for option in agreement.get("anyOf", [agreement])
    )
    # Prefer the declared refutation action so a double win points to agree.expect.
    return (value.get("expect") not in properties["expect"]["enum"],
            value.get("zero_evidence") is not properties["zero_evidence"]["enum"][0], not agree_matches)


def schema_failures(value, schema, path="output"):
    """모델의 구조화 응답을 읽기 전에 이 계약에서 사용하는 타입과 범위를 검사한다."""
    if alternatives := schema.get("anyOf"):
        attempts = [(option, schema_failures(value, option, path)) for option in alternatives]
        if any(not failures for _, failures in attempts):
            return []
        matching = [(option, failures) for option, failures in attempts
                    if type(value) is SCHEMA_TYPES.get(option.get("type"))]
        if not matching:
            return [f"schema {path}: 허용된 형식과 일치하지 않음"]
        if isinstance(value, dict):
            if all({"expect", "zero_evidence", "agree"} <= option["properties"].keys() for option, _ in matching):
                return min(matching, key=lambda pair: (*_link_discriminator_score(value, pair[0]["properties"]),
                                                      len(pair[1])))[1]
        return min((failures for _, failures in matching), key=len)
    kind = schema["type"]
    if type(value) is not SCHEMA_TYPES[kind]:
        return [f"schema {path}: {kind} 형식 필요"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"schema {path}: 허용 목록에 없는 값 {value!r}"]
    if kind == "object":
        props = schema["properties"]
        missing = set(schema.get("required", props)) - value.keys()
        extra = value.keys() - props.keys()
        if missing or extra:
            return [f"schema {path}: 키 누락 {sorted(missing)}, 여분 {sorted(extra)}"]
        if schema == COMBO_OBJECT:
            # Enforce the mode-dependent claim locally to keep one object branch in the model contract.
            if value["mode"] == "joint" and value["claim"] is not None:
                return [f"schema {path}.claim: joint combo must set claim=null"]
            if value["mode"] == "shift" and value["claim"] is None:
                return [f"schema {path}.claim: shift combo requires claim"]
        return [failure for key, prop in props.items() if key in value
                for failure in schema_failures(value[key], prop, f"{path}.{key}")]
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
        pattern = schema.get("pattern", "")
        is_asp = schema in (ASP_PROGRAM, ASP_OPEN, ASP_STATEMENT, ASP_QUERY)
        if is_asp or schema in (CARD_ID, CARD_REF, PREMISE_SOURCE, MARKED_LINE):
            pattern_matches = re.fullmatch(pattern, value)
        else:
            pattern_matches = re.search(pattern, value)
        if not pattern_matches:
            expected = "ASCII ASP" if is_asp else "텍스트"
            if schema == MARKED_LINE:
                expected = "[[단어]] 표시 한 곳"
            elif schema == ASP_QUERY:
                expected = "ASCII ASP 무결성 제약(:- ... .)"
            return [f"schema {path}: {expected} 형식 불일치 ({value!r})"]
    if kind == "integer" and value < schema.get("minimum", value):
        return [f"schema {path}: {schema['minimum']} 이상 필요"]
    if kind == "integer" and value > schema.get("maximum", value):
        return [f"schema {path}: {schema['maximum']} 이하 필요"]
    return []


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


def _lower_debates(debates):
    def lower(link, path):
        if "word" in link:
            return link  # Plain case records already carry the verifier's representation.
        line = link.get("line")
        match = re.fullmatch(MARKED_LINE["pattern"], line) if isinstance(line, str) else None
        if match is None:
            raise ValueError(f"{path}.line: [[단어]] 표시 한 곳 필요")
        left, word, right = (re.sub(ESCAPED_MARKUP, lambda match: match[0][1:], part) for part in match.groups())
        return {**link, "word": word, "line": left + word + right}

    return [
        {**debate, "links": [lower(link, f"debates[{i}].links[{j}]") for j, link in enumerate(debate["links"])]}
        for i, debate in enumerate(debates)
    ]


def mark_debate_lines(debates):
    """Re-encode decoded debates when a repair updates the compiler's candidate."""
    def mark(link):
        left, word, right = link["line"].partition(link["word"])
        if not word:
            raise ValueError(f"빨간 단어가 대사에 없음: {link['word']!r}")
        left, word, right = (re.sub(r"[\[\]\\]", lambda match: "\\" + match[0], part) for part in (left, word, right))
        marked = {**link, "line": f"{left}[[{word}]]{right}"}
        del marked["word"]
        return marked

    return [{**debate, "links": [mark(link) for link in debate["links"]]} for debate in debates]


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
        case["debates"] = _lower_debates(case["debates"])
        for key, value_field in (("premise_glosses", "gloss"), ("exposes_by_role", "exposes")):
            case[key] = {name: value[value_field] for name, value in named_records(output[key], key).items()}
    return case


COMPILE_PATCH_INSTRUCTIONS = f"""컴파일 실패 위치와 검증 반례를 보고 필요한 설계도 조각만 수정한다. 허용된 필드만 반환한다.
open과 truth 전체를 바꿀 때만 값을 넣고 유지할 때는 null을 쓴다. 배열은 변경이 없으면 빈 배열이다.
rules_upsert, readings_upsert, cards_upsert에는 고칠 기존 ID 또는 새 ID의 완전한 레코드를 넣는다. 삭제는 rules_remove와 readings_remove에 ID를 쓴다. 카드 ID와 설계도 정답 패턴은 유지한다. 증거 형태에 맞는 그림이 없으면 art=null로 둔다.
debates_replace에는 바꿀 토론의 0부터 시작하는 index와 완전한 debate 레코드를 넣는다. 기존 토론 순서를 유지한다. 생존 세계가 주어지면 제시된 세계를 기각할 근거와 판정만 고친다.
{ASP_INSTRUCTIONS}
{LINK_INSTRUCTIONS}
{RULE_SCOPE_INSTRUCTIONS}
{DUAL_BUTTON_INSTRUCTIONS}
{E006_INSTRUCTIONS}
{E012_INSTRUCTIONS}"""

T4_PATCH_INSTRUCTIONS = f"""T1–T3 검증을 통과한 사건의 T4 실패 목록에 나온 문제만 고친다.
카드 제목은 정답 단어나 반론의 핵심어를 드러내지 않는 물건·기록 이름으로 쓴다. card_titles와 card_map_pins의 id에는 c1 같은 기존 카드 ID를 쓴다. map_pin에는 카드가 직접 확인한 말판 위치와 인물 ID만 둔다. 그런 위치가 없으면 null을 쓴다.
exposes_by_role의 id는 card:c1 같은 기존 카드 참조다. roles_exposes의 id는 b1 같은 기존 briefing 역할 ID다. 각각 수정할 곳의 노출 원자 목록을 반환한다. 카드의 노출을 모두 지우려면 빈 exposes를 준다. b0에서 포석을 공개할 수 없고 b1·b2·b3은 각 2개, 도입 전체 4개 이하다.
{GLOSS_INSTRUCTIONS} premise_glosses의 id에는 노출하는 ground atom을 쓴다. rule_scopes에서는 기존 규칙 ID의 common 및 requires만 바꿀 수 있다.
{GLOSS_PAIR_INSTRUCTIONS} 수정한 위치에 새로 노출되는 원자의 id와 gloss를 함께 반환한다.
{RULE_SCOPE_INSTRUCTIONS}
T4 패치에서는 기존 규칙의 common이 false이거나 생략되어 있으면 common=true로 바꿀 수 없다.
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
