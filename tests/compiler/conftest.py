import pytest

from culprit import llm



@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("unexpected model call")

    monkeypatch.setattr(llm, "run_model", unexpected)


@pytest.fixture
def case():
    return {
        "title": "표본",
        "player": "탐정",
        "briefing": ["경위"],
        "cards": {},
        "debates": [
            {"speaker": "손님", "links": [{"word": "첫 고리"}]},
            {"speaker": "진행", "links": [{"word": "뒤 고리"}]},
        ],
        "truth": ["answer"],
        "scenes": [],
    }


@pytest.fixture
def cast():
    return ["탐정", "진행", "손님"]
