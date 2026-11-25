"""A line of dialogue: who says it and what, and how the view draws it.

Both the dialogue the writer generates for a case (``narration.py``) and the lines a pack fixes for every case of
the game (``table_setting.py``) are made of it, so the view gets one shape of line wherever it comes from.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, model_serializer

# The view draws a relay word by word, each a few letters (web/talk.js RELAY_MAX_LETTERS), punctuation and
# spaces aside.
RELAY_MAX_LETTERS = 8


class Line(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    speaker: str  # cast member id or "narrator"
    text: str
    # The player thinking, not saying: nobody at the table hears it. The view draws it without a name tag, in
    # brackets and a dimmer colour.
    inner: bool = False
    # One short exclaimed word in a run of them passed between people in quick turns ("하얀……!", "페인트……!"),
    # which the view gathers on one screen.
    relay: bool = False

    @model_serializer(mode="wrap")
    def _marks_only_when_set(self, handler):
        # A plain line keeps the shape {speaker, text}; a mark shows only where it is set. Without `relay` the view
        # tells a relay by its look (two or more short exclaimed lines in a row by different people), and the
        # writing guide has the writer mark exactly those, so leaving an unset mark out draws the same. The
        # principles a talk line says (``TalkLine.rules``) are kept the same way: most lines say none.
        data = handler(self)
        for mark in ("inner", "relay", "rules"):
            if not data.get(mark):
                data.pop(mark, None)
        return data
