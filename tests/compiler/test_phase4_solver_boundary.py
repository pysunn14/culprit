import pytest

from culprit.story import lint

from culprit.compiler.phase4_logic import ASP_ERROR_PREFIX, Diagnostics, diagnose_compiled, normalize_to_card_ids
from .test_generate_pipeline import PACK, base_logic, logic, mixed_logic, pack


@pytest.fixture
def lint_calls(mixed_logic, monkeypatch):
    calls = []
    real_lint = lint.lint_story_slo

    def tracked_lint(case, **kwargs):
        calls.append(case)
        return real_lint(case, **kwargs)

    monkeypatch.setattr(lint, "lint_story_slo", tracked_lint)
    return calls


@pytest.mark.parametrize(("invalid", "detail"), [
    ("combo", "joint combo reuses link.claim and must not define claim"),
    ("chronicle", "after_scene is outside the planned case"),
    ("scenes", "the story needs a non-table scene"),
])
def test_model_validation_abort_is_unchecked(mixed_logic, lint_calls, invalid, detail):
    case = normalize_to_card_ids(mixed_logic)
    if invalid == "combo":
        case["debates"][2]["links"][0]["combo"]["claim"] = ":- not verified."
    elif invalid == "chronicle":
        case["chronicle"][0]["after_scene"] = 99
    else:
        case["scenes"] = []

    report = diagnose_compiled(case, PACK, strict_warn=True)

    assert lint_calls == []
    assert any(failure.startswith(ASP_ERROR_PREFIX) and detail in failure for failure in report.active)
    assert not report.solver_checked


def test_duplicate_word_is_reported_at_its_round(mixed_logic, lint_calls):
    case = normalize_to_card_ids(mixed_logic)
    first, second, *_ = case["debates"][1]["links"]
    word = first["word"]
    second.update(word=word, line=first["line"])

    report = diagnose_compiled(case, PACK, strict_warn=True)

    assert lint_calls == []
    assert report.tier == 1
    assert report.active == [f"debates[1]: duplicate word {word!r}"]
    assert not report.solver_checked


@pytest.mark.parametrize("contradiction", [False, True])
def test_completed_solver_check_is_recorded_with_or_without_lint(mixed_logic, lint_calls, contradiction):
    case = normalize_to_card_ids(mixed_logic)
    if contradiction:
        case["open"] += "\n:- first_piece."

    report = diagnose_compiled(case, PACK, strict_warn=True)

    assert report.solver_checked
    if contradiction:
        assert lint_calls == []
        assert "사건 전체가 모순" in report.failures
    else:
        assert len(lint_calls) == 1
        assert report.failures == []


def test_repair_score_prioritizes_completed_solver_check_over_failure_count():
    checked = Diagnostics([f"E012 {index}" for index in range(40)], solver_checked=True)
    unchecked = Diagnostics([f"schema output[{index}]: invalid" for index in range(4)])

    assert unchecked.score < checked.score
    assert checked.repair_score < unchecked.repair_score
