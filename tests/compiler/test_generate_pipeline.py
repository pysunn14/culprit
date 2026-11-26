from base64 import b64decode
import copy
import json
from pathlib import Path
import shutil

import pytest

from culprit import llm, pack as pack_module
from culprit.story.case import ChronicleEntry, StoryCase, load_story
from culprit.story.game import Game
from culprit.types import Status

from culprit.compiler import generate_case
from culprit.compiler import generate_logic
from culprit.compiler import write_scenes
from culprit.compiler import write_trial
from culprit.compiler.case_v2_checks import dialogue_fields
from culprit.compiler.phase4_contracts import mark_debate_lines
from culprit.compiler.phase4_logic import normalize_to_card_ids
from culprit.compiler.pipeline_support import check_case
from culprit.compiler.scene_check import check_scenes
from .test_check_c2_v2 import PACK, logic as base_logic, pack, trial


@pytest.fixture
def logic(base_logic):
    _, _, context = generate_logic.logic_contract(PACK)
    return {**base_logic, "scenario_art": next(iter(context.get("scenario_emblems", ())), None)}


@pytest.fixture
def sample_pack(tmp_path):
    sample = Path(pack_module.__file__).resolve().parents[2] / "content" / "sample"
    pack_dir = shutil.copytree(sample, tmp_path / "pack")
    items = pack_dir / "items"
    items.mkdir(exist_ok=True)
    (items / "index.json").write_text(json.dumps({"pictures": [{"file": "study_key", "tags": ["열쇠"]}]}))
    png = items / "study_key.png"
    png.write_bytes(b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGO4MCfoPwAGvAK+cONHTgAAAABJRU5ErkJggg=="
    ))
    return pack_dir, png


def encode_logic(case):
    return {**case, **{
        key: [{("title" if key == "cards" and "title" not in value else "id"): name, **value}
              for name, value in case[key].items()]
        for key in ("roles", "rules", "readings", "cards")
    }}


def trial_rows(case, targets=None):
    return [
        {"path": path, "lines": [{"speaker": speaker, "text": text} for speaker, text in owner[key]]}
        for path, owner, key, _ in dialogue_fields(case) if targets is None or path in targets
    ]


def section_rows(data):
    scenes = []
    host = data["voices"]["host"]
    for slot in data["slots"]:
        count = slot["min_lines"]
        cast = slot["present"]
        speakers = [cast[i % len(cast)] for i in range(count)]
        if slot["at_table"]:
            speakers = [host] + [person for person in cast if person != host]
            speakers = [speakers[i % len(speakers)] for i in range(count)]
        witness = None
        if slot.get("pile"):
            card = data["cards"][slot["reveals"][0]]
            if isinstance(card, dict) and card.get("kind") == "record" and card.get("speaker") in cast:
                witness = card["speaker"]
                speakers[0] = witness
        if slot["last_speaker"]:
            speakers[-1] = slot["last_speaker"]
        turns = []
        for i, speaker in enumerate(speakers):
            text = "그건 더 살펴봐야겠어."
            if i == 0 and slot["at_table"]:
                text = "저택 주인이 정원에서 낭독회를 연대요."
            elif i == 0 and slot.get("pile"):
                text = "제가 직접 봤어요." if witness else "여기, 표면에 작은 자국이 보여."
            elif i == 5 and slot["parts"]:
                text = "돌아가셨어."
            refs = slot["introduce"] if i == 0 else []
            role = "fact" if refs else "handoff" if i == count - 1 else "meaning"
            effect = "discovery" if slot["kind"] == "발견과 정적" and i == 5 else None
            turns.append({"speaker": speaker, "text": text, "role": role, "refs": refs, "effect": effect})
        scenes.append({"slot": slot["id"], "title": slot["id"], "turns": turns, "reveals": slot["reveals"]})
    return scenes


def fake_model(monkeypatch, logic, trial, mutate=lambda stage, body, data, number: None, *, phase4=None):
    calls = []

    def run(prompt, schema, directory, settings, _heartbeat):
        stage = directory.parent.name
        data = json.loads("{" + prompt.split("\n\n{", 1)[1])
        assert settings.provider == "openai-compat" and settings.model == "fixture"
        assert not schema["additionalProperties"]
        assert set(schema["required"]) == schema["properties"].keys()
        calls.append((stage, data, schema))
        if phase4 and stage in phase4:
            body = copy.deepcopy(phase4[stage])
        elif stage == "logic":
            body = encode_logic(copy.deepcopy(logic))
        elif stage == "trial":
            body = {"dialogue": trial_rows(trial, data["fields"])}
        else:
            body = {"scenes": section_rows(data), "carryover": []}
        mutate(stage, body, data, int(directory.name))
        return llm.ModelResult(body, {}, 0)

    monkeypatch.setattr(llm, "run_model", run)
    return calls


def cli(tmp_path, *, generation=True):
    args = ["--pack", str(PACK), "--out", str(tmp_path / "case.json"), "--model", "fixture"]
    return [*args, "--debates", "3"] if generation else args


@pytest.mark.parametrize("index_with_missing_art", [False, True])
def test_stage_one_without_emblems(sample_pack, base_logic, index_with_missing_art):
    pack_dir, _ = sample_pack
    if index_with_missing_art:
        scenarios = pack_dir / "scenarios"
        scenarios.mkdir()
        (scenarios / "index.json").write_text(json.dumps({"emblems": [{"id": "missing"}]}))
    _, schema, context = generate_logic.logic_contract(pack_dir)
    assert "scenario_emblems" not in context
    assert schema["properties"]["scenario_art"] == {"type": "null"}
    output = encode_logic(base_logic)
    debate_count = len(base_logic["debates"])
    assert generate_logic.decode_logic(output, debate_count) == base_logic
    with pytest.raises(ValueError, match="scenario_art: null 필요"):
        generate_logic.decode_logic({**output, "scenario_art": "window"}, debate_count)


def test_stage_one_selects_a_catalogued_emblem(sample_pack, base_logic):
    pack_dir, png = sample_pack
    scenarios = pack_dir / "scenarios"
    scenarios.mkdir()
    for emblem_id in ("window", "goblet", "uncatalogued"):
        shutil.copyfile(png, scenarios / f"{emblem_id}.png")
    window = {"name": "달빛 창문", "mood": "고요한 밤", "tags": ["저택", "달빛"]}
    goblet = {"name": "잔", "mood": "격식 있는 모임", "tags": ["만찬"]}
    (scenarios / "index.json").write_text(json.dumps({"emblems": [
        {"id": "window", **window}, {"id": "goblet", **goblet}, {"id": "missing"},
        {"id": "../window"}, {"id": 23},
    ]}))
    prompt, schema, context = generate_logic.logic_contract(pack_dir)
    assert context["scenario_emblems"] == {"window": window, "goblet": goblet}
    assert schema["properties"]["scenario_art"] == {"type": "string", "enum": ["goblet", "window"]}
    assert "스포일러" in prompt and "표지 문양 ID 하나" in prompt

    selected = {**base_logic, "scenario_art": "window"}
    output = encode_logic(selected)
    debate_count = len(base_logic["debates"])
    assert generate_logic.decode_logic(output, debate_count, scenario_emblems=context["scenario_emblems"]) == selected
    for invalid in (None, "missing", "uncatalogued", []):
        with pytest.raises(ValueError, match="scenario_art:"):
            generate_logic.decode_logic(
                {**output, "scenario_art": invalid}, debate_count, scenario_emblems=context["scenario_emblems"],
            )


@pytest.mark.parametrize("success", [True, False])
def test_stage_one_limits_repairs(tmp_path, logic, trial, monkeypatch, capsys, success):
    def mutate(stage, output, data, attempt):
        assert stage == "logic"
        if not success or attempt == 1:
            output["cards"][0]["from_debate"] = 2

    calls = fake_model(monkeypatch, logic, trial, mutate)
    assert generate_logic.main(cli(tmp_path)) == int(not success)
    assert len(calls) == (2 if success else 3)
    repair = calls[1][1]["repair"]
    assert repair["failures"] == ["cards['오래된 코트'].from_debate: 0 필요 (현재 2)"]
    assert repair["previous_output"]["cards"][0]["from_debate"] == 2
    if success:
        assert json.loads((tmp_path / "case.json").read_text()) == logic
    else:
        assert not (tmp_path / "case.json").exists()
        assert "복구 2회 소진" in capsys.readouterr().err


@pytest.mark.parametrize("success", [True, False])
def test_stage_two_merge_allowlist_and_targeted_repair(tmp_path, logic, trial, monkeypatch, capsys, success):
    original = copy.deepcopy(logic)

    def mutate(stage, output, data, attempt):
        assert stage == "trial"
        output.update(core="bad.", open="bad.", rules={}, readings={}, truth=[], cards={}, briefing=[], roles={}, table={},
                      debates=[{"links": [{"word": "변경", "counter": {"asp": "bad."}}]}])
        output["dialogue"].append({"path": "debates[0].links[0].word", "lines": []})
        output["dialogue"].append({"path": "debates[0].links[0].counter", "lines": []})
        loop = next(row for row in output["dialogue"] if row["path"] == "debates[0].loop_lines")
        if not success or attempt == 1:
            loop["lines"][0]["text"] = "(한 바퀴 돌까.)"
        if attempt > 1:
            output["dialogue"].append({"path": "opening", "lines": []})

    calls = fake_model(monkeypatch, logic, trial, mutate)
    source = tmp_path / "logic.json"
    source.write_text(json.dumps(original))
    assert write_trial.main([str(source), *cli(tmp_path, generation=False)]) == int(not success)
    assert len(calls) == (2 if success else 3)
    assert list(calls[1][1]["fields"]) == ["debates[0].loop_lines"]
    assert "한 바퀴" in calls[1][1]["repair"]["failures"][0]
    assert json.loads(source.read_text()) == original
    if success:
        assert json.loads((tmp_path / "case.json").read_text()) == trial
    else:
        assert not (tmp_path / "case.json").exists()
        assert "복구 2회 소진" in capsys.readouterr().err


def test_stage_two_repairs_24_hour_dialogue(tmp_path, logic, trial, monkeypatch):
    target = "debates[0].links[0].right"
    link = trial["debates"][0]["links"][0]
    link["right"] = [[trial["player"], "저녁 8시 20분에 확인했어."], *link["right"][1:]]

    def mutate(stage, output, data, attempt):
        if attempt == 1:
            row = next(row for row in output["dialogue"] if row["path"] == target)
            row["lines"][0]["text"] = "20:20에 확인했어."

    calls = fake_model(monkeypatch, logic, trial, mutate)
    source = tmp_path / "logic.json"
    source.write_text(json.dumps(logic))
    assert write_trial.main([str(source), *cli(tmp_path, generation=False)]) == 0
    assert len(calls) == 2
    repair = calls[1][1]
    assert list(repair["fields"]) == [target]
    assert "20:20" in repair["repair"]["failures"][0]
    assert json.loads((tmp_path / "case.json").read_text()) == trial


@pytest.mark.parametrize("count", [7, 8, 9])
def test_v2_chunks(logic, count):
    for i in range(count - len(logic["cards"])):
        logic["cards"][f"종이 {i}"] = {**logic["cards"]["방문 기록"], "asp": f"extra_note({i})."}
    shape, _, slots = write_scenes.prepare_v2(logic, PACK)
    chunks = write_scenes.split_sections(slots, shape, len(logic["debates"]))
    assert list(chunks) == ["intro-discovery", "investigation-1", "investigation-2"]
    assert [slot["at_table"] for slot in chunks["intro-discovery"]].count(True) == 1
    assert all(not slot.get("pile") for slot in chunks["intro-discovery"])
    assert all(3 <= len(chunks[key]) <= 5 for key in list(chunks)[1:])
    assert sum(map(len, list(chunks.values())[1:])) == count
    assert all(slot["before_debate"] == 0 for slot in slots)


def test_fresh_and_resumed_dry_runs(tmp_path, logic, trial, capsys):
    args = cli(tmp_path)
    assert generate_case.main([*args, "--theme", "봉인된 편지", "--dry-run"]) == 0
    output = capsys.readouterr().out
    for stage in ("logic", "trial", "scenes"):
        assert f"=== {stage} prompt ===" in output and f"=== {stage} schema ===" in output
    assert "봉인된 편지" in output and "저택 주인" in output
    assert list(tmp_path.iterdir()) == []
    source = tmp_path / "trial.json"
    source.write_text(json.dumps(trial))
    assert generate_case.main([*args, "--from-trial", str(source), "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert all(f"=== {name} (" in output for name in ("intro-discovery", "investigation-1", "investigation-2"))
    assert list(tmp_path.iterdir()) == [source]


def test_slo_dry_run_previews_all_stages_with_action_requirements(tmp_path, capsys):
    args = [*cli(tmp_path), "--slo", "--require-zero-evidence", "--require-agree", "--strict-warn", "--dry-run"]
    assert generate_case.main(args) == 0
    output = capsys.readouterr().out
    for stage in ("logic-blueprint", "logic-compile", "trial", "scenes"):
        assert f"=== {stage} prompt ===" in output and f"=== {stage} schema ===" in output
    blueprint = output.split("=== logic-blueprint prompt ===\n", 1)[1].split("\n=== logic-blueprint schema ===", 1)[0]
    context = json.loads("{" + blueprint.split("\n\n{", 1)[1])
    assert context["require_zero_evidence"] is True and context["require_agree"] is True
    assert list(tmp_path.iterdir()) == []


@pytest.fixture
def generated(tmp_path, logic, trial, monkeypatch):
    calls = fake_model(monkeypatch, logic, trial)
    assert generate_case.main(cli(tmp_path)) == 0
    case = json.loads((tmp_path / "case.json").read_text())
    shape, voices, slots = write_scenes.prepare_v2(case, PACK)
    return case, shape, voices, slots, calls


def scene_failures(case, shape, voices, slots):
    return check_scenes(case, slots, shape, [p["short_name"] for p in voices["people"]],
                        host=voices["host"], v2=True, pack_dir=PACK)


def test_full_mocked_pipeline(generated, pack, trial):
    case, shape, voices, slots, calls = generated
    assert [stage for stage, _, _ in calls] == ["logic", "trial", "intro-discovery", "investigation-1", "investigation-2"]
    assert {key: value for key, value in case.items() if key != "scenes"} == trial
    assert check_case(case, stage="full", v2=True, pack_dir=PACK) == []
    assert scene_failures(case, shape, voices, slots) == []
    StoryCase.model_validate(case).validate_pack(pack)
    assert len(case["scenes"][0]["lines"]) == 8
    evidence = [scene for scene in case["scenes"] if scene.get("pile")]
    assert len(evidence) == 7 and all(len(scene["lines"]) == 6 for scene in evidence)
    assert all(scene["time_label"] and scene["place"] for scene in case["scenes"])
    assert len({scene["pile"]["room"] for scene in evidence}) == 4


def record_game_actions(monkeypatch):
    original = Game.act
    actions = []

    def act(game, action):
        assert game.snapshot()["version"] == action["version"]
        result = original(game, action)
        actions.append((action, result["result"], result["penalty_ms"]))
        return result

    monkeypatch.setattr(Game, "act", act)
    return actions


def test_playthrough_uses_cumulative_facts_and_accepts_perjury_and_card_agreement(generated, pack, monkeypatch):
    case, _, _, _, _ = generated
    first, second, last = [debate["links"][0] for debate in case["debates"]]
    first["establishes"] = ["known_before_second."]
    followup = {
        "prompt": "앞에서 무엇을 확인했지?", "options": [
            {"label": "아직 모른다"}, {"label": "기록을 확인했다", "correct": True},
        ],
    }
    second.update(zero_evidence=True, zero_evidence_mode="perjury", followup=followup)
    case["rules"]["proved"] = {"asp": ":- known_before_second, mark(1,old)."}
    last.update(expect="block", agree={"text": "관찰에 동의해.", "expect": "agree", "holds": ["mark(2,new)"]})
    actions = record_game_actions(monkeypatch)
    result = generate_case.playthrough(StoryCase.model_validate(case), pack)
    assert result["status"] is Status.WON and result["remaining_ms"] == result["budget_ms"]
    assert [verdict for action, verdict, _ in actions if action["type"] in {"pick", "followup"}] == [
        "break", "correct", "zero_break", "correct",
        "agree", "agree_correct",
    ]
    assert all(penalty == 0 for _, _, penalty in actions)
    assert [action["option"] for action, _, _ in actions if action["type"] == "followup"] == [1]


def test_playthrough_accepts_joint_and_shift_combos(generated, pack, monkeypatch):
    case = generated[0]
    first, second, _ = [debate["links"][0] for debate in case["debates"]]
    key1, key2, _, key4, key5, *_ = case["cards"]
    case["cards"][key1]["asp"] += " note(10)."
    case["cards"][key2]["asp"] = " note(11)."
    case["rules"]["joint"] = {"asp": ":- note(11), note(3), mark(1,old)."}
    first["combo"] = {"mode": "shift", "claim": ":- not choice.", "shift_by_card": {key1: first["lead"]}}
    case["cards"][key5]["asp"] += " :- choice."
    second["combo"] = {"mode": "joint", "shift_by_card": {key2: second["lead"], key4: second["lead"]}}
    actions = record_game_actions(monkeypatch)
    result = generate_case.playthrough(StoryCase.model_validate(case), pack)
    assert result["status"] is Status.WON
    assert [verdict for _, verdict, _ in actions].count("combo_shift") == 2


def test_chronicle_allows_timed_card_and_debate_gates_but_catches_card_copies(generated):
    case = generated[0]
    card = next(iter(case["cards"]))
    case["chronicle"] = [
        {"time": "18:30", "summary": "손님들이 정원 쪽에서 모였다.", "source": "card", "after_card": card},
        {"time": "19:20", "summary": "복도에서 모임이 끝났다.", "source": "debate", "after_debate": 0},
    ]
    story = StoryCase.model_validate(case)
    assert generate_case.chronicle_failures(story) == []
    copy_entry = ChronicleEntry(time="수사 중", summary=story.cards[card].text, source="card", after_card=card)
    failures = generate_case.chronicle_failures(story.model_copy(update={"chronicle": [copy_entry]}))
    assert [finding.split(": ", 1)[0] for finding in failures] == ["chronicle[0].time", "chronicle[0].summary"]


def test_pipeline_requires_a_winning_playthrough_before_publishing_output(tmp_path, logic, trial, monkeypatch, capsys):
    fake_model(monkeypatch, logic, trial)
    original = Game.act

    def failed_pick(game, action):
        outcome = original(game, action)
        if action["type"] == "pick":
            outcome["result"] = "wrong_card"
        return outcome

    monkeypatch.setattr(Game, "act", failed_pick)
    assert generate_case.main(cli(tmp_path)) == 1
    assert "최종 플레이 검사" in capsys.readouterr().err
    assert not (tmp_path / "case.json").exists()


@pytest.fixture
def mixed_logic(logic):
    case = copy.deepcopy(logic)
    guilty = next(person for person, role in case["table"]["participants"].items() if role == "murderer")
    _, _, context = generate_logic.logic_contract(PACK)
    first, second, third = [person for person, role in case["table"]["participants"].items()
                            if role == "citizen" and person != context["table"]["player"]]
    refuted = case["debates"][1]["links"][0]["speaker"]
    speaker_id = next(person["id"] for person in context["people"] if person["short_name"] == refuted)
    perjury_event = f"lied({speaker_id})"
    case["core"] = (
        "{ verified; alternative; final_claim; decoy; decoy_two; decoy_three; extra }. "
        f"1 {{ culprit({guilty}); culprit({first}); culprit({second}); culprit({third}) }} 1."
    )
    case["open"] = "first_piece. second_piece."
    case["rules"] = {
        "confirm": {"asp": "verified :- first_piece, second_piece, note(0).",
                    "common": False,
                    "requires": ["first_piece", "second_piece"]},
        "clock": {"asp": f":- culprit({first}), first_piece, note(0).", "common": False,
                  "requires": ["first_piece"]},
        "exclude": {"asp": f":- alternative, first_piece, not culprit({first}). "
                           f":- culprit({second}), {perjury_event}.", "common": False,
                    "requires": ["first_piece"]},
        "join": {"asp": f":- final_claim, not culprit({second}), note(0), note(1), first_piece. "
                        f":- culprit({third}), not culprit({second}), note(0), note(1), first_piece.", "common": False,
                 "requires": ["first_piece"]},
    }
    case["truth"] = [f"culprit({guilty})"]
    case["briefing"][1] = "낭독회가 끝나자 손님들은 흩어졌다. 창가 시계가 멈췄지만 탁상 시계는 계속 간다."
    for index, role in enumerate(case["roles"].values()):
        role["exposes"] = ["first_piece", "second_piece"] if index == 1 else []
    case["premise_glosses"] = {"first_piece": "창가 시계가 멈췄다.", "second_piece": "탁상 시계는 계속 간다.",
                              "note(0)": "천 표면에 작은 자국이 보인다."}
    card_key = next(iter(case["cards"]))
    case["exposes_by_role"] = {f"card:{card_key}": ["note(0)"]}
    room = case["cards"][card_key]["room"]
    case["chronicle"] = [{"time": "18:30", "place": room, "summary": "손님들이 온실로 이동했다.",
                          "source": "scene", "after_scene": 1, "after_card": None, "after_debate": None},
                         {"time": "18:45", "place": room, "summary": "복도에서 잠금 장치가 내려갔다.",
                          "source": "card", "after_scene": None, "after_card": card_key, "after_debate": None}]
    for i, card in enumerate(case["cards"].values()):
        card.update(asp=f"note({i}).", role=("negative", "trick")[i] if i < 2 else "meta", map_pin=None)
    for i, debate in enumerate(case["debates"]):
        winning, other, distractor = debate["links"]
        last = {**copy.deepcopy(distractor), "word": "그림자", "line": "그림자도 확인했어."}
        debate["links"].append(last)
        for link in debate["links"]:
            link.update(establishes=[], combo=None, followup=None, agree=None, zero_evidence=False, zero_evidence_mode=None)
        atom = ("verified", "alternative", "final_claim")[i]
        winning.update(claim=f":- not {atom}.", expect="break" if i else "block", block=None if i else "backed")
        winning["counter"]["asp"] = f":- {atom}."
        winning["agree"] = {"text": "발언에 동의한다.", "holds": [atom], "expect": "block" if i else "agree",
                            "combo": None, "zero_evidence": False, "zero_evidence_mode": None}
        other["agree"] = {**winning["agree"], "holds": ["decoy"], "expect": "block"}
        for link, decoy in zip((other, distractor, last), ("decoy", "decoy_two", "decoy_three"), strict=True):
            link.update(claim=f":- not {decoy}.", block="lack")
            link["counter"]["asp"] = f":- {decoy}."
        debate["establishes"] = []
        debate["followup"] = {"prompt": "어느 쪽일까?", "options": [
            {"label": "첫 번째", "person": second, "correct": False},
            {"label": "두 번째", "person": guilty, "correct": True},
        ]}
        if i == 2:
            winning.update(combo={"mode": "joint", "claim": None, "prompt": None}, establishes=[f":- culprit({third})."])
            debate["followup"] = None
        elif i == 1:
            winning.update(zero_evidence=True, zero_evidence_mode="perjury", establishes=[f"{perjury_event}."],
                           followup=debate["followup"])
            debate["followup"] = None
        else:
            winning["establishes"] = [f":- culprit({first})."]
    assert check_case(case, stage="logic", v2=True, pack_dir=PACK, slo=True, strict_warn=True) == []
    return case


@pytest.fixture
def mixed_trial(mixed_logic):
    case = copy.deepcopy(mixed_logic)
    player, other = case["player"], case["debates"][0]["speaker"]
    for _, owner, key, (minimum, _) in dialogue_fields(case):
        if key == "loop_lines":
            owner[key] = [[player, "(어느 부분이 어긋나지?)"]]
        elif key in {"rebuttal", "wrong_card"}:
            owner[key] = [[player, "다르게 봤어."], [other, "그렇게 볼 수 없지."], [player, "그 말은 거둘게."]]
        elif key == "reactions":
            owner[key] = [[player, "조금 더 확인해 보자."]]
        else:
            owner[key] = [[player, "조금 더 확인해 보자."] for _ in range(minimum)]
    assert check_case(case, v2=True, pack_dir=PACK, slo=True, strict_warn=True) == []
    return case


def phase4_responses(case):
    room = case["table"]["start_room"]
    culprit = next(person for person, role in case["table"]["participants"].items() if role == "murderer")
    blueprint = {
        "title": case["title"], "scenario_art": case["scenario_art"], "culprit_id": culprit, "crime_room": room,
        "core_crime": {"method": "시계를 고장 내 시간을 숨김", "time": "18:30", "victim_routine": "시계 두 개를 맞춘다."},
        "cover_up_loops": [
            {"threat": "시곗바늘이 멈췄다.", "operator": "기존 고장으로 꾸밈", "layer": "시간",
             "meta_evidence": "시곗바늘 굽음", "negative_evidence_diff": "부러진 톱니가 없다."},
            {"threat": "다른 시계가 움직인다.", "operator": "비교한 기록을 숨김", "layer": "기록",
             "meta_evidence": "접힌 기록", "negative_evidence_diff": "뒤쪽 날짜가 없다."},
        ],
        "cards_plan": [
            {"id": card_key, "observation_summary": card["text"],
             **{key: card[key] for key in ("title", "room", "kind", "role", "art", "subject", "speaker", "map_pin")}}
            for card_key, card in case["cards"].items()
        ],
        "premises_plan": [
            {"source": source, "gloss": case["premise_glosses"][atom]}
            for source, atoms in [("b1", case["roles"]["b1"]["exposes"]), *case["exposes_by_role"].items()]
            for atom in atoms
        ],
        "rounds_plan": [
            {"agenda": debate["agenda"], "speaker": debate["speaker"],
             "eliminated_escape_hypotheses": ["시계가 평소와 다르게 움직이지 않았다."],
             "establishes_summary": "두 시계의 상태를 확인했다.", "pattern": pattern,
             "has_followup": bool(debate.get("followup") or debate["links"][0].get("followup")), "dual_button_count": 2,
             "red_words_plan": [link["word"] for link in debate["links"]]}
            for debate, pattern in zip(case["debates"], ("agree_card", "zero_perjury", "combo_joint"), strict=True)
        ],
        "chronicle_plan": [{key: entry[key] for key in ("time", "place", "summary")} for entry in case["chronicle"]],
    }
    compiled = encode_logic(case)
    compiled["debates"] = mark_debate_lines(compiled["debates"])
    compiled["premise_glosses"] = [{"id": atom, "gloss": gloss} for atom, gloss in case["premise_glosses"].items()]
    compiled["exposes_by_role"] = [{"id": source, "exposes": atoms} for source, atoms in case["exposes_by_role"].items()]
    patch = {
        "card_titles": [{"id": "c1", "title": "천 표면 관찰 기록"}], "card_map_pins": [],
        "exposes_by_role": [], "roles_exposes": [{"id": "b1", "exposes": case["roles"]["b1"]["exposes"]}],
        "premise_glosses": [], "rule_scopes": [], "readings": None, "chronicle": None, "briefing": case["briefing"],
    }
    return {"logic-blueprint": blueprint, "logic-compile": compiled, "logic-t4-patch": patch}


@pytest.mark.parametrize(("keys", "path", "common_rule"), [
    (("rules", "confirm", "asp"), "rules['confirm'].asp", True),
    (("rules", "confirm", "asp"), "rules['confirm'].asp", False),
    (("cards", "c1", "asp"), "cards['c1'].asp", False),
    (("debates", 1, "links", 0, "claim"), "debates[1].links[0].claim", False),
])
def test_slo_compile_repair_identifies_the_invalid_asp_field(mixed_logic, keys, path, common_rule):
    case = normalize_to_card_ids(mixed_logic)
    case["rules"]["confirm"]["common"] = common_rule
    block = case
    for key in keys[:-1]:
        block = block[key]
    block[keys[-1]] = "valid_fact.\nbroken(."

    report = generate_logic.diagnose_compiled(case, PACK, strict_warn=True)
    repair = generate_logic.repair_context(report, None, case)
    assert report.tier == 1
    assert repair["locations"] == [path]
    failure, = repair["failures"]
    assert failure.startswith(f"schema {path}:")
    assert "'broken(.'" in failure and "<string>:2:" in failure


@pytest.mark.parametrize("resumed", [False, True])
def test_slo_pipeline_uses_finalized_logic_and_wins(tmp_path, mixed_logic, mixed_trial, pack, monkeypatch, capsys, resumed):
    flags = ["--slo", "--strict-warn", "--require-zero-evidence", "--require-agree"]
    args = [*cli(tmp_path, generation=not resumed), *flags]
    expected_stages = ["trial", "intro-discovery", "investigation-1", "investigation-2"]
    if resumed:
        source = tmp_path / "compiled-logic.json"
        source.write_text(json.dumps(mixed_logic))
        args += ["--from-logic", str(source)]
    else:
        mixed_logic = normalize_to_card_ids(mixed_logic)
        mixed_trial = normalize_to_card_ids(mixed_trial)
        expected_stages = ["logic-blueprint", "logic-compile", "logic-t4-patch", *expected_stages]

    def mutate(stage, output, data, attempt):
        if stage == "logic-compile" and attempt == 1:
            output["roles"][1]["exposes"].remove("second_piece")
            output["briefing"][1] = "말판에서 손님들이 흩어졌다."
        if stage == "intro-discovery":
            output["scenes"][1]["turns"][0]["text"] = "창가 시계는 멈췄고 탁상 시계는 가요."

    phase4 = phase4_responses(mixed_logic) if not resumed else None
    if phase4:
        for case in (mixed_logic, mixed_trial):
            case["cards"]["c1"]["title"] = "천 표면 관찰 기록"
    calls = fake_model(monkeypatch, mixed_logic, mixed_trial, mutate, phase4=phase4)
    moves = record_game_actions(monkeypatch)
    assert generate_case.main(args) == 0, capsys.readouterr().err
    assert [stage for stage, _, _ in calls] == expected_stages
    if not resumed:
        assert calls[0][1]["require_zero_evidence"] and calls[0][1]["require_agree"]
        assert any(failure.startswith("E003") for failure in calls[2][1]["failures"])
        assert calls[2][1]["replacement_fields"] == ["briefing"]
        recorded_efforts = {
            path.parent.parent.name: json.loads(path.read_text())["effort"] for path in tmp_path.rglob("meta.json")
        }
        assert recorded_efforts == dict.fromkeys(expected_stages[2:], "medium") | dict.fromkeys(expected_stages[:2], "high")
    trial_prompt, intro_prompt = [data for stage, data, _ in calls if stage in {"trial", "intro-discovery"}]
    assert trial_prompt["logic"] == mixed_logic
    assert trial_prompt["card_titles"] == {key: card.get("title") or key for key, card in mixed_logic["cards"].items()}
    assert intro_prompt["briefing"]["b1"] == mixed_logic["briefing"][1]
    assert intro_prompt["slots"][1]["expose_glosses"] == {
        atom: mixed_logic["premise_glosses"][atom] for atom in mixed_logic["roles"]["b1"]["exposes"]
    }
    out = json.loads((tmp_path / "case.json").read_text())
    assert {key: value for key, value in out.items() if key != "scenes"} == mixed_trial
    assert out["scenes"][1]["exposes"] == ["first_piece", "second_piece"]
    assert out["chronicle"] == mixed_logic["chronicle"]
    assert {card_key for scene in out["scenes"] for card_key in scene["reveals"]} == set(mixed_logic["cards"])
    card_key = out["chronicle"][1]["after_card"]
    card_scene = next(scene for scene in out["scenes"] if card_key in scene["reveals"])
    assert card_scene["exposes"] == out["exposes_by_role"][f"card:{card_key}"]
    assert [result for move, result, _ in moves if move["type"] in {"pick", "followup"}] == [
        "agree", "agree_correct", "correct", "zero_break", "correct", "break", "combo_shift", "correct",
    ]
    presented = [move["card"] for move, _, _ in moves if move["type"] == "pick" and move["card"] is not None]
    assert set(presented) == set(list(mixed_logic["cards"])[:2])
    story = StoryCase.model_validate(out)
    result = generate_case.playthrough(story, pack)
    assert result["status"] is Status.WON
    assert {card["name"] for card in result["cards"]} == {story.card_title(key) for key in story.cards}


def test_slo_t4_replaces_sole_unused_reading_and_freezes_other_fields(tmp_path, mixed_logic, monkeypatch):
    expected = normalize_to_card_ids(mixed_logic)
    phase4 = phase4_responses(expected)
    unused = {"id": "optional", "asp": ":- note(0)."}
    phase4["logic-compile"]["readings"] = [unused]
    phase4["logic-t4-patch"].update(
        card_titles=[], roles_exposes=[], readings=encode_logic(expected)["readings"],
        chronicle=[{**expected["chronicle"][0], "summary": "이 사건과 무관한 시간 기록."}],
        briefing=[*expected["briefing"][:-1], "이 사건과 무관한 경위."],
    )
    calls = fake_model(monkeypatch, expected, None, phase4=phase4)
    repaired = generate_logic.generate_logic(
        PACK, settings=llm.model_settings("openai-compat", "fixture", "high", 1800), root=tmp_path,
        slo=True, require_zero_evidence=True, require_agree=True, strict_warn=True,
    )

    assert [stage for stage, *_ in calls] == ["logic-blueprint", "logic-compile", "logic-t4-patch"]
    t4_prompt = calls[2][1]
    assert t4_prompt["replacement_fields"] == ["readings"]
    failure, = t4_prompt["failures"]
    assert failure.startswith("읽어 넣기 optional: 카드 없이도 지우는 세계가 없음")
    before = t4_prompt["candidate"]
    assert before["readings"] == {"optional": {"asp": unused["asp"]}}
    assert repaired == {**before, "readings": expected["readings"]} == expected
    assert generate_logic._frozen_logic(repaired) == generate_logic._frozen_logic(before)
    assert generate_logic.diagnose_compiled(repaired, PACK, strict_warn=True).failures == []


@pytest.mark.parametrize("flag", ["--require-zero-evidence", "--require-agree"])
def test_action_requirements_need_slo(tmp_path, capsys, flag):
    assert generate_case.main([*cli(tmp_path), flag, "--dry-run"]) == 1
    assert "--slo가 필요" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_board_connections_cover_the_pack_and_reach_each_generation_stage(generated, pack):
    from culprit.compiler import pipeline_support
    from culprit.compiler.scene_prompt import scene_instructions

    connections = pipeline_support.board_connections(PACK)
    assert set(connections) == {room.id for room in pack.board.rooms}
    assert connections["entrance"].startswith("현관 홀: 대연회장(문)과만 연결")
    assert "주방" in connections["entrance"].split("직접 연결 없음: ")[1]
    assert connections["kitchen"].startswith("주방: 초상화 회랑(문), 식료품 창고(문), 정원(문)")
    assert "와인 저장고(잠긴 계단, 저장고 열쇠 필요)" in connections["pantry"]
    assert "식료품 창고(잠긴 계단, 저장고 열쇠 필요)" in connections["cellar"]
    assert "음악실(환풍구)" in connections["study"] and "서재(환풍구)" in connections["music_room"]
    assert "정원(창문)" in connections["gallery"] and "초상화 회랑(창문)" in connections["garden"]
    for room in pack.board.rooms:
        expected = {
            other.name for other in pack.board.rooms if other.id != room.id
            and not any(set(opening.rooms) == {room.id, other.id} for opening in pack.board.openings)
        }
        disconnected = connections[room.id].split("직접 연결 없음: ")[1]
        assert set(disconnected.split(", ")) == expected

    _, shape, _, _, calls = generated
    for _, data, _ in calls:
        assert data["board_connections"] == connections
    for instructions in (generate_logic.logic_contract(PACK)[0], write_trial.INSTRUCTIONS,
                         scene_instructions(shape)):
        assert "board_connections" in instructions and "시야" in instructions and "지어내지 않는다" in instructions


def test_stage_one_card_schema_and_prompt_describe_map_pin(pack):
    from culprit.compiler.pipeline_support import array_schema, nullable, object_schema, string_enum

    instructions, schema, _ = generate_logic.logic_contract(PACK)
    card = schema["properties"]["cards"]["items"]
    assert card["properties"]["map_pin"] == nullable(object_schema(
        room=string_enum(pack.ids("place")), people=array_schema(string_enum(pack.ids("person")), 1),
    ))
    assert "map_pin" in card["required"]
    assert "map_pin" in instructions and "null" in instructions


def test_evidence_handoff_prompts_close_with_a_move_on_cue(generated):
    from culprit.compiler.scene_prompt import scene_instructions

    _, shape, _, slots, _ = generated
    evidence = [slot for slot in slots if "pile" in slot]
    assert {slot["next_focus"]["type"] for slot in evidence} == {"scene", "debate"}
    assert all("직접 질문" in slot["next_focus"]["guide"] for slot in evidence)
    instructions = scene_instructions(shape)
    assert "직접 질문" in instructions and "수사 말판" in instructions
    assert "그 화자의 의문(handoff)" not in instructions


@pytest.mark.parametrize(("mode", "rule"), [
    ("bad_title", "테이블 호칭"), ("pre_host_title", "테이블 공개 순서"),
    ("pre_host_room", "테이블 공개 순서"), ("pre_host_noun", "테이블 공개 순서"),
    ("table_short", "장면 길이"), ("table_long", "장면 길이"),
    ("evidence_short", "장면 길이"), ("evidence_long", "장면 길이"), ("late", "단일 수사"),
    ("bad_room", "말판 방"), ("same_room", "말판 방"), ("no_room", "말판 방"), ("mismatch", "말판 방"),
])
def test_scene_v2_rules(generated, mode, rule):
    case, shape, voices, slots, _ = generated
    table = case["scenes"][0]
    piles = [scene for scene in case["scenes"] if scene.get("pile")]
    evidence = piles[0]
    if mode == "bad_title":
        table["lines"][0][1] = "주인님이 낭독회를 연대요."
    elif mode.startswith("pre_host_"):
        mention = {"pre_host_title": "저택 주인", "pre_host_room": "온실", "pre_host_noun": "낭독회"}[mode]
        table["lines"][0][1] = "시나리오를 읽어 볼게요."
        table["lines"][1][1] = f"{mention} 얘기야?"
    elif mode in {"table_short", "evidence_short"}:
        (table if mode == "table_short" else evidence)["lines"].pop()
    elif mode in {"table_long", "evidence_long"}:
        (table if mode == "table_long" else evidence)["lines"].extend([
            [case["player"], "이건 살펴봐야겠어."]] * 5)
    elif mode == "late":
        evidence["before_debate"] = 1
    elif mode == "bad_room":
        evidence["pile"]["room"] = "imaginary"
    elif mode == "no_room":
        del evidence["pile"]
    elif mode == "mismatch":
        evidence["pile"]["room"] = piles[1]["pile"]["room"]
    else:
        for scene in piles:
            scene["pile"]["room"] = evidence["pile"]["room"]
    failures = scene_failures(case, shape, voices, slots)
    assert any(f.rule == rule for f in failures), failures
    if mode == "bad_room":
        assert any(f.rule == "StoryCase.validate_pack" for f in failures)
    if mode == "same_room":
        assert any("수사 방 4–6곳" in f.message for f in failures)


@pytest.mark.parametrize("success", [True, False])
def test_stage_three_repairs_only_failing_slot(tmp_path, logic, trial, monkeypatch, success):
    def mutate(stage, output, data, attempt):
        if stage == "intro-discovery" and (attempt == 1 or not success):
            output["scenes"][0]["turns"][0]["text"] = "주인님이 기다리신대요."

    calls = fake_model(monkeypatch, logic, trial, mutate)
    source = tmp_path / "trial.json"
    source.write_text(json.dumps(trial))
    assert generate_case.main([*cli(tmp_path), "--from-trial", str(source)]) == int(not success)
    stages = [stage for stage, _, _ in calls]
    assert stages == (["intro-discovery", "intro-discovery", "investigation-1", "investigation-2"] if success
                      else ["intro-discovery"] * 3)
    assert [slot["id"] for slot in calls[1][1]["slots"]] == ["d0-0"]
    assert "테이블 호칭" in calls[1][1]["repair"]["findings"][0]
    assert (tmp_path / "case.json").exists() is success


@pytest.mark.parametrize("stop", ["logic", "trial"])
def test_orchestrator_checkpoint_and_stop(tmp_path, logic, trial, monkeypatch, stop):
    calls = fake_model(monkeypatch, logic, trial)
    args = [*cli(tmp_path), "--stop-after", stop]
    if stop == "trial":
        source = tmp_path / "logic.json"
        source.write_text(json.dumps(logic))
        args += ["--from-logic", str(source)]
    assert generate_case.main(args) == 0
    assert [stage for stage, _, _ in calls] == [stop]
    actual = json.loads((tmp_path / "case.json").read_text())
    assert actual == (logic if stop == "logic" else trial)


def test_scenario_example_and_paced_evidence(generated):
    _, _, _, _, calls = generated
    intro = next(data for stage, data, _ in calls if stage == "intro-discovery")
    table = next(scene for scene in intro["example"]["scenes"] if scene.get("at_table"))
    assert 8 <= len(table["turns"]) <= 12
    assert "저택 주인" in table["turns"][0]["text"]
    assert all("주인님" not in turn["text"] for turn in table["turns"])
    evidence = next(scene for scene in intro["example"]["scenes"] if scene["kind"] == "증거 확인")
    assert 6 <= len(evidence["turns"]) <= 10


def test_v2_line_repair_keeps_investigation_and_logic(generated, monkeypatch, tmp_path):
    from culprit.compiler import repair_lines

    case, _, _, _, _ = generated
    original = copy.deepcopy(case)
    case["scenes"][0]["lines"][0][1] = "주인님이 정원에서 낭독회를 연대요."
    source, out = tmp_path / "trial_with_scenes.json", tmp_path / "repaired.json"
    source.write_text(json.dumps(case, ensure_ascii=False))
    monkeypatch.setenv("CULPRIT_HOME", str(tmp_path / "state"))
    calls = []

    def repair(prompt, schema, call_dir, settings, heartbeat):
        calls.append(prompt)
        assert "scenario_terms" in prompt and "테이블 호칭" in prompt
        instructions, data = prompt.split("\n\n", 1)
        assert "board_connections" in instructions and "시야" in instructions
        assert "직접 질문" in instructions
        assert json.loads(data)["board_connections"] == generate_logic.logic_contract(PACK)[2]["board_connections"]
        return llm.ModelResult({"replacements": [
            {"scene": 0, "line": 0, "text": original["scenes"][0]["lines"][0][1]},
        ]}, {}, 0)

    monkeypatch.setattr(llm, "run_model", repair)
    assert repair_lines.main([str(source), "--out", str(out), "--v2", "--pack", str(PACK)]) == 0
    assert len(calls) == 1
    assert json.loads(out.read_text()) == original
    assert json.loads(source.read_text()) == case
