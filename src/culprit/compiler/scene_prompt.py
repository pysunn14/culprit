"""이해의 자연스러움과 스토리게임 호흡을 중심으로 장면 대사 생성 프롬프트를 조립한다."""

import json

from .case_v2_checks import card_titles
from .pipeline_support import BOARD_CONNECTIONS_RULE, board_connections
from .skeleton import EVIDENCE_HANDOFF, HERE, card_ref, load_pack_metadata, normalize_card_ref, pack_person_names, read_json
from .scene_v2_checks import TABLE_RULES, scenario_terms

HOST_PARTICIPATION = (
    "진행자는 플레이어와 다른 인물이며 손님이자 용의자 중 한 명이다. 어느 장면에서든 "
    "손님 전체를 말할 때는 진행자 자신도 포함해 실제 인원수에 맞는 ‘우리 다섯’, 또는 ‘다들’처럼 말한다. "
    "별도로 행동한 일부를 언급할 때는 그 행동을 한 사람이나 범위를 구체적으로 말한다."
)
TABLE_SCENARIO = (
    "at_table이 true인 장면은 착석과 환영 인사가 끝난 뒤, 진행자가 시나리오 카드를 소리 내어 읽고 "
    "다른 참가자들이 들으며 이야기하는 구간이다. 인사, 자기소개, 게임 이름 소개는 환영 단계에서 끝났다. "
    "역할 카드, 승리 규칙, 시작 선언은 이 장면 뒤에 이어진다. 말판이나 시나리오 카드 같은 표현은 "
    "테이블에서 쓸 수 있고, 저택의 역할극 장면에서는 meta_words를 쓰지 않는다."
)
PREMISE_REVEALS = (
    "슬롯의 exposes는 독자가 그 장면에서 처음 알거나 직접 확인하는 전제 ID다. "
    "expose_glosses의 한국어 설명을 참고해 각 전제의 내용을 그 장면의 자연스러운 대사로 말하거나 "
    "눈앞에서 확인되는 모습으로 분명히 보여 준다. 그 내용을 담은 fact 줄의 refs에 전제 ID를 넣는다. "
    "ID만 붙이거나 전제의 내용을 독자가 이미 알고 있다고 가정하지 않는다. "
    "아직 expose되지 않은 전제를 앞선 장면에서 말하거나 암시하지 않는다. 전제 ID는 대사 안에 적지 않는다."
)

INSTRUCTIONS = """장면 뼈대의 순서대로 슬롯마다 한국어 장면 하나를 쓴다.
최우선 목표는 '이해의 자연스러움'과 '여유 있는 스토리게임 호흡'이다. 서술자나 배경 그림 없이 대사만 한 칸씩 넘겨 읽는 사람이 지금 어디서 무슨 일이 벌어지는지, 방금 나온 사실이 무슨 뜻인지, 다음엔 무엇을 확인할지를 급하지 않고 자연스럽게 따라가게 써야 한다.

1. 한 말풍선 = 한 순간, 자연스럽고 생기 있는 호흡 (요약 보고·기계적 단답 금지):
   - 모든 대사는 캐릭터 말투와 감정이 살아 있는 자연스러운 1~2문장으로 쓰며, 글자 수는 반드시 checks.max_line_chars 이하(권장 32~72자)로 유지한다.
   - "응, 같이 가.", "고마워.", "이따 봐요.", "그래, 천천히 해."처럼 10자 안팎의 무미건조한 단답 핑퐁을 연달아 붙이지 않는다. 반응이나 맞장구라도 인물의 성격·말버릇·상황 감정이 자연스럽게 묻어나게 1~2문장으로 살려 쓴다.
   - 시간 순서로 벌어지는 일이나 카드 안의 여러 사실을 말풍선 하나에 뭉쳐 요약하지 않는다. 예컨대 전화가 울리고, 목소리가 들리고, 소리가 나고, 기다리는 흐름이라면 터치 한 번에 한 순간씩 쪼개어 실시간으로 겪듯 보여 준다.
   - 같은 이유로, 카드 하나에 사실이 서너 개 들어 있으면 한 줄에 다 읽지 말고 사실 하나씩 떼어 꺼내며 사이에 질문(question), 뜻풀이(meaning), 짧은 반응(banter)을 끼워 넣는다.

2. 질문 -> 사실 -> 뜻풀이 + 잠깐 머무는 여운 (빈 동작 잔소리 금지):
   - 사실(fact)은 뜬금없이 던지지 말고 앞줄의 질문(question)에 답하거나 직전 흐름을 받아 한 번에 하나씩 꺼낸다. 연속으로 fact를 checks.max_consecutive_facts 줄 넘게 쌓지 않는다.
   - 사실 뒤에는 방금 들은 사실이 상황에서 무슨 뜻인지 쉬운 일상어로 되짚는 meaning 줄을 붙인다. 낯선 용어가 처음 나오면 짧게 되묻고 쉬운 말로 풀어 준다.
   - 중요한 순간이나 뜻밖의 사실 뒤에는 바로 다음 질문으로 꺾지 말고, 인물이 잠깐 멈칫하거나 놀라거나 관계가 드러나는 짧은 여운(banter 또는 짧은 탐정 속마음)을 자연스럽게 섞는다. 다만 증거 장면에서 banter는 checks.evidence_max_banter_lines 줄 이하로 절제한다.
   - "화면에 코 닿겠다", "손가락 좀 떼", "어깨만 보여", "자리 비켜 줘", "목 빼고 보지 마", "눈이 뻑뻑해", "천천히 돌려 줘" 같은 자리 다툼이나 화면 보기 동작 잔소리는 절대 쓰지 않는다.

3. 공간과 참석자(place, present):
   - 한 장면은 한 장소에서 present 목록에 있는 인물끼리만 말한다. present에 없는 화자는 등장시키지 않는다.
   - 각자 방으로 흩어진 뒤 장면에서 다른 방 사람들의 혼잣말을 한 대화창에 섞지 않는다.
   - 같은 장소에서 이어지는 장면마다 "여기 확인 자리에서" 같은 장소 안내 문구를 기계적으로 되풀이하지 않고, 앞 장면의 의문이나 행동에서 자연스럽게 연다.
   - 탐정이 따로 자리를 지키는 장면(예: 직전 신호)에서 진행자는 자기 자신이 그 자리에 함께 앉아 있는 것처럼 말하지 않고, 시각이나 벨소리, 수화기 너머 목소리 같은 상황 안내만 짧게 전한다.
   - 발견 장면의 앞 3줄(접근)에서는 문 앞에 다가간 인물과 진행자만 말하고, 다른 손님들은 소란을 듣고 모여든 뒤부터 말한다.

4. 진행자 말투와 입말 시각:
   - 서술자 없이 진행자 본인의 말투(voices의 speech와 lines 기준, 예: 해요체)를 유지하며 상황과 시간만 자연스럽게 안내한다.
   - "~합니다", "~습니다", "~가 펼쳐집니다", "~이 재생됩니다", "~로 갑니다" 같은 보고체 삼인칭 지문 말투는 절대 쓰지 않는다.
   - "주인이 탁자 위에 영수증을 펼쳐요. 종이 끝이 손등에 살짝 걸려요."처럼 짧은 현재형 지문에 '-요'만 붙여 동작을 기계적으로 나열하지 않는다. 역할극에서 참석자들이 피해자를 '주인님'이라고 부르면 진행자도 '주인님'이라고 부르며, '주인이'라고 건조하게 낮추지 않는다.
   - 스토리게임 진행자가 NPC의 행동과 장면 전환을 플레이어에게 자기 말로 들려주듯, 인물에 맞는 높임과 ~시네요, ~시고요, ~거든요, ~인가 봐요 같은 입말 어미를 상황에 맞게 쓴다. "주인님이 손바닥으로 종이를 가만히 누르시네요. 이제 장부를 펴시고요."처럼 한 순간씩 말한다.
   - "19시 50분", "20시 2분" 같은 24시간 표기를 쓰지 않고 "저녁 7시 50분", "8시 2분"처럼 입말로 바꾼다.

5. 현재 진행형과 발견 장면의 완급·확인:
   - 테이블을 걷은 뒤부터 발견(발견과 정적)까지는 역할극 속 사건이 실제로 흘러가는 현재 진행형으로 쓴다. 발견 전 장면(준비와 이동, 직전 신호)을 사건 뒤 회상처럼 쓰지 않는다.
   - 발견 장면의 앞 3줄(접근)에는 죽음을 직접 말하지 않고 부르기, 정적, 문 열기로 천천히 다가간다.
   - 접근 직후 쓰러진 모습과 사망 확인(돌아가셨다/숨졌다 등)을 반드시 분명하게 그려 독자가 기절과 죽음을 헷갈리지 않게 한다.
   - "발견과 충격" 구획에는 새 수사 사실을 넣지 않고 충격과 위로만 담는다. "첫 이상한 점" 구획에서는 눈앞에서 바로 보이는 이상한 점만 짚고, 뒤쪽 증거 카드에 따로 나오는 공식 확인 내용은 그 카드 장면에서 본격적으로 확인한다.

6. 장면 끝 인과 연결과 스포일러 금지:
   - 모든 장면의 끝줄(handoff)은 방금 정리된 내용에서 다음 확인(또는 next_focus의 토론 의제)으로 넘어가는 자연스러운 이유나 의문으로 닫는다.
   - after_debate가 있으면 직전 토론(settled_agenda)이 방금 끝났다는 전제로, 그 결과를 짧게 정리하며 새 의문(next_question)으로 첫 장면을 연다. 토론 전 마지막 대사를 그대로 반복하지 않는다.
   - 장면은 의문과 표면적 사실 정리까지만 다룬다. 토론에서 깨질 지점이나 범인으로 이어지는 결론을 미리 말하지 않는다.

형식 규칙:
- 화자(speaker)는 short_name을 쓴다. 탐정 속마음은 괄호로 감싼다.
- turns는 {speaker, role, text, refs, effect} 객체의 배열이다.
- 슬롯의 kind 또는 role이 "발견과 정적"이면 접근 3줄 뒤 피해자의 모습이 처음 드러나는 한 줄에만 effect를 "discovery"로 쓴다. 발견 장면의 나머지 줄과 다른 모든 장면의 줄에는 effect를 null로 쓴다.
- role은 여섯 가지 중 하나다: anchor(장면 열기·상황 고정), question(독자 대리 질문·용어 되묻기·다른 가능성), fact(배경·카드의 구체 사실 한 조각), meaning(방금 나온 사실의 쉬운 말 뜻풀이·정리), banter(인물 관계 티격태격·충격·위로·짧은 여운), handoff(다음 장면이나 토론으로 넘어가는 계기).
- fact 줄에는 반드시 refs에 해당 ID를 넣고, question·meaning·banter·handoff 줄은 새 구체 사실을 직접 읊지 않는 한 refs를 빈 배열 []로 둔다.
- introduce의 사실을 배정된 장면에서 모두 언급하고, known에 있는 사실만 되짚는다. 카드의 기계 참조는 slots에 적힌 ID를 그대로 refs에 넣는다. 예를 들어 card:c1을 쓴다. 대사와 장면 제목에서 카드를 부를 때는 cards의 title 또는 card_titles에 적힌 이름을 자연스러운 한국어로 쓴다. title이 없는 예전 카드는 카드 키가 이름이다.
- reveals는 슬롯의 카드 키 배열을 그대로 쓰고, last_speaker가 있으면 그 화자의 handoff로 끝낸다. 생략 표시(...)는 망설임이나 정적에만 드물게 쓴다.
- carryover에는 다음 구간에서 이어받을 소품, 남은 의문, 감정선만 2~4개 짧게 정리한다."""

EXEMPLAR = {
    "주의": (
        "아래 장면은 전혀 다른 배경(별채 다과회와 온실)의 본보기다. "
        "짧은 말풍선 한 칸에 한 순간씩 쪼개는 호흡, 질문->사실->뜻풀이, 짧은 여운, 빈 동작 잔소리 없음, "
        "진행자의 입말, 발견 완급과 사망 확인 리듬만 참고하고 본보기의 장소·물건·시각·이름은 절대 가져오지 않는다."
    ),
    "scenes": [
        {
            "kind": "직전 신호 (본보기: 실시간 한 순간씩)",
            "turns": [
                {"speaker": "탐정", "role": "anchor", "text": "휴, 관리실에 앉으니까 이제 좀 숨이 트이네.", "refs": [], "effect": None},
                {"speaker": "진행", "role": "fact", "text": "지금 오후 4시 10분인데요, 마침 관리실 전화가 울리네요.", "refs": ["ex_sig"], "effect": None},
                {"speaker": "탐정", "role": "question", "text": "어, 온실에서 온 전화네. 여보세요, 주인님?", "refs": ["ex_sig"], "effect": None},
                {"speaker": "진행", "role": "fact", "text": "아, 주인님 목소리네요. 아직 차를 내주실 거라고 하시고요.", "refs": ["ex_sig"], "effect": None},
                {"speaker": "탐정", "role": "meaning", "text": "네, 알겠어요. 다들 정리 중이니 조금만 기다려 주세요.", "refs": [], "effect": None},
                {"speaker": "진행", "role": "fact", "text": "전화가 끊기려는데, 수화기 너머로 찻종이 짤랑 한 번 울리네요.", "refs": ["ex_sig"], "effect": None},
                {"speaker": "탐정", "role": "banter", "text": "(종소리 한 번. 주인님도 꽤 기다리시나 봐.)", "refs": [], "effect": None},
                {"speaker": "탐정", "role": "fact", "text": "관리인님, 저도 여기서 같이 기다릴게요.", "refs": ["ex_sig"], "effect": None},
                {"speaker": "탐정", "role": "handoff", "text": "...어느새 4시 15분이네. 슬슬 온실에 가 볼까요?", "refs": [], "effect": None},
            ],
        },
        {
            "kind": "발견과 정적 (본보기)",
            "turns": [
                {"speaker": "탐정", "role": "anchor", "text": "주인님, 아까 부르신 거 때문에 온실에 다시 왔어요.", "refs": [], "effect": None},
                {"speaker": "진행", "role": "anchor", "text": "아무 대답이 없네요. 온실 안에선 물 떨어지는 소리만 들리고요.", "refs": [], "effect": None},
                {"speaker": "탐정", "role": "question", "text": "주인님? 안 계신가... 잠깐 들어가도 돼요?", "refs": [], "effect": None},
                {"speaker": "진행", "role": "fact", "text": "문이 잠기진 않았네요. 잠깐, 화분 선반 너머에 주인님이 쓰러져 계세요.", "refs": ["ex1"], "effect": "discovery"},
                {"speaker": "탐정", "role": "banter", "text": "주인님? 왜 바닥에 계세요... 눈 좀 떠 봐요!", "refs": [], "effect": None},
                {"speaker": "진행", "role": "banter", "text": "곁에 있던 관리인님이 주인님을 살피시네요. 말없이 고개를 저으시고요.", "refs": [], "effect": None},
                {"speaker": "손님1", "role": "question", "text": "선배? 온실에서 무슨 소리 났어? ...얼굴이 왜 그래.", "refs": [], "effect": None},
                {"speaker": "탐정", "role": "meaning", "text": "...주인님이... 돌아가셨어.", "refs": [], "effect": None},
                {"speaker": "손님2", "role": "banter", "text": "뭐? 거짓말이지? 방금까지 멀쩡히 차 따르고 계셨잖아.", "refs": [], "effect": None},
                {"speaker": "손님3", "role": "banter", "text": "탐정, 잠깐 벤치에 앉아. 손님1, 팔 좀 잡아 줘.", "refs": [], "effect": None},
                {"speaker": "진행", "role": "anchor", "text": "많이 놀라셨죠. 우리, 일단 여기 있는 건 그대로 둬요.", "refs": [], "effect": None},
                {"speaker": "손님2", "role": "fact", "text": "잠깐... 화분대 위 봐. 은 주전자가 원래 자리에 없잖아.", "refs": ["ex1"], "effect": None},
                {"speaker": "손님3", "role": "question", "text": "누가 가져간 거야? 온실 문은 여기 하나뿐이잖아.", "refs": ["ex1"], "effect": None},
                {"speaker": "진행", "role": "fact", "text": "유리창도 한번 보세요. 전부 안에서 잠겨 있네요.", "refs": ["ex1"], "effect": None},
                {"speaker": "탐정", "role": "handoff", "text": "문밖에 없다면 출입 기록부터 확인해 봐야겠어.", "refs": [], "effect": None},
            ],
        },
        {
            "kind": "증거 확인 (본보기: 짧은 한 조각씩)",
            "card": {"title": "온실 출입 기록", "ref": "card:ex_record"},
            "turns": [
                {"speaker": "진행", "role": "anchor", "text": "관리실에 남은 온실 출입 기록을 가져왔어요.", "refs": [], "effect": None},
                {"speaker": "손님2", "role": "question", "text": "중간에 끊긴 데 없이 다 남아 있어?", "refs": [], "effect": None},
                {"speaker": "진행", "role": "fact", "text": "네, 4시 10분부터 발견 때까지 끊김 없이 남았어요.", "refs": ["card:ex_record"], "effect": None},
                {"speaker": "손님3", "role": "question", "text": "그럼 그사이에 온실 문이 몇 번이나 열렸대?", "refs": [], "effect": None},
                {"speaker": "진행", "role": "fact", "text": "딱 한 번뿐이에요. 4시 12분에 한 차례 열렸어요.", "refs": ["card:ex_record"], "effect": None},
                {"speaker": "탐정", "role": "meaning", "text": "딱 한 번? 그럼 그 사람 말고는 아무도 안 들어간 거네.", "refs": [], "effect": None},
                {"speaker": "손님1", "role": "question", "text": "기록에 누가 문을 열었는지 이름도 남았어요?", "refs": [], "effect": None},
                {"speaker": "진행", "role": "fact", "text": "아니요. 열리고 닫힌 시각만 찍히고 이름은 안 남아요.", "refs": ["card:ex_record"], "effect": None},
                {"speaker": "손님3", "role": "meaning", "text": "시각만 있으면 우리 중 누구였는지는 이것만으로 못 가리네요.", "refs": [], "effect": None},
                {"speaker": "손님2", "role": "banter", "text": "어이, 난 그때 다과방에 있었거든! 억울하게 몰지 마.", "refs": [], "effect": None},
                {"speaker": "탐정", "role": "meaning", "text": "(문은 단 한 번 열렸는데, 누가 열었는지는 안 나와.)", "refs": [], "effect": None},
                {"speaker": "손님3", "role": "handoff", "text": "우겨 봐야 소용없어. 현관 복도 카메라 화면을 보자.", "refs": [], "effect": None},
            ],
        },
    ],
}


def scene_example(shape):
    if not shape.get("v2"):
        return EXEMPLAR
    signal, discovery, _ = EXEMPLAR["scenes"]
    table = {
        "kind": "도입과 갈등",
        "at_table": True,
        "turns": [
            {"speaker": "진행", "role": "fact", "text": "저택 주인이 정원에 우리를 초대했대요.", "refs": ["ex0"], "effect": None},
            {"speaker": "손님1", "role": "question", "text": "정원이면 다 같이 밖에 모이는 거네요?", "refs": [], "effect": None},
            {"speaker": "진행", "role": "fact", "text": "네. 온실을 언제 열지 의논하는 자리예요.", "refs": ["ex0"], "effect": None},
            {"speaker": "손님2", "role": "banter", "text": "온실에 들어가 보는 건 처음이야.", "refs": [], "effect": None},
            {"speaker": "손님3", "role": "meaning", "text": "아직 정해진 게 없는 모양이네.", "refs": [], "effect": None},
            {"speaker": "진행", "role": "fact", "text": "손님마다 의견을 하나씩 듣고 싶으시대요.", "refs": ["ex0"], "effect": None},
            {"speaker": "탐정", "role": "banter", "text": "다들 다른 얘기를 꺼내겠는데.", "refs": [], "effect": None},
            {"speaker": "진행", "role": "handoff", "text": "시간이 다 됐어요. 자리로 가 볼까요?", "refs": [], "effect": None},
        ],
    }
    evidence = {
        "kind": "증거 확인",
        "card": {"title": "수첩 낱장", "ref": "card:ex_note"},
        "turns": [
            {"speaker": "탐정", "role": "anchor", "text": "서랍 안쪽에 종이가 접혀 있어.", "refs": [], "effect": None},
            {"speaker": "진행", "role": "fact", "text": "종이를 펴니 접힌 자리에만 잉크 자국이 보여요.", "refs": ["card:ex_note"], "effect": None},
            {"speaker": "손님1", "role": "banter", "text": "나였으면 빈 종이인 줄 알았겠다.", "refs": [], "effect": None},
            {"speaker": "탐정", "role": "meaning", "text": "가장자리엔 거의 묻지 않았네.", "refs": [], "effect": None},
            {"speaker": "손님2", "role": "banter", "text": "잠깐 들고 있어 봐. 빛이 이쪽으로 들어와.", "refs": [], "effect": None},
            {"speaker": "탐정", "role": "handoff", "text": "잉크 자국은 적어 둘게. 다른 단서도 살펴보자.", "refs": [], "effect": None},
        ],
    }
    return {**EXEMPLAR, "scenes": [table, signal, discovery, evidence]}


def load_voices(shape):
    pack_dir = HERE / shape["pack"]
    pack = read_json(pack_dir / "pack.json")
    table = read_json(pack_dir / "table_setting.json")
    fields = ("short_name", "speech", "first_person", "tics", "relations", "calls", "debate", "lines")
    people = []
    names = {}
    for person in pack["people"]:
        if person["role"] != "cast":
            continue
        person_id = person["id"]
        character = read_json(pack_dir / "characters" / f"{person_id}.json")
        names[person_id] = character["short_name"]
        people.append({"id": person_id, **{key: character[key] for key in fields if key in character}})
    return {
        "frame": pack["frame"], "host": names[table["host"]], "detective": names[table.get("player") or table["detective"]],
        "people": people, "table_setting": {
            key: [{**line, "speaker": names[line["speaker"]]} for line in table[key]]
            for key in ("welcome", "win", "start")
        },
    }


def load_card_names(shape, pack_dir, pack, voices):
    people = {person["id"]: person["short_name"] for person in voices if person.get("id")}
    people.update(pack_person_names(pack_dir, pack.get("people", [])))
    rooms = shape.get("board_rooms") or {
        room["id"]: room["name"] for room in (pack.get("board") or {}).get("rooms", [])
    }
    return people, rooms


def prompt_card(key, card, people, rooms):
    if all(card.get(field) is None for field in ("title", "kind", "speaker", "subject")):
        return card["text"]
    entry = {"text": card["text"]}
    if title := card.get("title"):
        entry.update(title=title, ref=card_ref(key))
    kind = card.get("kind")
    if "kind" in card:
        entry["kind"] = kind
    if speaker := card.get("speaker"):
        entry["speaker"] = people.get(speaker, speaker)
    if subject := card.get("subject"):
        names = {"person": people, "place": rooms}.get(kind, {})
        entry["subject"] = names.get(subject, subject)
    return entry


def table_sequence(voices):
    table = voices["table_setting"]
    return {
        "welcome": table["welcome"],
        "board": "말판이 펼쳐졌다.",
        "scenario": "여기에 시나리오 카드 장면을 쓴다.",
        "roles": "시나리오를 들은 뒤 각 참가자가 자기 역할 카드를 확인한다.",
        "win": table["win"],
        "start": table["start"],
    }


def after_debate_context(case, slots):
    if not slots:
        return None
    debate_index = slots[0]["before_debate"]
    if debate_index <= 0:
        return None
    previous = case["debates"][debate_index - 1]
    settled = previous.get("agenda", "")
    opened = previous.get("opens", "")
    if not (settled or opened):
        return None
    return {
        "note": "앞선 장면과 이번 구간 사이에서 직전 토론이 끝났다. 아래 의제가 정리된 뒤 새로운 의문으로 이어 간다.",
        "settled_agenda": settled,
        "next_question": opened,
    }


def scene_instructions(shape, *, premise_reveals=False):
    instructions = (
        INSTRUCTIONS + "\n" + BOARD_CONNECTIONS_RULE + "\n"
        'kind가 "record"이고 speaker가 지정된 카드는 문서가 아니라 그 인물 본인의 진술이다. '
        "speaker가 present에 있으면 본인이 자기 진술의 사실을 1인칭으로 직접 말하고 해당 카드 ID를 refs에 넣는다. "
        '다른 인물이 그 앞에서 "~했다고 해요", "~했대요"처럼 대신 읽거나, 본인이 자기 진술을 제3자 얘기처럼 되묻지 않는다. '
        'kind가 "person"이나 "place"이고 subject가 있으면 누구 또는 어느 장소에 관한 단서인지 분명히 밝혀 말한다.'
    )
    if premise_reveals:
        instructions += "\n" + PREMISE_REVEALS
    if shape.get("v2"):
        start = instructions.index("2. 질문")
        end = instructions.index("3. 공간", start)
        instructions = instructions[:start] + (
            "2. 증거 확인은 카드 한 장의 관찰, 자연스러운 반응 1–2개, 다음 확인으로 짧게 이어 간다. "
            "모든 발견을 정형화된 문답으로 반복하지 않는다. 앞 장면에서 겪은 사건을 새 발견처럼 말하지 않는다.\n\n"
        ) + instructions[end:]
        return (
            instructions + "\n테이블은 8–12줄, 증거는 카드마다 6–10줄이다. "
            "슬롯의 참석자, 말풍선 길이, 연속 발언 상한, 발견 구획을 지킨다. "
            "모든 장면은 첫 수사와 첫 토론 앞에 있다. 방과 인터타이틀은 슬롯에서 그대로 배정된다.\n"
            f"{EVIDENCE_HANDOFF}\n"
            f"{HOST_PARTICIPATION}\n{TABLE_SCENARIO}\n{TABLE_RULES}"
        )
    return (
        instructions + "\n장면별 min_lines, present(참석자), checks의 한 줄 글자 수 상한(max_line_chars), "
        "연속 fact 상한(max_consecutive_facts), 연속 발언 상한, 구간별 화자 비중 하한, "
        "발견 장면 앞줄 죽음 금지와 그 뒤 사망 확인, 증거 장면의 이해 기능 균형"
        "(evidence_min_comprehension_roles, evidence_max_banter_lines, 끝줄 handoff)을 지킨다."
        f"\n{HOST_PARTICIPATION}\n{TABLE_SCENARIO}"
    )


def summarize_earlier(earlier, titles, carryover=None):
    return {
        "stated": list(dict.fromkeys(
            normalize_card_ref(ref, titles) for scene in earlier for refs in scene["line_refs"] for ref in refs
        )),
        "recent_titles": [scene["title"] for scene in earlier],
        **({"carryover": list(carryover)} if carryover is not None else {}),
        "last_lines": [line for scene in earlier for line in scene["lines"]][-6:],
    }


def section_prompt(case, name, slots, shape, voices, earlier, pending=(), repair=None, carryover=(), *,
                   editorial_note=None, include_transition=True, preserved_before=None):
    titles = card_titles(case["cards"])
    introduced = {normalize_card_ref(ref, titles) for slot in slots for ref in slot["introduce"]}
    pack_dir, pack = load_pack_metadata(shape)
    people, rooms = load_card_names(shape, pack_dir, pack, voices.get("people", ()))
    board = pack.get("board") or {}
    connections = board_connections(pack_dir) if "openings" in board and "items" in pack else {}
    summary = summarize_earlier(earlier, titles, carryover)
    if pending:
        summary["expected_ids_in_dry_run"] = pending
    payload = {
        "section": name,
        "title": case["title"],
        "participant_count": len(case["table"]["participants"]) if "table" in case else None,
        "voices": {key: value for key, value in voices.items() if key != "table_setting"},
        "board_connections": connections,
        "checks": {
            key: shape[key]
            for key in (
                "max_consecutive_lines",
                "meta_words",
                "min_speaker_share",
                "max_line_chars",
                "max_consecutive_facts",
                "discovery_no_death_lines",
                "evidence_min_comprehension_roles",
                "evidence_max_banter_lines",
            )
            if key in shape
        },
        "example": scene_example(shape),
        "briefing": {f"b{i}": text for i, text in enumerate(case["briefing"]) if f"b{i}" in introduced},
        "cards": {
            key: prompt_card(key, card, people, rooms)
            for key, card in case["cards"].items() if card_ref(key) in introduced
        },
        "slots": [
            {**{key: value for key, value in slot.items() if key not in {"forbidden", "time_label", "continues_place"}},
             "이 장면에서 말하면 안 되는 것": slot["forbidden"]}
            for slot in slots
        ],
        "earlier": summary,
    }
    contextual_refs = {
        normalize_card_ref(ref, titles)
        for slot in slots for field in ("known", "forbidden") for ref in slot.get(field, ())
    }
    if contextual_titles := {
        card_ref(key): title for key, title in titles.items()
        if key != title and card_ref(key) in contextual_refs
    }:
        payload["card_titles"] = contextual_titles
    if any(slot["at_table"] for slot in slots):
        payload["table_sequence"] = table_sequence(voices)
        if shape.get("v2"):
            payload["scenario_terms"] = scenario_terms(case, shape)
    transition = after_debate_context(case, slots) if include_transition else None
    if transition is not None:
        payload["after_debate"] = transition
    instructions = scene_instructions(shape, premise_reveals=any(slot.get("exposes") for slot in slots))
    if preserved_before:
        instructions += (
            "\npreserved_before는 표시된 슬롯 직전에 이미 일어난 장면이다. "
            "그 슬롯의 흐름을 이을 때만 참고하고 앞선 슬롯에서 미리 언급하지 않는다."
        )
        payload["preserved_before"] = {
            slot_id: summarize_earlier(scenes, titles) for slot_id, scenes in preserved_before.items()
        }
    if editorial_note is not None:
        instructions += "\neditorial_note는 슬롯·사실·형식 제약 안에서 반영한다."
        payload["editorial_note"] = editorial_note
    if repair is not None:
        instructions += "\n검사 결과에 따라 slots에 남긴 장면만 고쳐서 반환한다. 다른 장면은 다시 쓰지 않는다."
        payload["repair"] = repair
    return instructions + "\n\n" + json.dumps(payload, ensure_ascii=False, indent=2)
