"""ASP로 사건의 판정과 진상을 검증한다."""

import argparse
import json
import re
import sys
from itertools import combinations
from pathlib import Path

import clingo

COUNTER_TYPES = {"뒤집기", "새 가능성", "증거"}
WINNING_VERDICTS = {"break", "agree", "zero_break"}


def solve(parts, cautious=False):
    ctl = clingo.Control(["--warn=none"] + (["--enum-mode=cautious", "-n0"] if cautious else []))
    ctl.add("base", [], "\n".join(parts))
    ctl.ground([("base", [])])
    last = []
    with ctl.solve(yield_=True) as handle:
        for model in handle:
            last = [str(s) for s in model.symbols(atoms=True)]
        sat = handle.get().satisfiable
    return sat, set(last)


def hit_form(asp):
    # Turn each integrity constraint of a reading into a rule deriving reading_hit, so "does the reading kill any
    # world" becomes one satisfiability question: some world makes reading_hit true.
    return re.sub(r"(^|\.)\s*:-", r"\1 reading_hit :-", asp.strip())


def check_case(case: dict, *, stage: str = "full", v2: bool = False,
               pack_dir: str | Path | None = None, slo: bool = False,
               strict_warn: bool = False, allow_intro_silver_bullet: bool = False,
               check_spoken_time: bool = False, report=None) -> list[str]:
    """사건을 검사하고 실패 목록을 반환한다."""
    return _check(case, stage=stage, v2=v2, pack_dir=pack_dir,
                  report=report, slo=slo, strict_warn=strict_warn,
                  allow_intro_silver_bullet=allow_intro_silver_bullet, check_spoken_time=check_spoken_time)


def _check(case, *, stage, v2, pack_dir, report=None, slo=False, strict_warn: bool = False,
           allow_intro_silver_bullet=False, check_spoken_time=False):
    if stage not in {"logic", "full"}:
        raise ValueError(f"지원하지 않는 검사 단계 {stage!r}")
    try:
        return _evaluate(case, stage, v2, pack_dir, report, slo=slo, strict_warn=strict_warn,
                         allow_intro_silver_bullet=allow_intro_silver_bullet, check_spoken_time=check_spoken_time)
    except (KeyError, TypeError, ValueError, AttributeError, RuntimeError, OSError) as exc:
        return [f"사건 형식 또는 ASP 오류: {exc}"]


def _story_inputs(case, logic, slots):
    from culprit.story.case import ChronicleEntry, StoryCase
    from pydantic import TypeAdapter

    if "scenes" in case:
        return StoryCase.model_validate(logic), case

    entries = TypeAdapter(list[ChronicleEntry]).validate_python(logic.get("chronicle", []))
    for index, entry in enumerate(entries):
        if slots and entry.after_scene is not None and entry.after_scene >= len(slots):
            raise ValueError(f"chronicle entry {index} after_scene is outside the planned case")
    # The placeholder permits StoryCase to check the other entry gates.
    # Preserve the authored scene gate for checks on the planned or final scenes.
    partial = {
        **logic,
        "chronicle": [entry.model_copy(update={"after_scene": None}) for entry in entries],
        "scenes": [{
            "title": "조사", "before_debate": 0, "lines": [[case["player"], "조사"]],
            "pile": {"room": case["table"]["start_room"]},
        }],
    }
    if slots and (
        any("exposes" in role for role in case.get("roles", {}).values() if isinstance(role, dict))
        or "exposes_by_role" in case or "exposes_by_slot" in case
        or any("exposes" in card for card in case["cards"].values())
    ):
        # Use the scene writer's slot planning for all declared exposures.
        case = {**case, "scenes": slots}
    return StoryCase.model_validate(partial), case


def _slo_held(story, raw_cards, has_scenes):
    if not has_scenes:
        return [[name for name, card in raw_cards.items() if card.get("from_debate", 0) <= index]
                for index in range(len(story.debates))]
    held = []
    held_by_round = []
    for index in range(len(story.debates)):
        for scene in story.scenes:
            if scene.before_debate == index:
                held.extend(scene.reveals)
        held_by_round.append(list(dict.fromkeys(held)))
    return held_by_round


def _slo_evidence(story, link, held, proven, mode, action):
    from culprit.story import judge

    if action.combo is not None:
        return [
            (first, second)
            for first in held if judge.combo_first_hit(story, link, first, held, proven, mode=mode)
            for second in held if judge.combo_second_hit(story, link, first, second, proven, mode=mode)
        ]
    hit = judge.card_agrees if mode == "agree" else judge.card_breaks
    return [(card,) for card in held if hit(story, link, card, proven)]


def _slo_round(story, raw_debate, debate_index, held, proven, fails, title_leaks, *, compiler_contract=True):
    from culprit.story import judge

    debate = story.debates[debate_index]
    verdicts = {}
    titles = set()
    declared = []
    actual = []
    for link, raw_link in zip(debate.links, raw_debate["links"], strict=True):
        for mode, action, win in (
            ("refute", link, "break"), ("agree", link.agree, "agree"),
        ):
            if action is None:
                continue
            wins = action.expect == win
            suffix = ".agree" if mode == "agree" else ""
            location = f"토론 {debate_index} '{link.word}'{suffix}"
            verdict = judge.judge_action(story, link, held, proven, mode)
            verdicts[(link.word, mode)] = verdict
            if verdict in WINNING_VERDICTS:
                actual.append(link)
            if wins:
                declared.append(link)

            if wins:
                want = "zero_break" if action.zero_evidence else win
                if verdict != want:
                    fails.append(f"{location}: 적힌 판정 {want}, 엔진 판정 {verdict}")
            elif mode == "refute":
                want = raw_link.get("block")
                if verdict in WINNING_VERDICTS or (want is not None and verdict != want):
                    fails.append(f"{location}: 적힌 판정 {want}, 엔진 판정 {verdict}")
            elif verdict in WINNING_VERDICTS:
                fails.append(f"{location}: 적힌 판정 block, 엔진 판정 {verdict}")

            if not wins:
                continue
            if action.zero_evidence:
                if link.followup is None and debate.followup is None:
                    fails.append(
                        f"E008 debates[{debate_index}].{link.word}{suffix}: "
                        "증거 없는 정답에 후속 질문(followup)이 없습니다."
                    )
                continue
            proofs = _slo_evidence(story, link, held, proven, mode, action)
            if not proofs:
                evidence = "2단 콤보 카드 쌍" if action.combo is not None else "칠판(proven)과 카드 한 장(과 규칙)"
                outcome = "동의가 증명되지 않음" if mode == "agree" else "깨지지 않음"
                fails.append(f"{location}: {evidence}으로 {outcome}")
            answer = sorted({story.card_title(card) for proof in proofs for card in proof})
            if compiler_contract and action.combo is None and len(answer) > 1:
                fails.append(f"{location}: 정답 카드가 {len(answer)}장 ({answer})")
            titles.update(answer)
            text = action.text if mode == "agree" else link.counter.text
            for title in answer if compiler_contract else ():
                if terms := title_leaks(link.word, text, title):
                    fails.append(f"{location}: 정답 카드 {title!r} 제목에 단서가 노출됨 {terms}")

    requirement = "(반박/동의 합계, 1개 필요)"
    if len(declared) != 1:
        fails.append(f"토론 {debate_index}: 정답 행동이 {len(declared)}개 {requirement}")
    if len(actual) != 1 and len(actual) != len(declared):
        fails.append(f"토론 {debate_index}: 엔진 정답 행동이 {len(actual)}개 {requirement}")

    # Continue diagnosing later debates even if this round failed validation.
    solved = actual[0] if len(actual) == 1 else declared[0] if len(declared) == 1 else None
    next_proven = list(dict.fromkeys([*proven, *(solved.establishes if solved else []), *debate.establishes]))
    return verdicts, titles, next_proven


def _evaluate(case, stage, v2, pack_dir, report, *, slo=False, strict_warn=False,
              allow_intro_silver_bullet=False, check_spoken_time=False):
    base = [case["core"], case["open"]]
    rules = {k: r["asp"] for k, r in case["rules"].items()}
    cards = case["cards"]
    fails = []
    pack = None
    slots = []
    compact = not v2 and "scenes" in case
    use_runtime = compact or slo or any(
        debate.get("establishes") or debate.get("followup") is not None or any(
            link.get("zero_evidence") or link.get("agree") is not None or link.get("establishes")
            or link.get("followup") is not None for link in debate["links"]
        ) for debate in case["debates"]
    )
    if v2 or use_runtime:
        from culprit.pack import load_pack

        from .case_v2_checks import check_logic_shape, dialogue_findings, title_leaks, without_trial_dialogue

        pack = load_pack(pack_dir) if pack_dir is not None else None
        logic = without_trial_dialogue(case) if use_runtime and not compact else case
        if v2:
            fails.extend(check_logic_shape(logic, pack, slots=slots))

    if use_runtime:
        from culprit.story import judge as story_judge

        try:
            story, lint_case = _story_inputs(case, logic, slots)
        except ValueError as exc:
            return [*fails, f"사건 형식 또는 ASP 오류: {exc}"]
        if pack is not None:
            try:
                story.validate_pack(pack)
            except ValueError as exc:
                fails.append(f"StoryCase.validate_pack: {exc}")
        held_by_round = _slo_held(story, cards, "scenes" in case)

    def card_title(key):
        return cards[key].get("title") or key

    def held(i):
        return {k: c["asp"] for k, c in cards.items() if v2 or c["from_debate"] <= i}

    def sat_with(i, part, extra=()):
        return solve(base + list(rules.values()) + list(held(i).values()) + list(extra) + [part])[0]

    every_card = [card["asp"] for card in cards.values()] if use_runtime else list(held(len(case["debates"])).values())
    consistent = story_judge.is_consistent if use_runtime else lambda program: solve(program)[0]
    if not consistent(base + list(rules.values()) + every_card):
        return [*fails, "사건 전체가 모순"]
    if not compact and not case.get("briefing"):
        fails.append("재판 전 사건 경위(briefing)가 없음")
    speakers = [d["speaker"] for d in case["debates"]]
    if not compact and len(set(speakers)) < len(speakers):
        fails.append(f"토론 발언자가 겹침: {speakers}")
    if case.get("player") in speakers:
        fails.append(f"플레이어 {case['player']}가 토론 발언자")

    def combo_pairs(i, link, extra=()):
        combo = link.get("combo")
        if not combo:
            return []
        ctx = base + list(rules.values()) + list(extra)
        if not solve(ctx + [link["claim"]])[0]:
            return []
        cards_i = held(i)
        names = list(cards_i)
        pairs = []
        if combo["mode"] == "shift":
            claim2 = combo["claim"]
            for first in names:
                if solve(ctx + [cards_i[first], link["claim"]])[0]:
                    continue
                if not solve(ctx + [cards_i[first], claim2])[0]:
                    continue
                for second in names:
                    if second != first and not solve(ctx + [cards_i[first], cards_i[second], claim2])[0]:
                        pairs.append((first, second))
            return pairs
        for idx, first in enumerate(names):
            if not solve(ctx + [cards_i[first], link["claim"]])[0]:
                continue
            for second in names[idx + 1:]:
                if solve(ctx + [cards_i[second], link["claim"]])[0] and not solve(ctx + [cards_i[first], cards_i[second], link["claim"]])[0]:
                    pairs.append((first, second))
        return pairs

    def judge(i, link, extra=()):
        if link.get("combo"):
            ctx = base + list(rules.values()) + list(extra)
            if combo_pairs(i, link, extra):
                return "break"
            if not solve(ctx + [link["counter"]["asp"]])[0]:
                return "backed"
            if any(not solve(ctx + [v, link["counter"]["asp"]])[0] for v in held(i).values()):
                return "backed"
            return "lack"
        claim_ok, counter_ok = sat_with(i, link["claim"], extra), sat_with(i, link["counter"]["asp"], extra)
        if not claim_ok:
            return "break"
        return "lack" if counter_ok else "backed"

    judged = {}
    answer_titles = set()
    types = dict.fromkeys(sorted(COUNTER_TYPES), 0)
    proven = []
    proven_by_round = []
    for i, debate in enumerate(case["debates"]):
        if use_runtime:
            proven_by_round.append(proven)
            verdicts, titles, proven = _slo_round(
                story, debate, i, held_by_round[i], proven, fails, title_leaks, compiler_contract=not compact,
            )
            answer_titles.update(titles)
            judged.update({(i, *pick): verdict for pick, verdict in verdicts.items()})
        else:
            breaks = [l for l in debate["links"] if l["expect"] == "break"]
            if len(breaks) != 1:
                fails.append(f"토론 {i}: 깨질 고리가 {len(breaks)}개")
        for link in debate["links"]:
            if compact:
                continue
            w, counter = link["word"], link["counter"]
            text = counter.get("text", "").strip().removesuffix(".")
            if (v2 or stage == "logic") and (not text.endswith("다") or "\n" in text):
                fails.append(f"토론 {i} '{w}': 반론 문구가 평서형 어미 '다'로 끝나지 않음")
            if counter.get("type") not in COUNTER_TYPES:
                fails.append(f"토론 {i} '{w}': 반론 유형 '{counter.get('type')}'이 {sorted(COUNTER_TYPES)} 밖")
            else:
                types[counter["type"]] += 1
            if consistent(base + [link["claim"], counter["asp"]]):
                fails.append(f"토론 {i} '{w}': 주장과 반론이 함께 성립함(서로 배제해야 함)")
            want = "break" if link["expect"] == "break" else link.get("block")
            if link["expect"] not in {"break", "block"} or link["expect"] == "block" and want not in {"backed", "lack"}:
                fails.append(f"토론 {i} '{w}': 막힌 고리의 block이 backed/lack이 아님")
            if link["expect"] == "break" and link["form"] == "결론":
                fails.append(f"토론 {i} '{w}': 결론 고리가 깨지는 고리")
            if use_runtime:
                continue
            if stage == "full" and not v2 and link["expect"] == "break" and not (link.get("right") and link.get("wrong_card")):
                fails.append(f"토론 {i} '{w}': 맞힌 뒤 대사(right) 또는 다른 카드를 냈을 때 대사(wrong_card)가 없음")
            if stage == "full" and not v2 and link["expect"] == "block" and not link.get("rebuttal"):
                fails.append(f"토론 {i} '{w}': 오답일 때 상대가 되받아치는 말이 없음")
            got = judge(i, link)
            judged[(i, w)] = got
            if got != want:
                fails.append(f"토론 {i} '{w}': 적힌 판정 {want}, 엔진 판정 {got}")
            if got == "break":
                ctx = base + list(rules.values())
                if link.get("combo"):
                    pairs = combo_pairs(i, link)
                    answer_keys = sorted({card for pair in pairs for card in pair})
                    if not pairs:
                        fails.append(f"토론 {i} '{w}': 2단 콤보 카드 쌍으로 깨지지 않음")
                else:
                    answer_keys = [k for k, v in held(i).items()
                                   if solve(ctx + [link["claim"]])[0] and not solve(ctx + [v, link["claim"]])[0]]
                    if not answer_keys:
                        fails.append(f"토론 {i} '{w}': 카드 한 장(과 규칙)으로 깨지지 않음")
                    if v2 and len(answer_keys) > 1:
                        titles = [card_title(key) for key in answer_keys]
                        fails.append(f"토론 {i} '{w}': 정답 카드가 {len(answer_keys)}장 ({titles})")
                answer = [card_title(key) for key in answer_keys]
                answer_titles.update(answer)
                if v2 and not solve(ctx + [link["claim"]])[0]:
                    fails.append(f"토론 {i} '{w}': 카드 없이도 깨짐")
                if v2 and link["expect"] == "break":
                    for title in answer:
                        if words := title_leaks(w, counter["text"], title):
                            fails.append(f"토론 {i} '{w}': 정답 카드 {title!r} 제목에 단서가 노출됨 {words}")
                if report is not None and not v2:
                    pool = [("카드", card_title(k), v) for k, v in held(i).items()]
                    pool += [("규칙", k, v) for k, v in rules.items()]
                    smallest = None
                    for n in range(1, len(pool) + 1):
                        hits = [[f"{c[0]}:{c[1]}" for c in combo] for combo in combinations(pool, n)
                                if not solve(base + [c[2] for c in combo] + [link["claim"]])[0]]
                        if hits:
                            smallest = hits
                            break
                    report(f"토론 {i} '{w}' 깨짐, 한 장으로 깨는 카드 {answer}, 최소 재료 {smallest}")

    for rid, reading in case.get("readings", {}).items():
        if not consistent(base + list(rules.values()) + [hit_form(reading["asp"]), ":- not reading_hit."]):
            fails.append(f"읽어 넣기 {rid}: 카드 없이도 지우는 세계가 없음(사건 원자를 건드리지 않음)")
            continue
        if not consistent(base + list(rules.values()) + every_card + [*proven, reading["asp"]]):
            fails.append(f"읽어 넣기 {rid}: 켜면 사건이 모순")
            continue
        if use_runtime:
            with_reading = story.model_copy(update={"open": "\n".join((story.open, reading["asp"]))})
            for i, debate in enumerate(story.debates):
                for link in debate.links:
                    for mode in ("refute", "agree") if link.agree is not None else ("refute",):
                        got = story_judge.judge_action(with_reading, link, held_by_round[i], proven_by_round[i], mode)
                        if got != judged[(i, link.word, mode)]:
                            suffix = ".agree" if mode == "agree" else ""
                            fails.append(f"읽어 넣기 {rid}: 토론 {i} '{link.word}'{suffix} 판정이 바뀜")
        else:
            for i, debate in enumerate(case["debates"]):
                for link in debate["links"]:
                    if judge(i, link, [reading["asp"]]) != judged[(i, link["word"])]:
                        fails.append(f"읽어 넣기 {rid}: 토론 {i} '{link['word']}' 판정이 바뀜")

    core_atoms = set(re.findall(r"([a-z_]\w*)\(", " ".join(re.findall(r"\{([^}]*)\}", case["core"]))))
    typed = [k for k, v in rules.items() if any(re.search(rf"\b{a}\(", v) for a in core_atoms)]
    if not compact and 3 * len(typed) < len(rules):
        fails.append(f"시간·위치 세계({sorted(core_atoms)})를 쓰는 규칙이 {len(typed)}/{len(rules)}로 3분의 1 미만")

    sat, sure = solve(base + list(rules.values()) + every_card + proven, cautious=True)
    if use_runtime and not sat:
        fails.append("사건 전체가 모순")
    for atom in case.get("truth", []):
        if atom not in sure:
            fails.append(f"진상 '{atom}'이 증거로 정해지지 않음")

    if slo:
        from culprit.story.lint import lint_story_slo

        speaker_ids = None if pack is None else {
            name: person.id for person in pack.people for name in (person.name, person.short_name)
        }
        for err in lint_story_slo(
            lint_case, allow_intro_silver_bullet=allow_intro_silver_bullet,
            player_id=pack.table_setting.player if pack is not None else None,
            speaker_ids=speaker_ids,
        ):
            diagnostic = f"{err.code} {err.location}: {err.message}"
            if err.severity == "WARN" and not strict_warn:
                if report is not None:
                    report(f"WARN {diagnostic}")
            elif diagnostic not in fails:
                fails.append(diagnostic)

    if not compact and (v2 or use_runtime) and stage == "full":
        fails.extend(
            f"{path}: {message}" for path, message in dialogue_findings(
                case, pack, answer_titles, check_spoken_time=check_spoken_time,
            )
        )
        if not use_runtime and "scenes" in case and pack is not None:
            from culprit.story.case import StoryCase

            try:
                StoryCase.model_validate(case).validate_pack(pack)
            except Exception as exc:
                fails.append(f"StoryCase.validate_pack: {exc}")

    if report is not None:
        links = sum(len(d["links"]) for d in case["debates"])
        blocks = list(judged.values())
        report(f"토론 {len(case['debates'])}, 고리 {links}, 열린 규칙 {len(rules)}(시간·위치 세계 사용 {len(typed)}), "
               f"카드 {len(cards)}, 읽어 넣기 {len(case.get('readings', {}))}, "
               f"막힘 뒷받침됨 {blocks.count('backed')}/근거 부족 {blocks.count('lack')}, 반론 유형 {types}")
    return fails


def add_arguments(parser, *, require_pack=False):
    parser.add_argument("case", type=Path)
    parser.add_argument("--stage", choices=("logic", "full"), default="full", help="Verify an export or a complete case")
    parser.add_argument("--v2", action="store_true", help="Enforce the compiler export schema")
    parser.add_argument("--slo", action="store_true", help="Run the RFC-002 Story linter")
    parser.add_argument("--strict-warn", action="store_true", help="Treat RFC-002 warnings as failures")
    parser.add_argument("--allow-intro-silver-bullet", action="store_true")
    parser.add_argument("--pack", type=Path, required=require_pack)


def run(args):
    report = []
    try:
        case = json.loads(args.case.read_text(encoding="utf-8"))
        if getattr(args, "validate_story", False):
            from culprit.pack import load_pack
            from culprit.story import StoryCase

            if not isinstance(case, dict):
                raise ValueError("Expected a Story case object.")
            if "scenes" in case:
                story = StoryCase.model_validate(case)
            elif args.stage == "logic" or args.v2:
                story, _ = _story_inputs(case, case, [])
            else:
                raise ValueError("A full Story case requires scenes. Use --stage logic for a logic export.")
            story.validate_pack(load_pack(args.pack))
        failures = check_case(case, stage=args.stage, v2=args.v2, pack_dir=args.pack, report=report.append,
                          slo=args.slo, strict_warn=args.strict_warn,
                          allow_intro_silver_bullet=args.allow_intro_silver_bullet)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        failures = [str(exc)]
    for line in report[:-1]:
        print(line)
    for failure in failures:
        print("FAIL", failure)
    print(f"요약: {report[-1] + ', ' if report else ''}실패 {len(failures)}")
    return int(bool(failures))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Verify a Story case or logic export")
    add_arguments(parser)
    args = parser.parse_args(argv)
    args.command_parser = parser
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
