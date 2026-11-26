import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from culprit.compiler import generate_logic as synthesis
from culprit.compiler import phase4_logic
from .test_generate_pipeline import logic, mixed_logic
from .test_phase4_logic import PACK, base_logic, compile_patch, contracts, encode, pack, presentation_patch

FOLLOWUP = {"prompt": "목격자는 누구인가?", "options": [
    {"label": "첫 목격자", "person": None, "correct": True},
    {"label": "둘째 목격자", "person": None, "correct": False},
]}


@pytest.mark.parametrize("phrase", ["장부", r"[장\부]"])
def test_compile_lowers_one_marked_word_without_changing_the_case(contracts, phrase):
    _, _, case, schema, data, _ = contracts
    case["debates"][0]["links"][0].update(word=phrase, line=f"기록 [보관]: {phrase}와 {phrase}.\\")
    output = encode(case)
    original = copy.deepcopy(output)
    assert phase4_logic.schema_failures(output, schema) == []
    assert synthesis.decode_logic(output, data["debate_count"], scenario_emblems=data.get("scenario_emblems", ()), slo=True) == case
    assert output == original


def test_decode_logic_keeps_the_plain_debate_representation(contracts):
    _, _, case, _, data, _ = contracts
    output = {**encode(case), "debates": case["debates"]}
    assert synthesis.decode_logic(output, data["debate_count"], scenario_emblems=data.get("scenario_emblems", ()), slo=True) == case


@pytest.mark.parametrize("line", ["표시 없음", "[[]]", "[[ ]]", "[[단어]]와 [[또 하나]]", "[[중첩 [[단어]]]]"])
def test_compile_rejects_missing_empty_or_ambiguous_marks_at_the_link(contracts, line):
    _, _, case, schema, *_ = contracts
    output = encode(case)
    output["debates"][0]["links"][0]["line"] = line
    failure, = phase4_logic.schema_failures(output, schema)
    assert failure.startswith("schema output.debates[0].links[0].line:")


def test_plain_case_reports_the_bad_word_before_calling_the_verifier(contracts):
    _, _, case, *_ = contracts
    case["debates"][1]["links"][2]["word"] = "대사에 없는 단어"

    def unexpected(*args, **kwargs):
        pytest.fail("malformed dialogue reached the verifier")

    report = phase4_logic.diagnose_compiled(case, PACK, verify=unexpected)
    failure, = report.active
    assert failure.startswith("schema debates[1].links[2].word:")
    assert not report.solver_checked


@pytest.mark.parametrize("field", ["claim", "counter.asp", "combo.claim", "agree.combo.claim"])
def test_compile_rejects_ground_facts_in_queries(contracts, field):
    _, _, case, schema, *_ = contracts
    output = encode(case)
    index = 2 if field.startswith("agree.") else 0
    owner = output["debates"][index]["links"][0]
    path = field.split(".")
    for part in path[:-1]:
        if part == "combo":
            owner["combo"] = {"mode": "shift", "claim": ":- observed.", "prompt": None}
        owner = owner[part]
    owner[path[-1]] = "observed."
    failure, = phase4_logic.schema_failures(output, schema)
    assert failure.startswith(f"schema output.debates[{index}].links[0].{field}:")


def test_compile_roles_cannot_reference_nonexistent_briefing_index(contracts):
    _, _, case, schema, *_ = contracts
    output = encode(case)
    output["roles"][0]["id"] = "b4"
    failure, = phase4_logic.schema_failures(output, schema)
    assert failure.startswith("schema output.roles[0].id:")


def test_compile_prompts_include_v3_cross_field_checklists():
    for prompt in (phase4_logic.COMPILE_INSTRUCTIONS, synthesis.COMPILE_PATCH_INSTRUCTIONS):
        for fragment in ("[[", ":- not atom.", ":- atom.", "common=true, requires=[]", "dual_button_count"):
            assert fragment in prompt
    for prompt in (phase4_logic.COMPILE_INSTRUCTIONS, synthesis.T4_PATCH_INSTRUCTIONS):
        assert "일대일" in prompt


@pytest.mark.parametrize("prompt", [phase4_logic.COMPILE_INSTRUCTIONS, synthesis.COMPILE_PATCH_INSTRUCTIONS])
def test_compile_prompts_describe_ascii_asp_and_bare_atom_notation(prompt):
    for fragment in ("ASCII", "t2110", "21:10", "establishes", "마침표", "exposes", "requires", "holds", "truth",
                     "agree_card", "expect=block", "agree.expect=agree", "정확히 하나", "word", "line"):
        assert fragment in prompt


@pytest.mark.parametrize(("round_index", "link_index", "branch_index"), [
    (1, 0, 0), (0, 0, 1), (2, 0, 2), (0, 1, 3),
])
def test_each_compile_link_matches_exactly_one_strict_branch(contracts, round_index, link_index, branch_index):
    _, legacy, _ = synthesis.logic_contract(PACK)
    old_fields = legacy["properties"]["debates"]["items"]["properties"]["links"]["items"]["properties"]
    _, _, case, schema, *_ = contracts
    link = encode(case)["debates"][round_index]["links"][link_index]
    branches = schema["properties"]["debates"]["items"]["properties"]["links"]["items"]["anyOf"]
    assert len(branches) == 4
    for branch in branches:
        props = branch["properties"]
        assert branch["required"] == list(props)
        assert branch["additionalProperties"] is False
        assert set(props) == (set(old_fields) - {"word"}) | {
            "establishes", "combo", "followup", "agree", "zero_evidence", "zero_evidence_mode",
        }
        for key in ("speaker", "form", "why_blocked", "break_note"):
            assert props[key] == old_fields[key]
    assert [i for i, branch in enumerate(branches) if not phase4_logic.schema_failures(link, branch)] == [branch_index]


@pytest.mark.parametrize(("round_index", "link_index", "changes", "fields"), [
    (0, 0, {"agree.expect": "agree"}, ["agree.expect"]),
    (1, 0, {"followup": None}, ["followup"]),
    (0, 0, {"block": "lack"}, ["block"]),
    (2, 0, {"combo": {"mode": "joint", "claim": None, "prompt": None}}, ["combo"]),
    (0, 2, {"followup": FOLLOWUP}, ["followup"]),
    (0, 1, {"followup": FOLLOWUP}, ["followup"]),
    (2, 0, {"line": False, "counter.type": "fixture", "agree.holds": []}, ["line", "counter.type", "agree.holds"]),
    (0, 1, {"line": False, "counter.text": "잘못된 문구"}, ["line", "counter.text"]),
])
def test_compile_link_reports_field_errors_for_the_matching_discriminators(
    contracts, round_index, link_index, changes, fields,
):
    _, _, case, schema, *_ = contracts
    output = encode(case)
    link = output["debates"][round_index]["links"][link_index]
    for field, value in changes.items():
        owner, _, child = field.partition(".")
        if child:
            link[owner][child] = value
        else:
            link[owner] = value
    prefix = f"schema output.debates[{round_index}].links[{link_index}]."
    assert [failure.partition(": ")[0] for failure in phase4_logic.schema_failures(output, schema)] == [
        f"{prefix}{field}" for field in fields
    ]


@pytest.mark.parametrize("path", [
    ("core",), ("open",), ("rules", 0, "asp"), ("readings", 0, "asp"), ("cards", 0, "asp"),
    ("debates", 0, "links", 0, "claim"), ("debates", 0, "links", 0, "counter", "asp"),
    ("debates", 0, "links", 0, "combo", "claim"), ("debates", 2, "links", 0, "agree", "combo", "claim"),
])
def test_compile_accepts_multiline_ascii_and_rejects_unicode_in_every_asp_block(contracts, path):
    _, _, case, schema, *_ = contracts
    output = encode(case)
    output["debates"][0]["links"][0]["combo"].update(mode="shift", claim=":- fact.", prompt="기록 확인")
    output["debates"][2]["links"][0]["agree"]["combo"] = {
        "mode": "shift", "claim": ":- fact.", "prompt": "기록 확인",
    }
    owner = output
    for key in path[:-1]:
        owner = owner[key]
    at = "output" + "".join(f"[{key}]" if isinstance(key, int) else f".{key}" for key in path)
    owner[path[-1]] = ":- not time(t2110),\r\n  open(ledger).\n" if len(path) > 3 else "time(t2110).\r\n"
    assert phase4_logic.schema_failures(output, schema) == []
    for value in ("fact. % 한글 주석", "fact.\x00", "\tfact.", 'fact(“quoted”).'):
        owner[path[-1]] = value
        failure, = phase4_logic.schema_failures(output, schema)
        assert failure.startswith(f"schema {at}:")


@pytest.mark.parametrize("on_link", [False, True])
def test_compile_establishes_requires_a_single_ascii_line_with_a_final_dot(contracts, on_link):
    _, _, case, schema, *_ = contracts
    output = encode(case)
    output["open"] = ""
    owner = output["debates"][0]
    path = "output.debates[0]"
    if on_link:
        owner = owner["links"][0]
        path += ".links[0]"
    owner["establishes"] = [" :- culprit(person). \t"]
    assert phase4_logic.schema_failures(output, schema) == []
    for value in ("fact", ".", "fact.\n", "fact.\r", "fact.\nnext.", "\tfact.", 'fact("한글").', "fact.\u2028"):
        owner["establishes"] = [value]
        failure, = phase4_logic.schema_failures(output, schema)
        assert failure.startswith(f"schema {path}.establishes[0]:")


def test_compile_patch_inherits_asp_field_requirements(contracts):
    _, _, case, compile_schema, *_ = contracts
    patch_schema = synthesis.compile_patch_schema(compile_schema)
    t4_schema = synthesis.t4_patch_schema(compile_schema)
    reading = {"id": "optional", "asp": ":- extra.\n"}
    debate = encode(case)["debates"][0]
    patch = compile_patch(open="", readings_upsert=[reading], debates_replace=[{"index": 0, "debate": debate}])
    t4 = presentation_patch(readings=[reading])
    assert phase4_logic.schema_failures(patch, patch_schema) == []
    assert phase4_logic.schema_failures(t4, t4_schema) == []
    debate["links"][0]["agree"]["expect"] = "agree"
    reading["asp"] += "% 한글 주석"
    assert [failure.partition(": ")[0] for failure in phase4_logic.schema_failures(patch, patch_schema)] == [
        "schema output.readings_upsert[0].asp", "schema output.debates_replace[0].debate.links[0].agree.expect",
    ]
    assert phase4_logic.schema_failures(t4, t4_schema) == []


@pytest.mark.parametrize("trigger", ["check_compile", "verify", "wrapped_verify", "unknown_source"])
def test_compiled_asp_byte_decoding_diagnostics_include_the_field(contracts, monkeypatch, trigger):
    _, _, case, _, *_ = contracts
    error = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
    path = "cards['c1'].asp"
    case["cards"]["c1"]["asp"] = "bad(한)."

    def fail(*args, **kwargs):
        raise error

    def parse(source, *args, **kwargs):
        if source == "bad(한)." and trigger != "unknown_source":
            fail()

    def wrapped(*args, **kwargs):
        return [f"사건 형식 또는 ASP 오류: {error}", "other report"]

    monkeypatch.setattr(phase4_logic.ast, "parse_string", parse)
    monkeypatch.setattr(phase4_logic, "check_compile", fail if trigger == "check_compile" else lambda *a, **kw: [])
    report = phase4_logic.diagnose_compiled(case, PACK, verify=wrapped if trigger == "wrapped_verify" else fail)
    if trigger == "unknown_source":
        path = "output"
    assert report.active[0].startswith(f"schema {path}: ASP 구문 오류")
    assert "Clingo" in report.active[0] and "codec" not in report.active[0]
    if trigger == "wrapped_verify":
        assert report.failures[1:] == ["other report"]


@pytest.mark.parametrize("in_combo", [False, True])
def test_compiled_malformed_unicode_agreement_claim_does_not_abort(mixed_logic, in_combo):
    case = phase4_logic.normalize_to_card_ids(mixed_logic)
    link = case["debates"][0]["links"][0]
    if in_combo:
        link["agree"]["combo"] = {"mode": "shift", "claim": ":- not bad(한).", "prompt": None}
    else:
        link["agree"]["holds"] = []
        link["claim"] = ":- not bad(한)."
    result = subprocess.run(
        [sys.executable, "-c", """
import json
import sys
from culprit.compiler.phase4_logic import diagnose_compiled

print(json.dumps(diagnose_compiled(json.load(sys.stdin), sys.argv[1]).active))
""", str(PACK)], cwd=Path(synthesis.__file__).parent, input=json.dumps(case),
        text=True, errors="replace", capture_output=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    failure, = json.loads(result.stdout)
    field = "agree.combo.claim" if in_combo else "claim"
    assert failure.startswith(f"schema debates[0].links[0].{field}: ASP 구문 오류")


def test_compiled_malformed_unicode_bare_atom_reports_the_agreement_holds_path(mixed_logic):
    case = phase4_logic.normalize_to_card_ids(mixed_logic)
    case["debates"][0]["links"][0]["agree"]["holds"] = ["bad(한)"]
    report = phase4_logic.diagnose_compiled(case, PACK)
    failure, = report.active
    assert failure.startswith("schema debates[0].links[0].agree.holds[0]: ASP 구문 오류")
    assert "Clingo" in failure and "codec" not in failure


def test_compile_rejects_a_unicode_comment_that_the_solver_accepts(mixed_logic):
    case = phase4_logic.normalize_to_card_ids(mixed_logic)
    case["core"] += "\n% 한글 주석\n"
    assert phase4_logic.diagnose_compiled(case, PACK, strict_warn=True).failures == []
    _, legacy, context = synthesis.logic_contract(PACK)
    _, schema, _ = synthesis.compile_contract(legacy, context)
    failure, = phase4_logic.schema_failures(encode(case), schema)
    assert failure.startswith("schema output.core:")
