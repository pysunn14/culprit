import pytest

from culprit.pack import load_pack
from culprit.story import Game, StoryCase, lint_story_slo
from culprit.types import Status

from conftest import SAMPLE_PACK_DIR
from test_story import act, advance_to, pick
from test_story_polish_web import run_web
from test_story_slo import _phase2_full_case_data


def _card_case_data(*, title_refs=False):
    data = _phase2_full_case_data()
    keys = {title: f"c{index}" for index, title in enumerate(data["cards"], start=1)}
    data["cards"] = {keys[title]: dict(card, title=title) for title, card in data["cards"].items()}
    refs = {title: title for title in keys} if title_refs else keys
    for scene in data["scenes"]:
        scene["reveals"] = [refs[title] for title in scene["reveals"]]
    first_card = refs["출입 기록"]
    data["chronicle"] = [
        {"time": "자정", "summary": "기록을 확인했다.", "source": "card", "after_card": first_card},
    ]
    data["scenes"][2]["line_refs"] = [[f"card:{first_card}"], []]
    combo = data["debates"][0]["links"][0]["combo"]
    combo["shift_by_card"] = {refs[title]: lines for title, lines in combo["shift_by_card"].items()}
    return data


@pytest.mark.parametrize("title_refs", [False, True], ids=["canonical", "display-title-aliases"])
def test_card_keys_drive_a_full_case_independently_of_display_titles(title_refs):
    data = _card_case_data(title_refs=title_refs)
    scene = data["scenes"][1]
    role = f"card:{data['chronicle'][0]['after_card']}"
    scene["exposes_by_role"] = {role: scene.pop("exposes")}
    case = StoryCase.model_validate(data)
    assert lint_story_slo(data) == lint_story_slo(case) == []
    assert case.scenes[2].reveals == ["c1"]
    assert case.chronicle[0].after_card == "c1"
    combo = case.debates[0].links[0].combo
    assert list(combo.shift_by_card) == ["c1", "c2"]

    if not title_refs:
        data["cards"]["c1"]["title"] = "손잡이 기록"
        case = StoryCase.model_validate(data)
        assert case.resolve_card_id("출입 기록") is None
        assert lint_story_slo(data) == lint_story_slo(case) == []
    title = case.card_title(card_key="c1")
    assert case.resolve_card_id(title) == case.resolve_card_id("c1") == "c1"

    game = Game(case, load_pack(SAMPLE_PACK_DIR))
    board = advance_to(game, "piles")
    assert board["chronicle"] == []
    first_scene = act(game, "investigate", pile="scene-2")["state"]
    assert first_scene["line"]["card"] == "card-0"
    assert first_scene["card_cues"]["card-0"]["name"] == title
    assert first_scene["evidence"] == first_scene["chronicle"] == []

    collected = act(game, "advance_lines", count=len(first_scene["line_run"]))["state"]
    assert collected["cards"] == collected["revealed"] == [{"name": title, "text": case.cards["c1"].text}]
    assert collected["new_evidence"] == collected["evidence"] == [first_scene["card_cues"]["card-0"]]
    assert [entry["summary"] for entry in collected["chronicle"]] == ["기록을 확인했다."]

    advance_to(game, "choosing")
    assert pick(game, "식칼")["result"] == "break"
    advance_to(game, "choosing")
    shifted = pick(game, "식칼", "c1" if title_refs else title)
    assert shifted["result"] == "combo_shift"
    assert shifted["state"]["combo_card"] == title
    assert [line["text"] for line in shifted["state"]["line_run"]] == [
        f"{title}을 봐.", combo.shift_by_card["c1"][0][1],
    ]
    advance_to(game, "choosing")
    assert pick(game, "식칼", case.card_title("c2") if title_refs else "c2")["result"] == "correct"

    advance_to(game, "choosing", debate=1)
    assert pick(game, "현관")["result"] == "break"
    advance_to(game, "choosing", debate=1)
    assert pick(game, "현관", "c3")["result"] == "combo_shift"
    advance_to(game, "choosing", debate=1)
    assert pick(game, "현관", case.card_title("c4"))["result"] == "correct"
    advance_to(game, "choosing", debate=1)
    assert act(game, "followup", option=1)["result"] == "correct"
    assert advance_to(game, "finished", debate=1)["status"] == Status.WON


def test_legacy_card_names_and_serialization_are_preserved_without_titles():
    data = _phase2_full_case_data()
    original = StoryCase.model_validate(data)
    data["cards"]["출입 기록"]["title"] = None
    case = StoryCase.model_validate(data)
    assert case.card_title("출입 기록") == case.resolve_card_id("출입 기록") == "출입 기록"
    assert case.model_dump_json() == original.model_dump_json()
    assert "title" not in case.model_dump()["cards"]["출입 기록"]


def test_canonical_key_takes_precedence_when_another_cards_title_matches_it():
    data = _card_case_data()
    data["cards"]["c1"]["title"] = "c2"
    case = StoryCase.model_validate(data)
    assert case.resolve_card_id("c2") == "c2"
    game = Game(case, load_pack(SAMPLE_PACK_DIR))
    choosing = advance_to(game, "choosing")
    first = next(entry for entry in choosing["evidence"] if entry["name"] == "c2")
    assert first["card_key"] == "c1"
    assert pick(game, "식칼")["result"] == "break"
    advance_to(game, "choosing")
    assert pick(game, "식칼", first["card_key"])["result"] == "combo_shift"
    advance_to(game, "choosing")
    assert pick(game, "식칼", "c2")["result"] == "correct"


def test_story_view_sends_the_card_key_only_when_the_server_provides_it():
    run_web(r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const state = { selected_word: "word", selected_mode: "refute", combo_card: null, evidence: [
  { name: "c2", card_key: "c1" }, { name: "display title" },
] };
const submitted = [];
const context = vm.createContext({
  state, addEventListener() {}, showPortrait() {},
  renderChoices(cards, pick) { cards.forEach((card) => pick(card)); },
  confirmAction(_kind, _title, action) { submitted.push(action.card); },
});
vm.runInContext(fs.readFileSync("story.js", "utf8"), context);
context.chooseStory(0);
assert.deepEqual(submitted, ["c1", "display title"]);
""")


@pytest.mark.parametrize("where", ["scene-exposures", "case-exposures", "scene-roles", "case-roles"])
def test_card_role_placements_use_the_same_title_aliases_in_lint(where):
    data = _card_case_data(title_refs=True)
    rain = data["scenes"][1].pop("exposes")
    assert any(error.code == "E003" for error in lint_story_slo(data))
    target = data["scenes"][1] if where.startswith("scene") else data
    alias = "card:출입 기록"
    if where.endswith("exposures"):
        target["exposes_by_role"] = {alias: rain}
    else:
        target["roles"] = [{"role": alias, "exposes": rain}]
    assert lint_story_slo(data) == lint_story_slo(StoryCase.model_validate(data)) == []


@pytest.mark.parametrize(("mutation", "message"), [
    (lambda data: data["cards"]["c2"].update(title="출입 기록"), "card display names must be unique"),
    (lambda data: data["cards"]["c2"].update(title="  "), "title"),
    (lambda data: data["scenes"][2].update(reveals=["missing"]), "reveals unknown cards"),
    (lambda data: data["scenes"][2].update(reveals=["c1", "출입 기록"]), "reveals a card more than once"),
    (lambda data: data["chronicle"][0].update(after_card="missing"), "after_card refers to an unknown card"),
    (lambda data: data["debates"][0]["links"][0]["combo"]["shift_by_card"].update(missing=[]), "shift_by_card refers to unknown cards"),
    (lambda data: data["debates"][0]["links"][0]["combo"]["shift_by_card"].update({"출입 기록": []}), "shift_by_card.*more than once"),
])
def test_card_reference_validation_rejects_unknown_and_duplicate_aliases(mutation, message):
    data = _card_case_data()
    mutation(data)
    with pytest.raises(ValueError, match=message):
        StoryCase.model_validate(data)


def test_raw_lint_checks_chronicle_and_combo_card_references():
    data = _card_case_data()
    data["chronicle"][0]["after_card"] = "missing"
    shifts = data["debates"][0]["links"][0]["combo"]["shift_by_card"]
    shifts.update({"출입 기록": [], "missing": []})
    assert [(error.code, error.location, error.message) for error in lint_story_slo(data)] == [
        ("E000", "chronicle[0].after_card", "after_card refers to an unknown card 'missing'"),
        ("E000", "debates[0].식칼.combo.shift_by_card", "combo shift_by_card refers to unknown cards: ['missing']"),
        ("E000", "debates[0].식칼.combo.shift_by_card", "combo shift_by_card refers to a card more than once"),
    ]
