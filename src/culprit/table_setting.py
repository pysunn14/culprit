"""Fixed pack dialogue and dynamic trial settings for the Story opening."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from .line import Line
from .types import TrialConfig

if TYPE_CHECKING:
    from .pack import Pack

FILE = "table_setting.json"
PLACEHOLDER = re.compile(r"\{([a-z_]+)(?::([1-9]))?\}")
PLACEHOLDERS = ("budget", "penalty", "game")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


Lines = list[Line]


class TableScript(_Strict):
    """``table_setting.json``: the lines a pack fixes for the table setting of every case."""

    host: str  # who runs the table: reads the cards out and tells how the game is played
    # The installed packs also have fixed scripts with the original field name.
    player: str = Field(validation_alias=AliasChoices("player", "detective"))
    welcome: Lines = Field(min_length=1)  # the host gathers the table and names the game, before the board unfolds
    board: Lines | None = Field(default=None, min_length=1)
    roles_intro: Lines | None = Field(default=None, min_length=1)
    roles: Lines | None = Field(default=None, min_length=1)
    win: Lines = Field(min_length=1)  # how the game is won, and what a wrong answer costs
    win_no_penalty: Lines | None = Field(default=None, min_length=1)
    start: Lines | None = Field(default=None, min_length=1)


def _steps(script: TableScript, *, include_start: bool = True) -> list[tuple[str, Lines]]:
    """Every list of fixed lines with where it stands, as the checks name it."""
    kinds = ("welcome", "board", "roles_intro", "roles", "win", "win_no_penalty")
    if include_start:
        kinds += ("start",)
    return [(kind, lines) for kind in kinds if (lines := getattr(script, kind)) is not None]


def script_problems(script: TableScript, pack: Pack) -> list[str]:
    """What is wrong with a pack's fixed lines on their own; a case is held to them by ``table_binding_problems``."""
    cast = {p.id for p in pack.people if p.role.value == "cast"}
    out = []
    for role in ("host", "player"):
        if getattr(script, role) not in cast:
            out.append(f"the {role} '{getattr(script, role)}' is not a cast member of the pack")
    if script.host == script.player:
        out.append("the host is a suspect who keeps their role to themselves, so never the player")
    for where, lines in _steps(script):
        for line in lines:
            out += [f"{where}: {problem}" for problem in _line_problems(line, script, cast)]
    if script.welcome[0].speaker != script.host:
        out.append("welcome: the host welcomes the table first")
    if script.roles_intro is not None and script.roles_intro[0].speaker != script.host:
        out.append("roles_intro: the host announces the role draw")
    if script.start is not None and script.start[0].speaker != script.host:
        out.append("start: the host starts the play")
    if not any("{game}" in line.text for line in script.welcome):
        out.append("welcome: name the game the table plays, as 『{game}』")
    said = " ".join(line.text for line in script.win)
    for wanted in ("{budget}", "{penalty:1}"):
        if wanted not in said:
            out.append(f"win: tell the trial's time and what a wrong answer costs, as {wanted}")
    if script.win_no_penalty is not None:
        said = " ".join(line.text for line in script.win_no_penalty)
        if "{budget}" not in said:
            out.append("win_no_penalty: tell the trial's time as {budget}")
        if "{penalty:" in said:
            out.append("win_no_penalty: do not use a {penalty:N} placeholder")
    return out


def _line_problems(line: Line, script: TableScript, cast: set[str]) -> list[str]:
    out = []
    if line.speaker not in cast:
        out.append(f"'{line.speaker}' is not a cast member of the pack")
    if line.inner and line.speaker != script.player:
        out.append(f"'{line.text}' is a thought, which only the player {script.player} has")
    for match in PLACEHOLDER.finditer(line.text):
        name, number = match.groups()
        if name not in PLACEHOLDERS or (name == "penalty") != bool(number):
            out.append(f"unknown placeholder {match.group(0)}; write {{budget}}, {{penalty:N}} or {{game}}")
    rest = PLACEHOLDER.sub("", line.text)
    if re.search(r"\d", rest):
        out.append(f"'{line.text}' writes a number out; a length of time is the engine's, as {{budget}} or "
                   "{penalty:N}, and a clock time is the case's")
    rest = rest.replace("『』", "")
    if "「" in rest or "」" in rest:
        out.append(f"'{line.text}' quotes something; a fixed line quotes nothing of a case, only the game's title "
                   "as 『{game}』")
    return out


def table_binding_problems(
    player: str, seated: set[str], pack: Pack, *, trial: TrialConfig | None = None, include_start: bool = False,
) -> list[str]:
    script = pack.table_setting
    out = []
    if script.player != player:
        out.append(f"the pack's table-setting lines are written for the player {script.player}, and the "
                   f"case's player is {player}")
    if script.host not in seated:
        out.append(f"the host {script.host} sits at the table as a suspect")
    win = _win_lines(script, trial)
    strangers = sorted({line.speaker for kind, lines in _steps(script, include_start=include_start)
                        if kind not in ("win", "win_no_penalty") or lines is win
                        for line in lines} - seated)
    if strangers:
        out.append(f"the pack's table-setting lines are said by {strangers}, who do not play in this case")
    return out


def _win_lines(script: TableScript, trial: TrialConfig | None) -> Lines:
    if trial is not None and trial.penalty_s == 0 and script.win_no_penalty is not None:
        return script.win_no_penalty
    return script.win


def seconds_text(seconds: int) -> str:
    """A length of time as the table says it: "30초", "1분", "1분 30초", "1시간 5분"."""
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return " ".join(f"{n}{unit}" for n, unit in ((hours, "시간"), (minutes, "분"), (secs, "초")) if n) or "0초"


def _fill(text: str, trial: TrialConfig, pack: Pack) -> str:
    def value(match: re.Match) -> str:
        name, number = match.groups()
        if name == "penalty":
            return seconds_text(trial.cost_s(int(number)))
        return {"budget": seconds_text(trial.time_budget_s), "game": pack.game_title()}[name]

    return PLACEHOLDER.sub(value, text)


def _said(lines: Lines, trial: TrialConfig, pack: Pack) -> list[dict]:
    return [line.model_copy(update={"text": _fill(line.text, trial, pack)}).model_dump() for line in lines]


def opening_table(pack: Pack, trial: TrialConfig, steps: list[dict], *, start: Lines | None = None) -> dict:
    script = pack.table_setting
    opening = [{"kind": "welcome", "lines": _said(script.welcome, trial, pack)}]
    defaults = {"board": script.board, "roles": script.roles}
    for step in steps:
        kind = step["kind"]
        if not step["lines"] and (lines := defaults.get(kind)) is not None:
            step = {**step, "lines": _said(lines, trial, pack)}
        if kind == "roles" and not step.get("before") and script.roles_intro is not None:
            step = {**step, "before": _said(script.roles_intro, trial, pack)}
        opening.append(step)
    opening.append({"kind": "win", "lines": _said(_win_lines(script, trial), trial, pack)})
    if start is not None:
        opening.append({"kind": "start", "lines": _said(start, trial, pack)})
    return {"steps": opening}
