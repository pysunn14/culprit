import copy
import json
from pathlib import Path

import pytest

from culprit.llm import ModelError, ModelResult
from culprit.compiler.skeleton import build_skeleton, load_shape


@pytest.fixture
def writer(case, cast, tmp_path, monkeypatch):
    from culprit.compiler import write_scenes

    shape = load_shape()
    case["briefing"] += ["발견 경위", "확인 경위"]
    case["cards"] = {
        "단서 가": {"from_debate": 0, "text": "첫 증거", "asp": "CHECK_ONLY"},
        "단서 나": {"from_debate": 0, "text": "둘째 증거"},
        "뒤 단서": {"from_debate": 1, "text": "나중 증거"},
    }
    case["debates"][0]["agenda"] = "첫 토론 의제?"
    case["debates"][0]["opens"] = "다음 확인 질문?"
    case["scenes"] = [{"title": "OLD_SCENE_ONLY"}]
    case["unrelated"] = {"flag": True}
    roles = {"b0": "도입과 갈등", "b1": "발견과 정적", "b2": "card:단서 나"}
    voices = {"frame": "판의 틀", "host": "진행", "detective": "탐정", "table_setting": {
        "welcome": [{"speaker": "진행", "text": "인사 대사"}],
        "win": [{"speaker": "진행", "text": "규칙 대사"}],
        "start": [{"speaker": "진행", "text": "시작 대사"}],
    }, "people": [
        {"short_name": name, "speech": "말투", "first_person": "나", "tics": [], "relations": {}, "lines": ["예시"]}
        for name in cast
    ]}
    monkeypatch.setattr(write_scenes, "load_voices", lambda _: voices)
    monkeypatch.setenv("CULPRIT_HOME", str(tmp_path / "state"))
    source = tmp_path / "case.json"
    out = tmp_path / "out.json"
    roles_path = tmp_path / "roles.json"
    source.write_text(json.dumps(case), encoding="utf-8")
    roles_path.write_text(json.dumps(roles), encoding="utf-8")
    args = [str(source), "--roles", str(roles_path), "--out", str(out), "--model", "test-model"]
    slots = build_skeleton(case, roles, shape, cast, "진행")
    return write_scenes, case, cast, slots, args, out


def payload(prompt):
    return json.loads(prompt[prompt.index("\n\n{") + 2:])


def fake_generation(writer, monkeypatch, change=lambda scenes, section, n: None, *, effort="medium"):
    module, _, cast, _, _, _ = writer
    calls = []

    def fake(prompt, schema, call_dir, settings, heartbeat):
        data = payload(prompt)
        n = int(call_dir.name)
        section = call_dir.parent.name
        assert call_dir == settings.home / "compiler" / "case" / section / str(n)
        assert settings.provider == "openai-compat" and settings.effort == effort and settings.model == "test-model"
        assert set(schema["properties"]["scenes"]["items"]["required"]) == {
            "slot", "title", "turns", "reveals",
        }
        turns_schema = schema["properties"]["scenes"]["items"]["properties"]["turns"]["items"]
        assert not turns_schema["additionalProperties"]
        assert set(turns_schema["required"]) == {"speaker", "role", "text", "refs", "effect"}
        assert set(turns_schema["required"]) == turns_schema["properties"].keys()
        assert turns_schema["properties"]["effect"] == {
            "anyOf": [{"type": "string", "enum": ["discovery"]}, {"type": "null"}],
        }
        assert "carryover" in schema["required"]
        heartbeat(15.0)
        calls.append((section, n, prompt))
        slots = data["slots"]
        scenes = []
        for slot in slots:
            pool = slot.get("present") or cast
            count = max(slot.get("min_lines", 0), 15 if slot["parts"] else 14)
            speakers = [pool[i % len(pool)] for i in range(count)]
            if slot["last_speaker"] and speakers[-1] != slot["last_speaker"]:
                speakers[-1] = slot["last_speaker"]
            turns = []
            for i, speaker in enumerate(speakers):
                if i == 0 and slot["introduce"]:
                    role, refs = "fact", list(slot["introduce"])
                elif i == count - 1:
                    role, refs = "handoff", []
                elif i in (1, 2):
                    role, refs = "question", []
                else:
                    role, refs = "meaning", []
                text = f"{slot['id']} 줄 {i}"
                effect = None
                if slot["parts"] and i == 5:
                    text = "돌아가셨어"
                if slot["kind"] == "발견과 정적" and i == 5:
                    effect = "discovery"
                turns.append({"speaker": speaker, "role": role, "text": text, "refs": refs, "effect": effect})
            scenes.append({
                "slot": slot["id"],
                "title": f"{slot['id']}/{n}",
                "turns": turns,
                "reveals": slot["reveals"],
            })
        change(scenes, section, n)
        return ModelResult({"scenes": list(reversed(scenes)), "carryover": [f"{section} 메모"]}, {}, 15.3)

    monkeypatch.setattr(module, "run_model", fake)
    return calls


def test_sections_prompts_and_assembled_case(writer, monkeypatch, capsys):
    module, case, _, slots, args, out = writer
    calls = fake_generation(writer, monkeypatch)
    assert module.main(args) == 0
    assert [(section, n) for section, n, _ in calls] == [
        ("before-debate0", 1), ("before-debate1", 1),
    ]
    final = json.loads(out.read_text())
    assert {key: value for key, value in final.items() if key != "scenes"} == {
        key: value for key, value in case.items() if key != "scenes"
    }
    assert [scene["slot"] for scene in final["scenes"]] == [slot["id"] for slot in slots]
    assert [i for i, scene in enumerate(final["scenes"]) if scene.get("at_table")] == [0]
    assert {scene["slot"]: scene["beats"] for scene in final["scenes"] if "beats" in scene} == {
        "d0-3": [{"line": 5, "effect": "discovery", "label": "사건 발생"}],
    }
    for scene, slot in zip(final["scenes"], slots):
        if slot["introduce"]:
            assert scene["line_refs"][0] == slot["introduce"]
        assert scene["before_debate"] == slot["before_debate"]
    first, later = [payload(prompt) for _, _, prompt in calls]
    assert [slot["id"] for slot in first["slots"]] == ["d0-0", "d0-1", "d0-2", "d0-3", "d0-4", "d0-5"]
    assert [slot["id"] for slot in later["slots"]] == ["d1-0"]
    assert first["briefing"] == {"b0": "경위", "b1": "발견 경위", "b2": "확인 경위"}
    assert first["cards"] == {"단서 가": "첫 증거", "단서 나": "둘째 증거"}
    assert later["cards"] == {"뒤 단서": "나중 증거"}
    assert "after_debate" not in first
    assert later["after_debate"]["settled_agenda"] == "첫 토론 의제?"
    assert later["after_debate"]["next_question"] == "다음 확인 질문?"
    assert later["earlier"]["carryover"] == ["before-debate0 메모"]
    assert later["earlier"]["last_lines"] == final["scenes"][5]["lines"][-6:]
    assert len(first["example"]["scenes"]) == 3
    assert first["voices"]["host"] == "진행"
    assert list(first["table_sequence"]) == ["welcome", "board", "scenario", "roles", "win", "start"]
    assert first["table_sequence"]["welcome"][0]["text"] == "인사 대사"
    assert first["table_sequence"]["win"][0]["text"] == "규칙 대사"
    assert first["table_sequence"]["start"][0]["text"] == "시작 대사"
    assert "table_sequence" not in later
    assert all("진행자 자신도" in prompt for _, _, prompt in calls)
    assert "card:뒤 단서" in first["slots"][0]["이 장면에서 말하면 안 되는 것"]
    assert later["slots"][0]["이 장면에서 말하면 안 되는 것"] == []
    for _, _, prompt in calls:
        data = payload(prompt)
        assert all(term not in json.dumps(data, ensure_ascii=False) for term in (
            "첫 고리", "뒤 고리", "answer", "CHECK_ONLY", "OLD_SCENE_ONLY",
        ))
    log = capsys.readouterr().out
    assert log.count("실패 0 / 확인 안 함 0") == 2
    assert log.count("15.0") >= 2


def test_debates_in_the_scene_output_preserve_authoring_data(writer, monkeypatch):
    module, case, _, _, args, out = writer
    source = Path(args[0])
    case["debates"][0]["hint"] = "프롬프트에 넣지 않을 문구"
    source.write_text(json.dumps(case), encoding="utf-8")
    original = source.read_bytes()
    calls = fake_generation(writer, monkeypatch)
    assert module.main(args) == 0
    assert all(case["debates"][0]["hint"] not in prompt for _, _, prompt in calls)
    assert source.read_bytes() == original
    checkpoint = source.parent / "state/compiler/case/before-debate0/section.json"
    assert json.loads(checkpoint.read_text())["case_key"] == module.case_key(case)
    expected = copy.deepcopy(case["debates"])
    del expected[0]["hint"]
    assert json.loads(out.read_text())["debates"] == expected


def test_standalone_scene_effort_can_be_overridden(writer, monkeypatch):
    module, _, _, _, args, _ = writer
    calls = fake_generation(writer, monkeypatch, effort="high")
    assert module.main([*args, "--effort", "high"]) == 0
    assert len(calls) == 2


@pytest.mark.parametrize("repair_works", [True, False])
def test_repair_only_failing_scene(writer, monkeypatch, capsys, repair_works):
    module, _, _, _, args, out = writer

    def break_scene(scenes, section, n):
        if section == "before-debate0" and (n == 1 or not repair_works):
            target = next(s for s in scenes if s["slot"] == "d0-4")
            target["turns"][0]["speaker"] = ""
            target["turns"][0]["refs"].append("card:뒤 단서")

    calls = fake_generation(writer, monkeypatch, break_scene)
    assert module.main(args) == int(not repair_works)
    assert [section for section, _, _ in calls].count("before-debate0") == (2 if repair_works else 3)
    repair = payload(calls[1][2])
    assert [slot["id"] for slot in repair["slots"]] == ["d0-4"]
    assert "서술자" in str(repair["repair"])
    assert "참조 누설" in str(repair["repair"])
    scenes = json.loads(out.read_text())["scenes"]
    assert scenes[4]["title"] == ("d0-4/2" if repair_works else "d0-4/3")
    assert scenes[5]["title"] == "d0-5/1"
    assert bool([s for s in scenes if s["before_debate"] == 1]) is repair_works
    assert "서술자" in capsys.readouterr().out


@pytest.mark.parametrize("legacy_without_beats", [False, True])
def test_only_reuses_saved_sections(writer, monkeypatch, legacy_without_beats):
    module, _, _, _, args, out = writer
    calls = fake_generation(writer, monkeypatch)
    assert module.main(args) == 0
    original = json.loads(out.read_text())
    if legacy_without_beats:
        saved = out.parent / "state/compiler/case/before-debate0/section.json"
        checkpoint = json.loads(saved.read_text())
        del checkpoint["scenes"][3]["beats"]
        saved.write_text(json.dumps(checkpoint, ensure_ascii=False), encoding="utf-8")
        del original["scenes"][3]["beats"]
    assert module.main([*args, "--only", "before-debate1"]) == 0
    assert [(name, n) for name, n, _ in calls[2:]] == [("before-debate1", 2)]
    assert payload(calls[-1][2])["earlier"]["last_lines"] == original["scenes"][5]["lines"][-6:]
    assert payload(calls[-1][2])["earlier"]["carryover"] == ["before-debate0 메모"]
    revised = json.loads(out.read_text())
    expected = copy.deepcopy(original)
    expected["scenes"][6]["title"] = "d1-0/2"
    assert revised == expected


def test_only_revalidates_saved_table_scene_before_reusing_it(writer, monkeypatch, capsys):
    module, _, _, _, args, out = writer
    calls = fake_generation(writer, monkeypatch)
    assert module.main(args) == 0
    prior_output = out.read_bytes()
    saved = out.parent / "state" / "compiler" / "case" / "before-debate0" / "section.json"
    checkpoint = json.loads(saved.read_bytes())
    checkpoint["scenes"][0]["lines"][0][1] = "어서 와요."
    saved.write_text(json.dumps(checkpoint, ensure_ascii=False), encoding="utf-8")

    assert module.main([*args, "--only", "before-debate1"]) == 1
    assert len(calls) == 2
    assert out.read_bytes() == prior_output
    assert "테이블 인사" in capsys.readouterr().err


def test_keep_finished_sections_after_provider_error(writer, monkeypatch):
    module, _, _, _, args, out = writer

    def interrupt(scenes, section, n):
        if section == "before-debate1" and n == 1:
            raise ModelError("provider unavailable")

    calls = fake_generation(writer, monkeypatch, interrupt)
    assert module.main(args) == 1
    assert [name for name, _, _ in calls] == ["before-debate0", "before-debate1"]
    assert len(json.loads(out.read_text())["scenes"]) == 6
    assert module.main([*args, "--only", "before-debate1"]) == 0
    assert [(name, n) for name, n, _ in calls[2:]] == [("before-debate1", 2)]


def test_dry_run_uses_no_model_or_checkpoint(writer, monkeypatch, capsys):
    module, _, _, _, args, out = writer
    calls = fake_generation(writer, monkeypatch)
    assert module.main([*args, "--dry-run"]) == 0
    log = capsys.readouterr().out
    assert all(f"=== {section} (" in log for section in ("before-debate0", "before-debate1"))
    assert not calls and not out.exists() and not (out.parent / "state").exists()


def test_load_voices_reads_pack_voice_fields_and_table_script(tmp_path):
    from culprit.compiler.scene_prompt import load_voices

    table = {"host": "host", "detective": "player", "welcome": [{"speaker": "host", "text": "맞이"}],
             "win": [{"speaker": "host", "text": "규칙"}], "start": [{"speaker": "host", "text": "시작"}]}
    (tmp_path / "characters").mkdir()
    (tmp_path / "pack.json").write_text(json.dumps({
        "frame": "틀", "people": [{"role": "cast", "id": person} for person in ("host", "player")],
    }))
    (tmp_path / "table_setting.json").write_text(json.dumps(table))
    debate = "상대의 말을 짧게 되짚고 근거를 묻는다."
    (tmp_path / "characters" / "host.json").write_text(json.dumps({
        "short_name": "진행", "debate": debate, "profile": "진행을 맡은 손님",
    }))
    (tmp_path / "characters" / "player.json").write_text(json.dumps({"short_name": "탐정"}))
    voices = load_voices({"pack": tmp_path})
    assert voices["people"] == [
        {"id": "host", "short_name": "진행", "debate": debate},
        {"id": "player", "short_name": "탐정"},
    ]
    assert voices["table_setting"] == {
        key: [{"speaker": "진행", "text": table[key][0]["text"]}] for key in ("welcome", "win", "start")
    }


@pytest.mark.parametrize("v2", [False, True])
def test_section_prompt_resolves_card_metadata(case, tmp_path, v2):
    from culprit.compiler.scene_prompt import section_prompt

    (tmp_path / "pack.json").write_text(json.dumps({
        "people": [
            {"id": "guest", "role": "cast", "name": "손님 본명"},
            {"id": "owner", "role": "background", "name": "저택 주인 본명"},
            {"id": "caretaker", "role": "background", "name": "관리인"},
        ],
        "board": {"rooms": [{"id": "hall", "name": "연회장"}], "openings": []},
        "items": [],
    }), encoding="utf-8")
    (tmp_path / "characters").mkdir()
    for person, name in [("guest", "손님"), ("owner", "저택 주인")]:
        (tmp_path / "characters" / f"{person}.json").write_text(
            json.dumps({"short_name": name}), encoding="utf-8",
        )
    case["cards"] = {
        "목격담": {"text": "복도를 지나갔다.", "kind": "record", "speaker": "guest"},
        "손님 소개": {"text": "초대 손님이다.", "kind": "person", "subject": "guest"},
        "주인 소개": {"text": "저택을 소유한다.", "kind": "person", "subject": "owner"},
        "관리인 소개": {"text": "저택을 관리한다.", "kind": "person", "subject": "caretaker"},
        "장소": {"text": "손님들이 모였다.", "kind": "place", "subject": "hall"},
        "옛 카드": {"text": "기존 형식이다.", "kind": None, "speaker": None, "subject": None},
        "뒤 카드": {"text": "아직 공개하지 않는다.", "kind": "person", "subject": "owner"},
    }
    slots = [{"introduce": [f"card:{name}" for name in case["cards"] if name != "뒤 카드"],
              "forbidden": ["card:뒤 카드"], "at_table": False, "before_debate": 0}]
    shape = {"pack": tmp_path, "v2": v2}
    if v2:
        shape["board_rooms"] = {"hall": "대연회장"}
    prompt = section_prompt(case, "증거 확인", slots, shape, {"people": [{"short_name": "손님"}]}, [])

    assert payload(prompt)["cards"] == {
        "목격담": {"text": "복도를 지나갔다.", "kind": "record", "speaker": "손님"},
        "손님 소개": {"text": "초대 손님이다.", "kind": "person", "subject": "손님"},
        "주인 소개": {"text": "저택을 소유한다.", "kind": "person", "subject": "저택 주인"},
        "관리인 소개": {"text": "저택을 관리한다.", "kind": "person", "subject": "관리인"},
        "장소": {"text": "손님들이 모였다.", "kind": "place", "subject": "대연회장" if v2 else "연회장"},
        "옛 카드": "기존 형식이다.",
    }
    instructions = prompt.split("\n\n{", 1)[0]
    assert 'kind가 "record"이고 speaker가 지정된 카드' in instructions
    assert "speaker가 present에 있으면 본인이 자기 진술의 사실을 1인칭으로 직접 말" in instructions
    assert 'kind가 "person"이나 "place"이고 subject가 있으면' in instructions


def test_section_prompt_preserves_unresolved_card_names_without_pack(case):
    from culprit.compiler.scene_prompt import section_prompt

    cards = {"목격담": {"text": "진술", "speaker": "guest"},
             "장소": {"text": "장소 단서", "kind": "place", "subject": "hall"}}
    case["cards"] = cards
    slots = [{"introduce": [f"card:{name}" for name in cards], "forbidden": [],
              "at_table": False, "before_debate": 0}]
    prompt = section_prompt(case, "증거 확인", slots, {}, {"people": [{"short_name": "손님"}]}, [])
    assert payload(prompt)["cards"] == cards


def test_later_scene_has_no_second_table_opening(writer, monkeypatch, capsys):
    module, _, _, _, args, _ = writer

    def introduce_meta(scenes, section, n):
        if section == "before-debate0" and n == 1:
            scenes[4]["turns"][0]["text"] = "말판"

    calls = fake_generation(writer, monkeypatch, introduce_meta)
    assert module.main(args) == 0
    assert [slot["id"] for slot in payload(calls[1][2])["slots"]] == ["d0-4"]
    assert "극중 메타" in capsys.readouterr().out


def test_draft_uses_slot_intertitle_metadata(writer):
    module, _, _, slots, _, _ = writer
    slot = {**slots[0], "time_label": "저녁 8시", "place": "서고"}
    scene = {
        "slot": slot["id"], "title": "표본", "lines": [["탐정", "대사"]],
        "line_refs": [[]], "reveals": [], "time_label": "자정", "place": "창가",
    }
    drafts, problems = module.draft_scenes({"scenes": [scene]}, [slot])
    assert not problems
    assert drafts[slot["id"]]["time_label"] == "저녁 8시"
    assert drafts[slot["id"]]["place"] == "서고"


@pytest.mark.parametrize("slot_field", ["kind", "role"])
def test_draft_uses_explicit_discovery_effect(writer, slot_field):
    module, _, _, slots, _, _ = writer
    discovery_slot = {**slots[3], "kind": "", slot_field: "발견과 정적"}
    signal_slot = slots[2]
    turns = [
        {"speaker": "진행", "role": "banter", "text": text, "refs": [], "effect": None}
        for text in ["누가 쓰러져 있나요?", "대답이 없네요.", "문을 열어 봐요.",
                     "바닥에 엎드린 채 미동도 없으시네요", "이미 숨졌어요."]
    ]
    selected = [signal_slot, discovery_slot]
    scenes = [{"slot": slot["id"], "title": "표본", "turns": copy.deepcopy(turns), "reveals": []} for slot in selected]
    scenes[1]["turns"][3]["effect"] = "discovery"
    drafts, problems = module.draft_scenes({"scenes": scenes}, selected)

    assert not problems
    assert "beats" not in drafts[signal_slot["id"]]
    assert drafts[discovery_slot["id"]]["beats"] == [{"line": 3, "effect": "discovery", "label": "사건 발생"}]
    assert module.pack_repair_draft(drafts[discovery_slot["id"]])["turns"] == scenes[1]["turns"]


@pytest.mark.parametrize("slot_index, tags, finding_line", [
    (3, (), None),
    (3, (3, 4), None),
    (3, (2,), 2),
    (2, (3,), 3),
])
def test_discovery_tag_validation(writer, slot_index, tags, finding_line):
    module, _, _, slots, _, _ = writer
    slot = slots[slot_index]
    scene = {"slot": slot["id"], "title": "표본", "reveals": [], "turns": [
        {"speaker": "진행", "role": "banter", "text": "숨을 거두셨어요.", "refs": [],
         "effect": "discovery" if index in tags else None}
        for index in range(5)
    ]}
    drafts, [(slot_id, finding)] = module.draft_scenes({"scenes": [scene]}, [slot])

    assert (slot_id, finding.rule, finding.line) == (slot["id"], "발견 효과", finding_line)
    assert module.pack_repair_draft(drafts[slot_id])["turns"] == scene["turns"]


@pytest.mark.parametrize("invalid_effect", ["flash", [], {}, 1, True])
def test_invalid_turn_effect_is_a_format_finding(writer, invalid_effect):
    module, _, _, slots, _, _ = writer
    slot = slots[2]
    scene = {"slot": slot["id"], "title": "표본", "reveals": [], "turns": [
        {"speaker": "진행", "role": "banter", "text": "대사", "refs": [], "effect": invalid_effect},
    ]}
    drafts, [(slot_id, finding)] = module.draft_scenes({"scenes": [scene]}, [slot])

    assert (slot_id, finding.rule, finding.line) == (slot["id"], "응답 형식", 0)
    assert "effect" in finding.message
    assert module.pack_repair_draft(drafts[slot_id])["turns"][0]["effect"] is None


def test_short_discovery_requires_a_tag_and_accepts_its_early_position(writer):
    module, _, _, slots, _, _ = writer
    slot = slots[3]
    scene = {"slot": slot["id"], "title": "표본", "reveals": [], "turns": [
        {"speaker": "진행", "role": "banter", "text": "숨을 거두셨어요.", "refs": []},
    ]}
    drafts, [(slot_id, finding)] = module.draft_scenes({"scenes": [scene]}, [slot])
    assert finding.rule == "발견 효과"
    assert module.pack_repair_draft(drafts[slot_id])["turns"][0]["effect"] is None

    scene["turns"][0]["effect"] = "discovery"
    drafts, problems = module.draft_scenes({"scenes": [scene]}, [slot])
    assert not problems
    assert drafts[slot_id]["beats"] == [{"line": 0, "effect": "discovery", "label": "사건 발생"}]


def test_discovery_tag_findings_trigger_model_repair(writer, monkeypatch):
    module, _, _, _, args, out = writer

    def misplace_tag(scenes, section, attempt):
        if section == "before-debate0" and attempt == 1:
            scene = next(s for s in scenes if s["slot"] == "d0-3")
            del scene["turns"][5]["effect"]
            scene["turns"][2]["effect"] = "discovery"

    calls = fake_generation(writer, monkeypatch, misplace_tag)
    assert module.main(args) == 0
    repair = payload(calls[1][2])["repair"]
    draft, = repair["drafts"]
    assert draft["slot"] == "d0-3"
    assert draft["turns"][2]["effect"] == "discovery"
    assert draft["turns"][5]["effect"] is None
    assert any("발견 효과" in finding for finding in repair["findings"])
    assert any("effect 필드가 없음" in finding for finding in repair["findings"])
    assert json.loads(out.read_text())["scenes"][3]["beats"] == [
        {"line": 5, "effect": "discovery", "label": "사건 발생"},
    ]


@pytest.mark.parametrize("v2", [False, True])
def test_scene_prompt_models_spoken_host_narration(v2):
    from culprit.compiler.scene_prompt import scene_example, scene_instructions

    shape = {"v2": v2}
    rules = scene_instructions(shape).split("4. 진행자 말투와 입말 시각:")[1].split("5. 현재 진행형")[0]
    assert "주인이 탁자 위에 영수증을 펼쳐요. 종이 끝이 손등에 살짝 걸려요." in rules
    assert "'-요'만 붙여 동작을 기계적으로 나열하지 않는다" in rules
    assert "NPC의 행동과 장면 전환" in rules
    assert all(ending in rules for ending in ("~시네요", "~시고요", "~거든요", "~인가 봐요"))
    assert "주인님이 손바닥으로 종이를 가만히 누르시네요. 이제 장부를 펴시고요." in rules

    example = scene_example(shape)
    host_lines = {
        scene["kind"].split()[0]: [turn["text"] for turn in scene["turns"] if turn["speaker"] == "진행"]
        for scene in example["scenes"] if scene["kind"].startswith(("직전 신호", "발견과 정적"))
    }
    assert any("주인님" in line and "하시고요" in line for line in host_lines["직전"])
    assert any("주인님이 쓰러져 계세요" in line for line in host_lines["발견과"])
    assert all("주인이" not in line for lines in host_lines.values() for line in lines)


@pytest.mark.parametrize("v2", [False, True])
def test_scene_prompt_models_discovery_effect(v2):
    from culprit.compiler.scene_prompt import scene_example, scene_instructions

    shape = {"v2": v2}
    instructions = scene_instructions(shape)
    assert "{speaker, role, text, refs, effect}" in instructions
    assert '접근 3줄 뒤 피해자의 모습이 처음 드러나는 한 줄에만 effect를 "discovery"' in instructions
    assert "effect를 null" in instructions
    for scene in scene_example(shape)["scenes"]:
        effects = [turn["effect"] for turn in scene["turns"]]
        if scene["kind"].startswith("발견과 정적"):
            assert effects == [None] * 3 + ["discovery"] + [None] * (len(effects) - 4)
            assert "쓰러져 계세요" in scene["turns"][3]["text"]
        else:
            assert effects == [None] * len(effects)


def test_attach_intertitles_keeps_dialogue_and_matches_by_slot():
    from culprit.compiler.skeleton import attach_intertitles

    case = {"scenes": [
        {"slot": "b", "title": "둘", "lines": [["탐정", "둘째 줄"]]},
        {"slot": "a", "title": "하나", "lines": [["탐정", "첫째 줄"]]},
    ]}
    slots = [{"id": "a", "time_label": "저녁 8시", "place": "서고"}, {"id": "b"}]
    patched = attach_intertitles(case, slots)
    assert patched["scenes"] == [
        case["scenes"][0], {**case["scenes"][1], "time_label": "저녁 8시", "place": "서고"},
    ]
    assert "place" not in case["scenes"][1]
    with pytest.raises(ValueError, match="b"):
        attach_intertitles(case, slots[:1])
