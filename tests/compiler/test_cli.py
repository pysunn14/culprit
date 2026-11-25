import json
import subprocess
import sys

import pytest

from .test_check_c2_v2 import PACK, pack, trial
from .test_generate_pipeline import base_logic, generated, logic


def run(module, *args):
    return subprocess.run(
        [sys.executable, "-m", module, *map(str, args)],
        capture_output=True, text=True, check=False,
    )


@pytest.fixture
def authored_case(generated):
    return generated[0]


@pytest.mark.parametrize(("rule", "status"), [(None, 0), ("서술자", 1), ("극중 메타", 1)])
def test_scene_checker_on_synthetic_case(authored_case, tmp_path, rule, status):
    if rule == "서술자":
        authored_case["scenes"][1]["lines"][0] = ["", "등장인물 밖의 음성."]
    elif rule == "극중 메타":
        scene = next(scene for scene in authored_case["scenes"] if not scene.get("at_table"))
        scene["lines"][0][1] = "주사위를 굴려요."
    path = tmp_path / "case.json"
    path.write_text(json.dumps(authored_case, ensure_ascii=False), encoding="utf-8")
    result = run("culprit.compiler.scene_check", path, "--v2", "--pack", PACK, "--base", path)
    assert result.returncode == status, result.stdout + result.stderr
    assert "실패 " in result.stdout and "확인 안 함 " in result.stdout
    if rule:
        assert rule in result.stdout


def test_skeleton_and_comparison_on_synthetic_case(authored_case, tmp_path):
    path = tmp_path / "case.json"
    path.write_text(json.dumps(authored_case, ensure_ascii=False), encoding="utf-8")
    result = run("culprit.compiler.skeleton", path, "--v2", "--pack", PACK)
    assert result.returncode == 0, result.stderr
    slots = json.loads(result.stdout)
    assert [slot["id"] for slot in slots] == [scene["slot"] for scene in authored_case["scenes"]]
    assert {ref for slot in slots for ref in slot["introduce"] if ref.startswith("b")} == set(authored_case["roles"])

    from .compare import comparison

    report = comparison(authored_case, slots)
    assert all(scene["title"] in report for scene in authored_case["scenes"])


def test_public_verify_accepts_sample_and_compiler_logic(logic, tmp_path):
    sample = PACK.with_name("sample")
    result = run("culprit.cli", "verify", sample / "story.json", "--pack", sample)
    assert result.returncode == 0, result.stdout + result.stderr

    path = tmp_path / "logic.json"
    path.write_text(json.dumps(logic, ensure_ascii=False), encoding="utf-8")
    result = run("culprit.cli", "verify", path, "--pack", PACK, "--stage", "logic", "--v2")
    assert result.returncode == 0, result.stdout + result.stderr


def test_public_generate_previews_four_debates_by_default(tmp_path):
    out = tmp_path / "case.json"
    result = run("culprit.cli", "generate", "--pack", PACK, "--out", out, "--stop-after", "logic", "--slo", "--dry-run")
    assert result.returncode == 0, result.stdout + result.stderr
    assert '"debate_count": 4' in result.stdout
    assert not out.exists()


def test_public_rewrite_lists_targets_and_previews_only_one_section(authored_case, tmp_path):
    path = tmp_path / "case.json"
    path.write_text(json.dumps(authored_case, ensure_ascii=False), encoding="utf-8")
    result = run("culprit.cli", "rewrite-trial", path, "--pack", PACK, "--list-paths")
    assert result.returncode == 0 and "debates[0].bridge" in result.stdout
    result = run("culprit.cli", "rewrite-scenes", path, "--pack", PACK, "--list-slots")
    assert result.returncode == 0 and "investigation-1" in result.stdout
    out = tmp_path / "scenes.json"
    result = run("culprit.cli", "rewrite-scenes", path, "--pack", PACK, "--only", "investigation-1",
                 "--dry-run", "--out", out)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "investigation-1" in result.stdout and "=== intro-discovery" not in result.stdout
    assert not out.exists()
