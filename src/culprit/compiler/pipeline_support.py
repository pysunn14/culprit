"""생성 단계의 구조화 호출과 실행 경로를 제공한다."""

import json
import math
import sys
import time
from pathlib import Path
from tempfile import mkdtemp

from culprit import llm

from .check_c2 import check_case

BOARD_CONNECTIONS_RULE = (
    "지도의 방 연결표(board_connections)에 없는 문·통로·시야(예: 연결되지 않은 방 출입문이 보인다는 서술)를 "
    "절대 지어내지 않는다. 창문과 환풍구는 사람이 지나가는 길이 아니다. "
    "직접 연결이 있더라도 문이나 창 너머로 어디까지 보이는지는 단정하지 않는다."
)
TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
STAT_FIELDS = ("calls", "elapsed_s", *TOKEN_FIELDS)
CALL_ARTIFACTS = ("meta.json", "events.jsonl", "result.json")


def board_connections(pack_dir):
    """팩에 명시된 연결의 종류와 각 방에서 직접 닿지 않는 방을 정리한다."""
    pack = json.loads((Path(pack_dir) / "pack.json").read_text(encoding="utf-8"))
    board = pack["board"]
    names = {room["id"]: room["name"] for room in board["rooms"]}
    items = {item["id"]: item["name"] for item in pack["items"]}
    kinds = {"door": "문", "window": "창문", "vent": "환풍구", "stairs": "계단"}
    neighbors = {room: {} for room in names}
    for opening in board["openings"]:
        left, right = opening["rooms"]
        kind = kinds[opening["kind"]]
        if key := opening["key"]:
            kind = f"잠긴 {kind}, {items[key]} 필요"
        neighbors[left].setdefault(right, []).append(kind)
        neighbors[right].setdefault(left, []).append(kind)

    connections = {}
    for room, adjacent in neighbors.items():
        openings = [f"{names[other]}({', '.join(labels)})" for other, labels in adjacent.items()]
        direct = ", ".join(openings)
        if len(adjacent) == 1:
            direct += "과만 연결"
        others = ", ".join(name for other, name in names.items() if other != room and other not in adjacent)
        connections[room] = f"{names[room]}: {direct or '연결된 방 없음'}. 직접 연결 없음: {others or '해당 없음'}"
    return connections


def json_text(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


def object_schema(**properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def array_schema(items, minimum=0, maximum=None):
    schema = {"type": "array", "items": items, "minItems": minimum}
    if maximum is not None:
        schema["maxItems"] = maximum
    return schema


def string_enum(values):
    return {"type": "string", "enum": sorted(values)}


def nullable(schema):
    return {"anyOf": [schema, {"type": "null"}]}


def model_arguments(parser, *, dry_run=True):
    parser.add_argument("--provider", choices=llm.PROVIDERS, default="openai-compat", help="LLM adapter (default: openai-compat)")
    parser.add_argument("--model", help="Provider model identifier")
    parser.add_argument("--base-url", help="OpenAI-compatible API base URL")
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY", help="Environment variable containing the API key")
    if dry_run:
        parser.add_argument("--dry-run", action="store_true", help="Print prompts and schemas without calling a model")


def effort_argument(parser, name="--effort", *, default="high"):
    parser.add_argument(name, default=default, help=f"Model reasoning effort (default: {default})")


def settings_for(args, *, effort=None):
    return llm.model_settings(
        args.provider, args.model, effort if effort is not None else args.effort, 1800,
        base_url=args.base_url, api_key_env=args.api_key_env,
    )


def run_directory(out):
    out.parent.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix=f".{out.stem}-", dir=out.parent))
    print(f"작업 기록 | {directory}", flush=True)
    return directory


def _object(value):
    return value if isinstance(value, dict) else {}


def _json_object(path):
    try:
        return _object(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def _nonnegative_int(value):
    return type(value) is int and value >= 0


def _metrics(row):
    usage = _object(row.get("usage"))
    values = {name: usage.get(name) for name in TOKEN_FIELDS}
    if "cache_read_input_tokens" in usage or "cache_creation_input_tokens" in usage:
        counts = [usage.get(name) for name in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
        values["input_tokens"] = sum(value for value in counts if _nonnegative_int(value))
        values["cached_input_tokens"] = usage.get("cache_read_input_tokens")
    if values["cached_input_tokens"] is None:
        values["cached_input_tokens"] = _object(usage.get("input_tokens_details")).get("cached_tokens")
    if values["reasoning_output_tokens"] is None:
        values["reasoning_output_tokens"] = _object(usage.get("output_tokens_details")).get("reasoning_tokens")
    metrics = {name: value for name, value in values.items() if _nonnegative_int(value)}
    elapsed = row.get("elapsed_s")
    if elapsed is None and type(duration := row.get("duration_ms")) in (int, float):
        elapsed = duration / 1000
    if _nonnegative_int(elapsed) or (type(elapsed) is float and math.isfinite(elapsed) and elapsed >= 0):
        metrics["elapsed_s"] = elapsed
    return metrics


def _call_metrics(call_dir):
    metrics = _metrics(_json_object(call_dir / "meta.json"))
    if len(metrics) == len(STAT_FIELDS) - 1:
        return metrics
    fallback = _metrics(_json_object(call_dir / "result.json"))
    try:
        with (call_dir / "events.jsonl").open(encoding="utf-8", errors="replace") as events:
            for line in events:
                try:
                    event = _object(json.loads(line))
                except ValueError:
                    continue
                fallback.update(_metrics(_object(event.get("response"))))
                fallback.update(_metrics(event))
    except OSError:
        pass
    return {**fallback, **metrics}


def run_recorded_model(prompt, schema, call_dir, settings, heartbeat, *, run_model=None):
    call_dir.mkdir(parents=True, exist_ok=True)
    run = run_model or llm.run_model
    started = time.monotonic()
    result = None
    try:
        result = run(prompt, schema, call_dir, settings, heartbeat)
        return result
    finally:
        elapsed = round(time.monotonic() - started, 3)
        meta_path = call_dir / "meta.json"
        meta = _json_object(meta_path)
        if result is not None:
            meta["elapsed_s"] = result.elapsed_s
            meta["usage"] = {**_object(meta.get("usage")), **result.usage}
        elif "elapsed_s" not in _metrics(meta):
            meta["elapsed_s"] = _call_metrics(call_dir).get("elapsed_s", elapsed)
        meta["provider"] = settings.provider
        if settings.provider != "openai-compat" or result is not None:
            meta.setdefault("model", settings.model)
            meta.setdefault("effort", settings.effort)
        try:
            meta_path.write_text(json_text(meta), encoding="utf-8")
        except OSError as exc:
            print(f"호출 기록 저장 실패 | {exc}", file=sys.stderr)


def summarize_run_stats(root):
    root = Path(root)
    call_dirs = {path.parent for path in root.rglob("*") if path.name in CALL_ARTIFACTS and path.is_file()}
    stages = {}
    totals = dict.fromkeys(STAT_FIELDS, 0)
    for call_dir in sorted(call_dirs):
        stage = call_dir.parent.relative_to(root).as_posix() if call_dir != root else "."
        counts = {"calls": 1, **_call_metrics(call_dir)}
        subtotal = stages.setdefault(stage, dict.fromkeys(STAT_FIELDS, 0))
        for key, value in counts.items():
            subtotal[key] += value
            totals[key] += value
    for row in (*stages.values(), totals):
        row["elapsed_s"] = round(row["elapsed_s"], 6)
    summary = {"stages": stages, "totals": totals}
    (root / "stats.json").write_text(json_text(summary) + "\n", encoding="utf-8")

    rows = [("stage", "calls", "elapsed_s", "input", "cached_input", "output", "reasoning_output")]
    rows.extend((stage, *(str(row[key]) for key in STAT_FIELDS)) for stage, row in [*stages.items(), ("total", totals)])
    widths = [max(map(len, column)) for column in zip(*rows)]
    print("모델 호출 통계", flush=True)
    for stage, *values in rows:
        print("  ".join([stage.ljust(widths[0]), *(value.rjust(width) for value, width in zip(values, widths[1:]))]),
              flush=True)
    return summary


def request(stage, attempt, prompt, schema, root, settings):
    label = f"{stage} 호출 {attempt + 1}"
    print(label, flush=True)
    result = run_recorded_model(
        prompt, schema, root / stage / str(attempt + 1), settings,
        lambda elapsed: print(f"{label} 진행 중 {elapsed:.1f}초", flush=True),
    )
    return result.output


def preview(stage, prompt, schema):
    print(f"=== {stage} prompt ===\n{prompt}\n=== {stage} schema ===\n{json_text(schema)}")


def require_pass(stage, failures):
    if failures:
        raise ValueError(f"{stage} | 실패 {len(failures)}\n" + "\n".join(failures))


def exit_failure(error):
    print(f"실패 | {error}", file=sys.stderr)
    return 1
