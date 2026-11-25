"""검증된 사건의 재판 대사만 작성한다."""

import argparse
import sys
from pathlib import Path

from culprit import llm

from .case_v2_checks import (
    TIME_24H_RE, canonical_dialogue_path, canonicalize_combo_card_keys, card_titles, dialogue_fields,
)
from .pipeline_support import (
    BOARD_CONNECTIONS_RULE, array_schema, board_connections, check_case, effort_argument, exit_failure, json_text,
    model_arguments, object_schema, preview, request, require_pass, run_directory, settings_for, string_enum,
)
from .scene_prompt import load_voices
from .skeleton import load_shape, read_json
from .write_scenes import write_json

MAX_REPAIRS = 2
TEXT = {"type": "string", "minLength": 1}
INSTRUCTIONS = f"""검증된 사건의 재판 대사만 작성한다. fields에 지정한 path마다 한 항목을 반환한다.
입력의 사실, 논리, 토론 의제, 고리의 화자·단어·대사·반론·판정을 고치지 않는다.
{BOARD_CONNECTIONS_RULE}
대사의 시각은 ‘저녁 7시 40분’, ‘저녁 8시 20분’, ‘밤 9시’처럼 자연스러운 한국어 입말로 쓴다. ‘19시 40분’, ‘20:20’, ‘21시’ 같은 24시간제 표기는 쓰지 않는다.
opening은 진행자나 탐정의 대사 4~5줄로 쓴다. 재판 전에 플레이어가 이미 확인한 사실만 바탕으로 그날 저녁의 핵심 사건과 인물들의 행적을 시간순으로 짚고 1라운드로 넘어간다. 나중에 무너질 발언이나 범인의 정체는 암시하지 않는다.
bridge는 앞 논파의 결론을 받아 3~4줄 호흡으로 잇는다(1. 뒤집힌 전제에 멈칫하며 다음 방향을 되묻는 반응 → 2. 방금 좁혀진 조건과 맞물리는 단서를 떠올리며 시선 전환 → 3. 새 토론 의제로 불을 붙이는 대사).
loop_lines는 방금 지나간 발언들에서 모순을 다시 찾아보겠다는 중립적 추리 집중 속마음 한 줄이다. 괄호로 감싸고 특정 증거·소품·방·인물 이름이나 모순 위치를 암시하는 힌트, 눈맞춤·개인 감정 같은 추리와 무관한 독백, ‘한 바퀴’, ‘숨 좀’, ‘돌려’, ‘쉬어’, ‘한숨 돌’, ‘힌트’를 절대 쓰지 않는다.
토론마다 한 고리 이상에서 다른 인물이 reactions로 받아친다. 반응하지 않는 고리는 빈 배열을 넣는다.
반박 block은 링크의 rebuttal, 동의 block은 agree.rebuttal을 각각 3줄 이상 쓴다. 같은 고리에서 다른 행동이 정답이어도 오답 행동의 rebuttal은 필요하다.
rebuttal과 카드 오답의 wrong_card는 플레이어의 주장 → 다른 인물의 반박 → 플레이어의 철회 순서로 쓴다.
틀렸을 때와 독백에는 정답 카드 제목이나 ‘대신 …을 봐’ 같은 힌트를 넣지 않는다.
카드 정답은 반박이면 링크의 lead, right, wrong_card, 동의면 agree.lead, agree.right, agree.wrong_card를 쓴다. lead는 상대의 도전에서 증거 제시 결심으로 이어지고, right는 제출한 증거가 주장을 뒤집거나 뒷받침한 데 반응한다. lead와 right는 각각 2줄 이상, wrong_card는 3줄 이상 쓴다.
zero_evidence 정답은 후속 질문을 맞힌 다음 나오는 right만 2줄 이상 쓴다. 카드 제시, lead, wrong_card, combo 대사는 쓰지 않는다.
반박의 combo 또는 동의의 agree.combo가 있으면 shift와 shift_by_card.<카드 ID>는 1타 증거를 맞은 직후 상대가 변명을 갈아타거나(mode=shift) 추가 근거를 요구하는(mode=joint) 1~3줄 대사를 쓴다. combo.wrong_card는 2타 오답의 플레이어 주장 → 상대 반박 → 플레이어 철회 3줄 이상이다.
fields 경로에는 카드 ID를 그대로 쓰고, 등장인물의 대사에서 카드를 부를 때는 card_titles의 표시 제목을 쓴다.
link 또는 debate에 followup이 있으면 각각의 모든 followup.options[k].reply에 오답 선택지를 반박하거나 정답 선택에 반응하는 1~3줄 대사를 쓴다.
bridge와 outro는 각각 2줄 이상이다.
outro는 자백 이후의 뒷이야기, reveal은 역할 카드가 모두 펼쳐진 뒤 테이블 반응 2–4줄이다.
서술자 없이 voice sheets의 short_name으로 화자를 쓴다."""


def trial_schema(paths=(), speakers=()):
    lines = array_schema(object_schema(speaker=string_enum(speakers) if speakers else TEXT, text=TEXT))
    return object_schema(dialogue=array_schema(object_schema(path=string_enum(paths) if paths else TEXT, lines=lines)))


def trial_prompt(case, voices, targets, connections, feedback=None, *, note=None):
    data = {"logic": case, "voices": voices, "fields": targets, "board_connections": connections,
            "card_titles": card_titles(case["cards"]) if case is not None else {}}
    instructions = INSTRUCTIONS
    if note is not None:
        data["note"] = note
        instructions += "\nnote의 요청은 위 규칙 안에서 fields에 지정된 대사에만 반영한다."
    if feedback:
        data["repair"] = {"failures": feedback, "instruction": "fields에 남은 대사만 수정한다."}
    return instructions + "\n\n" + json_text(data)


def trial_fields(case):
    return {path: bounds for path, _, _, bounds in dialogue_fields(case)}


def select_fields(fields, selectors, titles):
    if not selectors:
        return fields
    selected = set()
    unknown = []
    for selector in selectors:
        canonical = canonical_dialogue_path(selector, titles)
        matches = {path for path in fields if path == canonical or path.startswith(f"{canonical}.")}
        if matches:
            selected.update(matches)
        else:
            unknown.append(selector)
    if unknown:
        missing = ", ".join(map(repr, unknown))
        raise ValueError(f"--only-path에 일치하는 대사 경로 없음 ({missing}). --list-paths로 확인할 수 있음")
    return {path: bounds for path, bounds in fields.items() if path in selected}


def spoken_time_failures(case, targets):
    for path, owner, name, _ in dialogue_fields(case):
        if path not in targets or not isinstance(lines := owner.get(name), list):
            continue
        for line in lines:
            if (isinstance(line, (list, tuple)) and len(line) == 2
                    and isinstance(text := line[1], str) and TIME_24H_RE.search(text)):
                yield f"{path}: 24시간제 시각은 입말로 써야 함 ({text!r})"


def merge_dialogue(case, output, allowed):
    merged = canonicalize_combo_card_keys(case)
    titles = card_titles(merged["cards"])
    fields = {path: (owner, name) for path, owner, name, _ in dialogue_fields(merged)}
    rows = output.get("dialogue") if isinstance(output, dict) else None
    if not isinstance(rows, list):
        return merged, {path: "응답에 dialogue 배열 필요" for path in allowed}
    problems = {}
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("path"), str):
            continue
        path = canonical_dialogue_path(row["path"], titles)
        if path not in allowed:
            continue
        if path in seen:
            problems[path] = "대사 경로 중복"
            continue
        seen.add(path)
        lines = row.get("lines")
        if not isinstance(lines, list) or not all(isinstance(line, dict) for line in lines):
            problems[path] = "lines 배열과 speaker/text 객체 필요"
            continue
        owner, name = fields[path]
        owner[name] = [[line.get("speaker"), line.get("text")] for line in lines]
    problems.update({path: "요청한 대사가 응답에 없음" for path in allowed if path not in seen})
    return merged, problems


def write_trial(
    case, pack_dir, *, settings=None, root=None, dry_run=False, slo=False, strict_warn=False,
    require_zero_evidence=False, require_agree=False, only_paths=None, note=None,
):
    voices = load_voices(load_shape(pack_dir=pack_dir))
    connections = board_connections(pack_dir)
    if case is None and dry_run:
        if only_paths:
            raise ValueError("--only-path에는 입력 사건이 필요함")
        fields = {"입력": "검증된 1단계 설계도에서 대사 경로를 계산합니다."}
        preview("trial", trial_prompt(None, voices, fields, connections, note=note), trial_schema())
        return None
    checks = {"v2": True, "pack_dir": pack_dir, "slo": slo, "strict_warn": strict_warn}
    require_pass("trial 입력", check_case(case, stage="logic", **checks))
    if require_zero_evidence or require_agree:
        from .phase4_logic import action_requirement_failures

        require_pass("trial 입력", action_requirement_failures(
            case, require_zero_evidence=require_zero_evidence, require_agree=require_agree,
        ))
    case = canonicalize_combo_card_keys(case)
    all_fields = trial_fields(case)
    fields = select_fields(all_fields, only_paths, card_titles(case["cards"]))
    names = [person["short_name"] for person in voices["people"]]
    if dry_run:
        preview("trial", trial_prompt(case, voices, fields, connections, note=note), trial_schema(fields, names))
        return None
    failure_prefixes = [(f"{path}: ", path) for path in sorted(all_fields, key=len, reverse=True)]
    candidate = case
    targets = fields
    failures = None
    for attempt in range(MAX_REPAIRS + 1):
        output = request("trial", attempt, trial_prompt(candidate, voices, targets, connections, failures, note=note),
                         trial_schema(targets, names), root, settings)
        candidate, malformed = merge_dialogue(candidate, output, targets)
        failures = [f"{path}: {message}" for path, message in malformed.items()]
        failures.extend(check_case(candidate, stage="full", check_spoken_time=not only_paths, **checks))
        if only_paths:
            failures.extend(spoken_time_failures(candidate, fields))
        if not failures:
            return candidate
        failing = set()
        for message in failures:
            path = next((path for prefix, path in failure_prefixes if message.startswith(prefix)), None)
            if path not in fields:
                require_pass("trial 입력 또는 수정 불가 검사 실패", failures)
            failing.add(path)
        targets = {path: bounds for path, bounds in fields.items() if path in failing}
        print(f"trial 검사 실패 {len(failures)}", flush=True)
    require_pass(f"trial 복구 {MAX_REPAIRS}회 소진", failures)


def add_arguments(parser):
    parser.add_argument("case", type=Path)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--out", type=Path, help="Output case JSON (required when rewriting dialogue)")
    parser.add_argument("--only-path", action="extend", nargs="+",
                        help="Dialogue paths or dotted prefixes to rewrite (for example, debates[0])")
    parser.add_argument("--list-paths", action="store_true", help="List dialogue paths and line counts")
    parser.add_argument("--note", type=str, help="Editing directions for the model")
    parser.add_argument("--slo", action="store_true")
    parser.add_argument("--strict-warn", action="store_true")
    model_arguments(parser)
    effort_argument(parser, default="medium")


def run(args):
    if not args.list_paths and args.out is None:
        args.command_parser.error("--out is required when rewriting dialogue")
    try:
        if args.list_paths:
            for path, bounds in trial_fields(read_json(args.case)).items():
                print(f"{path}\t{bounds}")
            return 0
        if args.out.resolve() == args.case.resolve():
            raise ValueError("--out은 입력 경로와 달라야 함")
        case = read_json(args.case)
        options = {"slo": args.slo, "strict_warn": args.strict_warn, "only_paths": args.only_path, "note": args.note}
        if args.dry_run:
            write_trial(case, args.pack, dry_run=True, **options)
        else:
            settings = settings_for(args)
            trial = write_trial(case, args.pack, settings=settings, root=run_directory(args.out), **options)
            write_json(args.out, trial)
        return 0
    except (OSError, ValueError, KeyError, llm.ModelError) as exc:
        return exit_failure(exc)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Rewrite trial dialogue")
    add_arguments(parser)
    args = parser.parse_args(argv)
    args.command_parser = parser
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
