import copy
import json
import re
from pathlib import Path

import pytest

from culprit.llm import ModelResult
from .test_check_c2_v2 import PACK, logic, pack, trial
from .test_generate_pipeline import section_rows
from .test_write_scenes import fake_generation, payload, writer


def save_case(path, case):
    path.write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def prior_case(writer, monkeypatch):
    module, _, _, _, args, out = writer
    fake_generation(writer, monkeypatch)
    assert module.main(args) == 0
    original = json.loads(out.read_text(encoding="utf-8"))
    original["scenes"][5]["author_metadata"] = {"tags": ["검토 완료"], "published": False}
    save_case(Path(args[0]), original)
    return original


@pytest.fixture
def targeted_model(writer, prior_case, monkeypatch):
    module, *_ = writer
    by_slot = {scene["slot"]: scene for scene in prior_case["scenes"]}

    def draft(slot_id, attempt):
        scene = module.pack_repair_draft(by_slot[slot_id])
        scene["title"] = f"{slot_id} 수정 {attempt}"
        scene["turns"][-1]["text"] += f" (수정 {attempt})"
        return scene

    def install(alter=None):
        calls = []

        def fake(prompt, schema, call_dir, settings, heartbeat):
            data = payload(prompt)
            attempt = int(call_dir.name)
            calls.append((call_dir, data))
            scenes = [draft(slot["id"], attempt) for slot in data["slots"]]
            if alter is not None:
                alter(scenes, attempt, draft)
            return ModelResult({"scenes": scenes, "carryover": []}, {}, 0.2)

        monkeypatch.setattr(module, "run_model", fake)
        return calls

    return install


def requested_slots(data):
    return [slot["id"] for slot in data["slots"]]


def test_list_slots_without_output_or_model(writer, capsys):
    module, _, _, slots, args, out = writer
    roles_path = Path(args[args.index("--roles") + 1])
    roles = json.loads(roles_path.read_text(encoding="utf-8"))
    roles["b0"] = {"role": roles["b0"], "place": "응접실"}
    save_case(roles_path, roles)

    assert module.main([*args[:args.index("--out")], "--list-slots"]) == 0

    lines = capsys.readouterr().out.splitlines()
    rows = [line for line in lines if any(slot["id"] in line for slot in slots)]
    assert len(rows) == len(slots)
    for index, (row, slot) in enumerate(zip(rows, slots, strict=True)):
        assert re.match(rf"\s*(?:scene:)?{index}\b", row)
        assert slot["id"] in row
        assert f"before-debate{slot['before_debate']}" in row
        assert f"at_table={str(slot['at_table']).lower()}" in row
        assert all(item in row for item in slot["reveals"] + slot["introduce"])
    assert "응접실" in rows[0]
    assert not out.exists()
    assert not (out.parent / "state").exists()


@pytest.mark.parametrize("selector", ["d0-4", "4", "scene:4", "card:단서 가"])
def test_only_slot_rewrites_one_scene_and_preserves_case(writer, prior_case, targeted_model, selector):
    module, _, _, _, args, out = writer
    calls = targeted_model()
    source = Path(args[0])
    input_bytes = source.read_bytes()
    note = "기록을 직접 읽는 목소리로 바꾼다."

    assert module.main([*args, "--only-slot", selector, "--note", note]) == 0

    assert source.read_bytes() == input_bytes
    [(call_dir, data)] = calls
    assert requested_slots(data) == ["d0-4"]
    assert data["editorial_note"] == note
    assert data["earlier"]["recent_titles"] == [scene["title"] for scene in prior_case["scenes"][:4]]
    assert data["earlier"]["last_lines"] == prior_case["scenes"][3]["lines"][-6:]
    assert call_dir == out.parent / "state" / "compiler" / "case" / "slots" / "before-debate0" / "1"
    expected = copy.deepcopy(prior_case)
    expected["scenes"][4]["title"] = "d0-4 수정 1"
    expected["scenes"][4]["lines"][-1][1] += " (수정 1)"
    assert json.loads(out.read_text(encoding="utf-8")) == expected


def test_only_slot_adds_beat_to_regenerated_discovery(writer, prior_case, targeted_model):
    module, _, _, _, args, out = writer
    discovery_index = 3
    del prior_case["scenes"][discovery_index]["beats"]
    save_case(Path(args[0]), prior_case)
    reveal = "바닥에 엎드린 채 미동도 없으시네요"

    def reveal_body(scenes, attempt, draft):
        scenes[0]["turns"][3]["text"] = reveal
        scenes[0]["turns"][3]["effect"] = "discovery"

    calls = targeted_model(reveal_body)
    assert module.main([*args, "--only-slot", "d0-3"]) == 0

    [(_, data)] = calls
    assert requested_slots(data) == ["d0-3"]
    expected = copy.deepcopy(prior_case)
    scene = expected["scenes"][discovery_index]
    scene["title"] = "d0-3 수정 1"
    scene["lines"][3][1] = reveal
    scene["lines"][-1][1] += " (수정 1)"
    scene["beats"] = [{"line": 3, "effect": "discovery", "label": "사건 발생"}]
    assert json.loads(out.read_text(encoding="utf-8")) == expected


def test_only_slot_is_mutually_exclusive_with_only(writer, capsys):
    module, _, _, _, args, out = writer

    with pytest.raises(SystemExit) as error:
        module.main([*args, "--only", "before-debate0", "--only-slot", "d0-4"])

    assert error.value.code == 2
    assert "--only-slot" in capsys.readouterr().err
    assert not out.exists()


def test_card_selection_matches_reveals_or_introduce():
    from culprit.compiler.write_scenes import select_slots

    slots = [
        {"id": "d0-0", "reveals": [], "introduce": ["card:공용 단서"]},
        {"id": "d0-1", "reveals": ["공용 단서"], "introduce": []},
        {"id": "d0-2", "reveals": [], "introduce": [], "known": ["card:공용 단서"]},
    ]
    assert select_slots(slots, ["card:공용 단서"]) == {"d0-0", "d0-1"}
    with pytest.raises(ValueError, match="card:미등록"):
        select_slots(slots, ["card:미등록"])


@pytest.mark.parametrize("selector", ["d9-0", "scene:99", "card:미등록"])
def test_only_slot_reports_unknown_selection(writer, prior_case, targeted_model, capsys, selector):
    module, _, _, _, args, out = writer
    calls = targeted_model()
    before = out.read_bytes()

    assert module.main([*args, "--only-slot", selector]) == 1

    assert selector in capsys.readouterr().err
    assert not calls
    assert out.read_bytes() == before


@pytest.mark.parametrize("existing", [{}, {"scenes": []}], ids=["missing-key", "empty-list"])
def test_only_slot_requires_existing_scenes(writer, capsys, existing):
    module, case, _, _, args, out = writer
    source = {key: value for key, value in case.items() if key != "scenes"}
    save_case(Path(args[0]), {**source, **existing})

    assert module.main([*args, "--only-slot", "d0-4"]) == 1

    assert "기존 장면" in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.parametrize("extra_args", [[], ["--dry-run"]])
def test_only_slot_requires_an_existing_scene_for_each_untouched_slot(
    writer, prior_case, targeted_model, capsys, extra_args,
):
    module, _, _, _, args, out = writer
    calls = targeted_model()
    before = out.read_bytes()
    incomplete = {**prior_case, "scenes": [scene for scene in prior_case["scenes"] if scene["slot"] != "d0-5"]}
    save_case(Path(args[0]), incomplete)

    assert module.main([*args, "--only-slot", "d0-4", *extra_args]) == 1

    error = capsys.readouterr().err
    assert "d0-5" in error and "기존 장면" in error
    assert not calls
    assert out.read_bytes() == before


def test_only_slot_can_restore_a_missing_selected_scene(writer, prior_case, targeted_model):
    module, _, _, _, args, out = writer
    calls = targeted_model()
    incomplete = {**prior_case, "scenes": [scene for scene in prior_case["scenes"] if scene["slot"] != "d0-4"]}
    save_case(Path(args[0]), incomplete)

    assert module.main([*args, "--only-slot", "d0-4"]) == 0

    assert [requested_slots(data) for _, data in calls] == [["d0-4"]]
    revised = json.loads(out.read_text(encoding="utf-8"))["scenes"]
    assert revised[4]["title"] == "d0-4 수정 1"
    assert revised[:4] + revised[5:] == incomplete["scenes"]


def test_only_slot_dry_run_prints_selected_prompt_without_writing(writer, prior_case, targeted_model, capsys):
    module, _, _, _, args, out = writer
    calls = targeted_model()
    capsys.readouterr()
    before = out.read_bytes()
    note = "침묵을 한 번 넣는다."

    assert module.main([*args, "--only-slot", "d0-4", "--note", note, "--dry-run"]) == 0

    log = capsys.readouterr().out
    assert log.count("=== before-debate") == 1
    data = payload(log)
    assert requested_slots(data) == ["d0-4"]
    assert data["editorial_note"] == note
    assert data["earlier"]["last_lines"] == prior_case["scenes"][3]["lines"][-6:]
    assert not calls
    assert out.read_bytes() == before
    assert not (out.parent / "state" / "compiler" / "case" / "slots").exists()


def test_selected_sections_follow_play_order_and_keep_full_section_checkpoints(writer, prior_case, targeted_model):
    module, _, _, _, args, out = writer
    calls = targeted_model()
    root = out.parent / "state" / "compiler" / "case"
    checkpoint_paths = [root / name / "section.json" for name in ("before-debate0", "before-debate1")]
    before = [path.read_bytes() for path in checkpoint_paths]

    assert module.main([*args, "--only-slot", "d1-0", "d0-5", "--only-slot", "scene:5"]) == 0

    assert [call_dir.parent.name for call_dir, _ in calls] == ["before-debate0", "before-debate1"]
    assert [requested_slots(data) for _, data in calls] == [["d0-5"], ["d1-0"]]
    revised = json.loads(out.read_text(encoding="utf-8"))
    earlier = calls[1][1]["earlier"]
    assert earlier["last_lines"] == revised["scenes"][5]["lines"][-6:]
    assert earlier["last_lines"] != prior_case["scenes"][5]["lines"][-6:]
    assert [path.read_bytes() for path in checkpoint_paths] == before


def test_selected_slots_in_one_section_are_written_together_in_play_order(writer, targeted_model):
    module, _, _, _, args, _ = writer
    calls = targeted_model()

    assert module.main([*args, "--only-slot", "d0-4", "d0-1"]) == 0

    [(_, data)] = calls
    assert requested_slots(data) == ["d0-1", "d0-4"]
    assert data["earlier"]["recent_titles"] == ["d0-0/1"]
    assert data["preserved_before"]["d0-4"]["recent_titles"] == ["d0-2/1", "d0-3/1"]


def test_only_slot_repair_rejects_an_unsolicited_scene(writer, prior_case, targeted_model):
    module, _, _, _, args, out = writer

    def alter(scenes, attempt, draft):
        if attempt == 1:
            scenes[0]["turns"][0]["speaker"] = ""
        elif attempt == 2:
            scenes.append(draft("d0-5", attempt))

    calls = targeted_model(alter)
    note = "목소리를 구분한다."

    assert module.main([*args, "--only-slot", "d0-4", "--note", note]) == 0

    assert all(requested_slots(data) == ["d0-4"] for _, data in calls)
    assert all(data["editorial_note"] == note for _, data in calls)
    assert "서술자" in str(calls[1][1]["repair"])
    revised = json.loads(out.read_text(encoding="utf-8"))
    assert revised["scenes"][5] == prior_case["scenes"][5]


def test_only_slot_repairs_a_missing_reveal_used_by_an_untouched_scene(writer, prior_case, targeted_model, capsys):
    module, _, _, _, args, out = writer
    existing = copy.deepcopy(prior_case)
    existing["scenes"][5]["line_refs"][1] = ["card:단서 가"]
    save_case(Path(args[0]), existing)

    def omit_reveal(scenes, attempt, draft):
        if attempt == 1:
            scenes[0]["reveals"] = []

    calls = targeted_model(omit_reveal)

    assert module.main([*args, "--only-slot", "d0-4"]) == 0

    assert [requested_slots(data) for _, data in calls] == [["d0-4"], ["d0-4"]]
    log = capsys.readouterr().out
    assert any("d0-5" in line and "참조 누설" in line for line in log.splitlines())
    revised = json.loads(out.read_text(encoding="utf-8"))
    assert revised["scenes"][4]["reveals"] == ["단서 가"]
    assert revised["scenes"][5] == existing["scenes"][5]


def test_only_slot_refuses_to_rewrite_an_invalid_untouched_scene(writer, prior_case, targeted_model, capsys):
    module, _, _, _, args, out = writer
    calls = targeted_model()
    before = out.read_bytes()
    invalid = copy.deepcopy(prior_case)
    invalid["scenes"][5]["lines"][0][0] = ""
    save_case(Path(args[0]), invalid)

    assert module.main([*args, "--only-slot", "d0-4"]) == 1

    error = capsys.readouterr().err
    assert "d0-5" in error and "선택하지 않은 장면" in error
    assert all(requested_slots(data) == ["d0-4"] for _, data in calls)
    assert out.read_bytes() == before


def test_v2_only_slot_preserves_investigation_metadata_and_trial(trial, tmp_path, monkeypatch):
    from culprit.compiler import write_scenes

    source = tmp_path / "case.json"
    out = tmp_path / "out.json"
    args = [str(source), "--v2", "--pack", str(PACK), "--out", str(out), "--model", "test-model"]
    monkeypatch.setenv("CULPRIT_HOME", str(tmp_path / "state"))
    save_case(source, trial)

    calls = []

    def fake(prompt, schema, call_dir, settings, heartbeat):
        data = payload(prompt)
        calls.append((call_dir, data))
        scenes = section_rows(data)
        if call_dir.parent.parent.name == "slots":
            scenes[0]["title"] += " 수정"
        return ModelResult({"scenes": scenes, "carryover": []}, {}, 0.2)

    monkeypatch.setattr(write_scenes, "run_model", fake)
    assert write_scenes.main(args) == 0
    original = json.loads(out.read_text(encoding="utf-8"))
    save_case(source, original)
    calls.clear()
    index = len(original["scenes"]) - 1
    slot_id = original["scenes"][index]["slot"]

    assert write_scenes.main([*args, "--only-slot", f"scene:{index}"]) == 0

    [(call_dir, data)] = calls
    assert call_dir.parts[-5:] == ("v2", write_scenes.case_key(original), "slots", "investigation-2", "1")
    assert requested_slots(data) == [slot_id]
    expected = copy.deepcopy(original)
    expected["scenes"][index]["title"] += " 수정"
    assert json.loads(out.read_text(encoding="utf-8")) == expected
