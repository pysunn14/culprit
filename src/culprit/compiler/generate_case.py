"""사건 논리, 재판 대사, 수사 장면을 차례로 작성하고 검증한다."""

import argparse
import sys
from pathlib import Path

from culprit import llm
from culprit.pack import load_pack
from culprit.story.case import StoryCase
from culprit.story.game import Game
from culprit.story.judge import card_agrees, card_breaks, combo_first_hit, combo_second_hit
from culprit.types import Status

from . import generate_logic
from . import write_scenes
from . import write_trial
from .case_v2_checks import canonicalize_combo_card_keys
from .pipeline_support import (
    check_case, effort_argument, exit_failure, model_arguments, preview, require_pass, run_directory, settings_for,
    summarize_run_stats,
)
from .scene_check import check_scenes
from .scene_prompt import scene_instructions
from .skeleton import load_shape, read_json

STAGES = ("logic", "trial", "scenes")


def trial_move(case, state, proven, *, held=None, combo_card=None):
    debate = case.debates[state["debate_index"]]
    solutions = [(link, link, "refute") for link in debate.links if link.expect == "break"]
    solutions.extend((link, link.agree, "agree") for link in debate.links
                     if link.agree is not None and link.agree.expect == "agree")
    if len(solutions) != 1:
        raise ValueError(f"토론 {state['debate_index']}: 정답 행동 하나 필요 (현재 {len(solutions)}개)")
    link, action, mode = solutions[0]
    if state["followup"] is not None:
        followup = link.followup or debate.followup
        if followup is None:
            raise ValueError(f"{link.word!r}: 후속 질문이 설계도에 없음")
        correct = next(index for index, option in enumerate(followup.options) if option.correct)
        return {"type": "followup", "option": correct}, "correct"

    move = {"type": "pick", "word": link.word, "mode": mode, "card": None}
    if state["selected_word"] is None:
        expected = "agree" if mode == "agree" else "break"
        return move, f"zero_{expected}" if action.zero_evidence else expected

    if held is None:
        keys = (card["id"] if card.get("id") in case.cards else case.resolve_card_id(card["name"])
                for card in state["cards"])
        held = [key for key in keys if key is not None]
    if combo_card is None and state["combo_card"] is not None:
        combo_card = case.resolve_card_id(state["combo_card"])
    expected = "agree_correct" if mode == "agree" else "correct"
    if combo_card is not None:
        answers = (card for card in held if combo_second_hit(case, link, combo_card, card, proven, mode=mode))
    elif action.combo is not None:
        answers = (card for card in held if combo_first_hit(case, link, card, held, proven, mode=mode))
        expected = "combo_shift"
    else:
        judge_card = card_agrees if mode == "agree" else card_breaks
        answers = (card for card in held if judge_card(case, link, card, proven))
    if (card := next(answers, None)) is None:
        raise ValueError(f"{link.word!r}: 소지 카드에 정답이 없음")
    return {**move, "card": card}, expected


def playthrough(case, pack):
    game = Game(case, pack, clock=lambda: 0)
    state = game.snapshot()
    action_limit = 16 + 4 * len(case.scenes) + 12 * len(case.debates)
    for _ in range(action_limit):
        if state["finished"]:
            break
        step = state["step"]
        if step == "table":
            move, expected = {"type": "begin_story"}, "started"
        elif step == "piles":
            pile = next((pile["id"] for pile in state["piles"] if pile["available"]), None)
            if pile is None:
                move, expected = {"type": "begin_trial"}, "started"
            else:
                move, expected = {"type": "investigate", "pile": pile}, "scene"
        elif state["can_next"]:
            count = len(state["line_run"])
            if count:
                move, expected = {"type": "advance_lines", "count": count}, "advanced"
            else:
                move, expected = {"type": "next"}, "next"
        elif step == "choosing":
            move, expected = trial_move(case, state, game.proven, held=game.cards, combo_card=game.combo_card)
        else:
            raise ValueError(f"진행할 수 없는 게임 상태 {step!r}")
        reply = game.act({**move, "version": state["version"]})
        if reply["result"] != expected or reply["penalty_ms"]:
            raise ValueError(f"토론 {state['debate_index']} {move}: 예상 판정 {expected!r}, 실제 {reply['result']!r}")
        state = reply["state"]
    if (state["status"] is not Status.WON or state["remaining_ms"] != state["budget_ms"]
            or len(game.solved_debates) != len(case.debates)):
        raise ValueError(f"모든 토론을 풀고 승리해야 함 (마지막 상태 {state['step']!r}, 토론 {state['debate_index']})")
    return state


def chronicle_failures(case):
    def normalized(text):
        return " ".join(text.split()).rstrip(".!?。")

    card_texts = {normalized(card.text) for card in case.cards.values()}
    failures = []
    for index, entry in enumerate(case.chronicle):
        if "".join(entry.time.split()) == "수사중":
            failures.append(f"chronicle[{index}].time: 수사 중 대신 사건이 벌어진 시각 필요")
        if normalized(entry.summary) in card_texts:
            failures.append(f"chronicle[{index}].summary: 카드를 옮겨 적는 대신 시각에 해당하는 경위를 요약해야 함")
    return failures


def validate_final(case, slots, shape, voices, pack_dir, *, slo=False, strict_warn=False,
                   require_zero_evidence=False, require_agree=False):
    require_pass("최종 사건 검사", check_case(case, stage="full", v2=True, pack_dir=pack_dir,
                                          slo=slo, strict_warn=strict_warn))
    if require_zero_evidence or require_agree:
        require_pass("최종 정답 행동 검사", generate_logic.action_requirement_failures(
            case, require_zero_evidence=require_zero_evidence, require_agree=require_agree,
        ))
    cast = [person["short_name"] for person in voices["people"]]
    findings = check_scenes(case, slots, shape, cast, host=voices["host"], v2=True, pack_dir=pack_dir)
    require_pass("최종 장면 검사", list(map(str, findings)))
    story = StoryCase.model_validate(case)
    pack = load_pack(pack_dir)
    story.validate_pack(pack)
    if slo:
        require_pass("최종 경위 검사", chronicle_failures(story))
    try:
        playthrough(story, pack)
    except ValueError as error:
        raise ValueError(f"최종 플레이 검사 | {error}") from error


def stage_options(args):
    return {"slo": args.slo, "strict_warn": args.strict_warn}


def action_requirements(args):
    return {"require_zero_evidence": args.require_zero_evidence, "require_agree": args.require_agree}


def efforts(args):
    return {"logic_effort": args.logic_effort, "dialogue_effort": args.dialogue_effort}


def validate_source(case, args, start):
    if case is None:
        return
    stage = "logic" if start == "logic" else "full"
    failures = check_case(case, stage=stage, v2=True, pack_dir=args.pack, **stage_options(args))
    if any(action_requirements(args).values()):
        failures.extend(generate_logic.action_requirement_failures(case, **action_requirements(args)))
    require_pass(f"{start} 입력", failures)


def preview_pipeline(args, source, start):
    validate_source(source, args, start)
    if start == "logic" and source is None:
        generate_logic.generate_logic(args.pack, args.debates, args.theme, dry_run=True,
                                      **stage_options(args), **action_requirements(args), **efforts(args))
    if start != "trial" and args.stop_after != "logic":
        write_trial.write_trial(source, args.pack, dry_run=True, **stage_options(args), **action_requirements(args))
    if args.stop_after == "scenes":
        if source is None:
            preview("scenes", scene_instructions(load_shape(v2=True, pack_dir=args.pack), premise_reveals=args.slo)
                    + "\n앞 단계의 사건에서 intro-discovery와 investigation-1, investigation-2의 슬롯을 배정합니다.",
                    write_scenes.SECTION_SCHEMA)
        else:
            shape, voices, slots = write_scenes.prepare_v2(source, args.pack)
            sections = write_scenes.split_sections(slots, shape, len(source["debates"]))
            write_scenes.dry_run(source, sections, set(sections), shape, voices, args.out.parent)


def run_pipeline(args, source, start, root):
    validate_source(source, args, start)
    needs_dialogue = args.stop_after == "scenes" or start == "logic" and args.stop_after == "trial"
    dialogue_settings = settings_for(args, effort=args.dialogue_effort) if needs_dialogue else None
    case = canonicalize_combo_card_keys(source) if source is not None else None
    if start == "logic":
        if case is None:
            logic_settings = settings_for(args, effort=args.logic_effort)
            case = generate_logic.generate_logic(
                args.pack, args.debates, args.theme, settings=logic_settings, root=root,
                **stage_options(args), **action_requirements(args), **efforts(args),
            )
        write_scenes.write_json(root / "logic.json", case)
        if args.stop_after != "logic":
            case = write_trial.write_trial(case, args.pack, settings=dialogue_settings, root=root,
                                           **stage_options(args), **action_requirements(args))
    if args.stop_after != "logic":
        require_pass("trial 결과", check_case(case, stage="full", v2=True, pack_dir=args.pack, **stage_options(args)))
        write_scenes.write_json(root / "trial.json", case)
    if args.stop_after == "scenes":
        shape, voices, slots = write_scenes.prepare_v2(case, args.pack)
        sections = write_scenes.split_sections(slots, shape, len(case["debates"]))
        candidate = root / "case.json"
        status = write_scenes.generate(case, sections, set(sections), shape, voices, root / "scenes",
                                       dialogue_settings, candidate, pack_dir=args.pack)
        if status:
            raise ValueError("장면 생성이 검사에 통과하지 못함")
        case = read_json(candidate)
        validate_final(case, slots, shape, voices, args.pack, **stage_options(args), **action_requirements(args))
    write_scenes.write_json(args.out, case)


def add_arguments(parser):
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--debates", type=int, default=4, help="Number of debates (default: 4)")
    parser.add_argument("--theme", help="Premise to give the logic writer")
    parser.add_argument("--stop-after", choices=STAGES, default="scenes", help="Last stage to run (default: scenes)")
    parser.add_argument("--slo", action="store_true", help="Enforce the RFC-002 Story lint checks")
    parser.add_argument("--strict-warn", action="store_true")
    parser.add_argument("--require-zero-evidence", action="store_true", help="Require a winning rebuttal without cards (with --slo)")
    parser.add_argument("--require-agree", action="store_true", help="Require a winning agreement (with --slo)")
    saved = parser.add_mutually_exclusive_group()
    saved.add_argument("--from-logic", type=Path, help="Resume from a logic export")
    saved.add_argument("--from-trial", type=Path, help="Resume from an export with trial dialogue")
    model_arguments(parser)
    effort_argument(parser, "--logic-effort")
    effort_argument(parser, "--dialogue-effort", default="medium")


def run(args):
    root = None
    try:
        if not args.dry_run:
            root = run_directory(args.out)
        if any(action_requirements(args).values()) and not args.slo:
            raise ValueError("--require-zero-evidence와 --require-agree에는 --slo가 필요함")
        source_path = args.from_logic or args.from_trial
        start = "trial" if args.from_trial else "logic"
        if source_path and source_path.resolve() == args.out.resolve():
            raise ValueError("--out은 입력 경로와 달라야 함")
        if STAGES.index(start) > STAGES.index(args.stop_after):
            raise ValueError("--stop-after가 입력 단계보다 앞섬")
        source = read_json(source_path) if source_path else None
        if args.dry_run:
            preview_pipeline(args, source, start)
        else:
            run_pipeline(args, source, start, root)
        return 0
    except (OSError, ValueError, KeyError, TypeError, llm.ModelError) as exc:
        return exit_failure(exc)
    finally:
        if root is not None:
            summarize_run_stats(root)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate a verified Story case")
    add_arguments(parser)
    args = parser.parse_args(argv)
    args.command_parser = parser
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
