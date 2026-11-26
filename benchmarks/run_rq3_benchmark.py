#!/usr/bin/env python3
"""Run the paired RQ3 synthesis benchmark with Culprit and SIWC."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from fcntl import LOCK_EX, LOCK_NB, flock
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from threading import Event
from time import monotonic

from rq3_protocol import EFFORT, MODEL

BENCH = Path(__file__).resolve().parent
REPO_ROOT = BENCH.parent
DEFAULT_PACK = REPO_ROOT / "content/manor"
STATE_ROOT = Path(gettempdir()) / "culprit-bench/rq3"
RESULTS = STATE_ROOT / "results_rq3.json"
MAX_WORKERS = 8
MAX_BUDGET = 5
HEARTBEAT_S = 15

# Freeze the input order before the first live call. These prompts use independent motifs
# outside the prior pilot's storm, greenhouse, garden, wine cellar, and staged intruder.
THEMES = (
    "은퇴한 활자 장인의 마지막 교정쇄에 한 단어만 거꾸로 찍혀 있다.",
    "도자기 품평회가 끝난 뒤 같은 유약을 쓴 두 접시의 감정 결과가 서로 다르다.",
    "현악기 감정 날 한 악기의 수리 흔적이 보증서의 설명과 어긋난다.",
    "옛 지도를 복원하던 중 같은 삽화가 서로 다른 축척으로 인쇄되어 있다.",
    "향료 경매에서 감정인이 선택한 시향지의 냄새가 낙찰 목록과 맞지 않는다.",
    "옛 사진 정리 모임에서 단체 사진 한 장의 그림자만 다른 방향으로 뻗어 있다.",
    "도서 기증식을 앞두고 제본 양식이 같은 책 두 권의 쪽수만 어긋난다.",
    "자수 전시회에서 한 작품의 뒷면에 완성된 도안과 맞지 않는 실밥이 보인다.",
    "보드게임 시연이 끝난 뒤 같은 수를 기록한 두 기보에 서로 다른 말이 남아 있다.",
    "석고 모형 전시 준비 중 한 틀에서 나온 두 모형에 서로 다른 흠집이 발견된다.",
    "종이 공예 심사에서 우승작의 접힌 면 안쪽에 출품 목록에 없는 무늬가 드러난다.",
    "손님들에게 나눠 주기로 한 초대장 중 한 장에만 직인이 두 번 찍혀 있다.",
    "직물 감정회에서 한 옷감의 염색 견본과 실제 안감 색이 서로 다르다.",
    "낡은 가구를 복원하던 중 서랍의 손잡이 아래에서 연마되지 않은 면이 드러난다.",
    "시 낭독 모임이 끝난 뒤 낭독 순서표의 한 인용문이 배포된 원고와 다르다.",
    "옛 악보를 정리하던 중 합주 파트 한 장에만 되돌아가는 표시가 추가되어 있다.",
    "필기구 감정에서 같은 잉크로 썼다는 두 서명이 종이 위에서 다르게 번져 있다.",
    "책 갈피를 모으는 전시에서 같은 묶음의 갈피 두 장에 서로 다른 압화 자국이 남아 있다.",
    "복원할 시계의 문자판에서 한 숫자의 표면만 마모가 거의 없다.",
    "수채화 감정이 끝난 뒤 같은 풍경을 그린 두 그림에서 한 사물만 빠져 있다.",
    "다과 시식회에서 같은 조리법을 쓴 두 반죽의 결이 달라진 이유를 두고 의견이 갈린다.",
    "수집품 교환 모임에서 한 동전의 가장자리 홈이 감정 명세의 수와 다르다.",
    "광물 표본을 인수하는 날 표본 하나가 지난 조사 때와 다른 면에서 빛을 반사한다.",
    "소품 제작 발표회에서 연습 모형 하나의 받침에만 제작자의 표시가 반대로 찍혀 있다.",
)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Paired protocol: 3 debates, SLO with zero-evidence and agree required.",
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="validate the real contracts and run an isolated mock benchmark without SIWC")
    parser.add_argument("--limit", type=int, default=len(THEMES), metavar="N", help="schedule the first N themes (1–24)")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, metavar="N", help="concurrent themes (1–8, default 8)")
    parser.add_argument("--budget", type=int, default=MAX_BUDGET, metavar="B", help="repair calls per policy (0–5, default 5)")
    parser.add_argument("--model", default=MODEL, help="SIWC model ID (default: %(default)s)")
    parser.add_argument("--effort", default=EFFORT, help="SIWC reasoning effort (default: %(default)s)")
    parser.add_argument("--pack", type=Path, default=DEFAULT_PACK, help="Content pack (default: bundled manor)")
    parser.add_argument("--state-dir", type=Path, default=STATE_ROOT, help="checkpoint directory (default: %(default)s)")
    parser.add_argument("--out", type=Path, default=RESULTS, help="results JSON path (default: %(default)s)")
    parser.add_argument("--resume", action="store_true", help="continue the existing run with the same protocol inputs")
    args = parser.parse_args(argv)
    for flag, lower, upper in (("limit", 1, len(THEMES)), ("workers", 1, MAX_WORKERS), ("budget", 0, MAX_BUDGET)):
        if not lower <= getattr(args, flag) <= upper:
            parser.error(f"--{flag} must be in [{lower}, {upper}]")
    return args


def protocol_signature(adapters, budget, *, model=MODEL, effort=EFFORT, pack_dir=DEFAULT_PACK):
    import rq3_casegen as c

    # Include working sources and the selected pack inputs so edited runs cannot silently resume.
    source = Path(c.synthesis.__file__).resolve().parents[1]
    paths = (sorted(BENCH.glob("rq3_*.py")) + [Path(__file__).resolve(), source / "compiler/shape.json"]
             + sorted(source.rglob("*.py")) + [pack_dir / "pack.json", pack_dir / "table_setting.json", REPO_ROOT / "uv.lock"])
    digest = hashlib.sha256()
    digest.update(json.dumps([THEMES, model, effort, c.DEBATES, c.REQUIREMENTS, budget]).encode())
    for path in paths:
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    for adapter in adapters:
        digest.update(hashlib.sha256(json.dumps((adapter.context, adapter.schemas), sort_keys=True).encode()).digest())
    return {"sha256": digest.hexdigest(), "repair_budget": budget}


@contextmanager
def run_lock(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = root.stat()
    if root.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise RuntimeError("the checkpoint directory is not private to the current user")
    with (root / ".run.lock").open("a", encoding="utf-8") as lock:
        flock(lock, LOCK_EX | LOCK_NB)
        yield


def init_run(root, signature, resume, *, out_path=RESULTS):
    from rq3_engine import atomic_json, read_json

    manifest_path = root / "manifest.json"
    manifest = read_json(manifest_path)
    if manifest is None:
        if any(root.glob("theme_*")) or out_path.exists():
            raise RuntimeError("existing state or results have no matching run manifest")
        atomic_json(manifest_path, signature)
    elif not resume:
        raise RuntimeError("checkpoints already exist; specify --resume")
    elif manifest != signature:
        raise RuntimeError("checkpoint protocol differs from the current sources or run configuration")


def progress(done, total, started, *, heartbeat=False):
    width = 20
    filled = width * done // total
    bar = "#" * filled + "-" * (width - filled)
    suffix = " · 진행 중" if heartbeat else ""
    print(f"[{bar}] {done}/{total} · {monotonic() - started:.0f}초{suffix}", flush=True)


def run_workers(root, args, adapters, model, stop):
    from rq3_casegen import RequestRejected, StopRequested, siwc
    from rq3_engine import UncertainCall, run_theme

    started = monotonic()
    completed = 0
    failures = 0
    interrupted = False
    with ThreadPoolExecutor(max_workers=args.workers, thread_name_prefix="rq3") as pool:
        pending = {pool.submit(run_theme, root, index, args.budget, adapter, model): index
                   for index, adapter in enumerate(adapters[:args.limit], start=1)}
        progress(0, args.limit, started)
        while pending:
            try:
                done, _ = wait(pending, timeout=HEARTBEAT_S, return_when=FIRST_COMPLETED)
                if not done:
                    progress(completed, args.limit, started, heartbeat=True)
                for future in done:
                    index = pending.pop(future)
                    if future.cancelled():
                        continue
                    try:
                        future.result()
                    except StopRequested:
                        continue
                    except Exception as error:
                        # Error details from synthesis and provider streams can contain pack data.
                        summary = str(error) if isinstance(error, (UncertainCall, RequestRejected)) else type(error).__name__
                        if isinstance(error, siwc.SIWCError):
                            status = error.status
                            summary = f"SIWC HTTP {status}" if status else f"SIWC {error.code or 'stream error'}"
                        print(f"T{index:02d} · 실행 중단 · {summary}", file=sys.stderr, flush=True)
                        failures += 1
                        if not isinstance(error, UncertainCall):
                            stop.set()
                            for queued in pending:
                                queued.cancel()
                    else:
                        completed += 1
                        progress(completed, args.limit, started)
            except KeyboardInterrupt:
                interrupted = True
                stop.set()
                for queued in pending:
                    queued.cancel()
                print("새 호출을 중단했습니다. 진행 중인 호출의 체크포인트를 저장합니다.", file=sys.stderr, flush=True)
    return 130 if interrupted else int(bool(failures))


class DryRunModel:
    def __init__(self, model, effort):
        self.model = model
        self.effort = effort

    def prepare(self, plan):
        from rq3_casegen import responses_payload

        payload = responses_payload(plan, model=self.model, effort=self.effort)
        if (payload["model"] != self.model or payload["reasoning"] != {"effort": self.effort}
                or payload["tools"] != [] or payload["tool_choice"] != "none"
                or payload["store"] is not False or payload["text"]["format"]["strict"] is not True):
            raise ValueError("unexpected SIWC request settings")
        return None

    @staticmethod
    def send(_prepared):
        return "{}", {"input_tokens": 0, "output_tokens": 0, "reasoning_output_tokens": 0}


def dry_run(args, adapters):
    from rq3_casegen import synthesis, validate_schema
    from rq3_engine import BLUEPRINT_ATTEMPTS, completed_row, run_theme
    from rq3_metrics import aggregate

    model = DryRunModel(args.model, args.effort)
    for adapter in adapters:
        for schema in adapter.schemas:
            validate_schema(schema)
            model.prepare(("", schema, {}))
            if not synthesis.schema_failures({}, schema):
                raise ValueError("malformed response was accepted")
    with TemporaryDirectory(prefix="culprit-rq3-dry-") as directory:
        root = Path(directory)
        status = run_workers(root, args, adapters, model, Event())
        if status:
            return status
        rows = [completed_row(root, index) for index in range(1, args.limit + 1)]
        if any(row is None or row["stage1a_passed"] or row["stage1a_calls"] != BLUEPRINT_ATTEMPTS for row in rows):
            raise ValueError("unexpected mock blueprint outcome")
        if args.resume:
            for index, row in enumerate(rows, start=1):
                if run_theme(root, index, args.budget, adapters[index - 1], None) != row:
                    raise ValueError("resumed checkpoints changed the mock results")
        report = aggregate(rows, budget=args.budget, planned=len(THEMES), model=args.model, effort=args.effort)
        json.dumps(report, allow_nan=False)
    print(f"모의 실행 완료 · 계약 {len(adapters) * 4}개 · 모의 주제 {len(rows)}개 · SIWC 호출 0회", flush=True)
    return 0


def main(argv=None):
    args = parse_args(argv)
    from rq3_casegen import Casegen, Siwc, synthesis
    from rq3_engine import atomic_json, completed_row
    from rq3_metrics import aggregate

    if len(THEMES) != 24 or len(set(THEMES)) != 24:
        raise ValueError("expected exactly 24 distinct frozen themes")
    pack = synthesis.load_pack(args.pack)
    if synthesis.verify_board(pack).issues:
        print("콘텐츠 팩 말판 검증 실패", file=sys.stderr)
        return 1
    adapters = [Casegen(pack, theme) for theme in THEMES]
    if args.dry_run:
        return dry_run(args, adapters)

    root = args.state_dir
    protocol = {"model": args.model, "effort": args.effort}
    try:
        with run_lock(root):
            signature = protocol_signature(adapters, args.budget, pack_dir=args.pack, **protocol)
            init_run(root, signature, args.resume, out_path=args.out)
            stop = Event()
            status = run_workers(root, args, adapters, Siwc(stop, **protocol), stop)
            refreshed_adapters = [Casegen(synthesis.load_pack(args.pack), THEMES[0]), *adapters[1:]]
            if protocol_signature(refreshed_adapters, args.budget, pack_dir=args.pack, **protocol) != signature:
                raise RuntimeError("benchmark inputs changed during the run")
            rows = [row for index in range(1, len(THEMES) + 1) if (row := completed_row(root, index)) is not None]
            if rows:
                atomic_json(args.out, aggregate(rows, budget=args.budget, planned=len(THEMES), **protocol))
            return status
    except BlockingIOError:
        print("같은 체크포인트를 사용하는 RQ3 실행이 진행 중입니다.", file=sys.stderr)
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
