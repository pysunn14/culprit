from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "audit_release.py"
SPEC = spec_from_file_location("audit_release", SCRIPT)
audit_release = module_from_spec(SPEC)
SPEC.loader.exec_module(audit_release)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "release"
    root.mkdir()
    (root / "src").mkdir()
    (root / "src" / "entry.py").write_text("VALUE = 1\n")
    (root / "LICENSE").write_text("MIT License\n")
    return root


def test_clean_checkout_and_external_denylist(repo, tmp_path, capsys):
    denylist = tmp_path / "private-rules"
    denylist.write_text("# local audit rules\nprivate label\nregex:fixture_[0-9]+\n")
    args = ["--repo", str(repo), "--denylist", str(denylist)]
    assert audit_release.main(args) == 0
    assert "2 files" in capsys.readouterr().out

    (repo / "src" / "fixture_42.py").write_text("VALUE = 'Private Label'\n")
    assert audit_release.main(args) == 1
    errors = capsys.readouterr().err
    assert "external denylist line 2" in errors and "external denylist line 3" in errors
    assert "fixture_42" not in errors and "Private Label" not in errors


@pytest.mark.parametrize(("content", "rule"), [
    ("s" + "k-example", "API key prefix"),
    ("e" + "yJexample.payload", "JWT"),
    ("oai" + "app_example", "application credential prefix"),
    ("Bea" + "rer example-token", "literal authorization header"),
    ("/" + "Users" + "/example", "macOS home path"),
    ("C:" + "\\" + "Users" + "\\" + "example", "Windows home path"),
    ("C:" + "\\" * 2 + "Users" + "\\" * 2 + "example", "Windows home path"),
    ("Launch" + "Agent", "local service configuration"),
    ("person@" + "gmail.com", "personal mail domain"),
    ("person@" + "googlemail.com", "personal mail domain"),
    ("person@" + "hotmail.com", "personal mail domain"),
    ("person@" + "outlook.com", "personal mail domain"),
    ("person@" + "icloud.com", "personal mail domain"),
    ("person@" + "yahoo.com", "personal mail domain"),
    ("person@" + "naver.com", "personal mail domain"),
    ("person@" + "daum.net", "personal mail domain"),
    ("person@" + "proton.me", "personal mail domain"),
    ("person@" + "protonmail.com", "personal mail domain"),
])
def test_builtins_report_rule_without_printing_private_text(repo, capsys, content, rule):
    (repo / "src" / "entry.py").write_text(content)
    assert audit_release.main(["--repo", str(repo)]) == 1
    errors = capsys.readouterr().err
    assert f"matched {rule}" in errors and content not in errors


@pytest.mark.parametrize(("name", "data"), [
    ("formal/toolchain", b"leanprover/lean4:v4.36.0"),
    ("formal/Culprit.olean", b"compiled data"),
    ("benchmarks/notes.txt", b"notes"),
    ("paper/manuscript.tex", b"source"),
    ("paper/references.bib", b"source"),
    ("paper/culprit.pdf", b"plain text"),
    ("docs/culprit.pdf", b"%PDF-1.7"),
    ("content/sample/audio.mp3", b"ID3"),
    ("content/manor/audio.wav", b"RIFF"),
    ("src/trace.log", b"debug"),
    ("src/events.jsonl", b"{}"),
    ("src/credentials.json", b"{}"),
    ("src/.env", b"EXAMPLE=1"),
    ("src/entry.py", b"\0"),
    ("content/sample/image.png", b"not an image"),
    ("src/culprit/web/fonts/unlisted.woff2", b"wOF2"),
])
def test_rejects_unlisted_outputs_and_disguised_binaries(repo, name, data):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    findings, _ = audit_release.audit(repo, None, False)
    assert any(name in finding for finding in findings)


def test_approved_binary_locations_and_symlink_detection(repo):
    for name, data in [
        ("content/sample/items/key.png", b"\x89PNG\r\n\x1a\n"),
        ("src/culprit/web/fonts/Galmuri14.woff2", b"wOF2"),
    ]:
        path = repo / name
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
    assert audit_release.audit(repo, None, False) == ([], 4)
    (repo / "src" / "alias.py").symlink_to("entry.py")
    findings, _ = audit_release.audit(repo, None, False)
    assert any("alias.py" in finding and "not a regular file" in finding for finding in findings)


def test_verification_artifacts_and_local_lean_build(repo):
    files = {
        "formal/Culprit.lean": b"import Culprit.ASP\n",
        "formal/lakefile.toml": b'name = "Culprit"\n',
        "formal/lake-manifest.json": b"{}\n",
        "formal/lean-toolchain": b"leanprover/lean4:v4.36.0\n",
        "formal/.lake/build/Culprit.olean": b"\0",
        "benchmarks/run.py": b"pass\n",
        "benchmarks/results/frozen.json": b"{}\n",
        "benchmarks/README.md": b"# Benchmarks\n",
        "paper/README.md": b"# Paper\n",
        "paper/culprit.pdf": b"%PDF-1.7\n\0",
    }
    for name, data in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    assert audit_release.audit(repo, None, False) == ([], 11)
    assert audit_release.allowed_type("formal/.lake/build/Culprit.olean") is None


def test_invalid_and_internal_denylist_fail(repo, tmp_path, capsys):
    denylist = tmp_path / "rules"
    denylist.write_text("regex: [\n")
    assert audit_release.main(["--repo", str(repo), "--denylist", str(denylist)]) == 1
    assert "Invalid denylist rule at line 1" in capsys.readouterr().err
    denylist = repo / "rules.txt"
    denylist.touch()
    assert audit_release.main(["--repo", str(repo), "--denylist", str(denylist)]) == 1
    assert "outside the repository" in capsys.readouterr().err


def test_git_checks_working_index_history_and_orphan_blobs(repo, tmp_path, monkeypatch):
    (repo / ".git").mkdir()
    denylist = tmp_path / "rules"
    denylist.write_text("fixture private content\n")
    metadata_command = (
        "log", "--all", "-z", "--encoding=UTF-8", "--no-show-signature",
        "--format=%an%x00%ae%x00%cn%x00%ce%x00%B",
    )
    commands = {
        ("ls-files", "--stage", "-z"): b"100644 staged 0\tsrc/entry.py\0",
        ("rev-list", "--all"): b"revision\n",
        ("rev-list", "--count", "--all"): b"2\n",
        metadata_command: (
            b"Release Author\0contributor@" + b"gmail.com\0Release Committer\0committer@example.org\0Release\n\0"
        ),
        ("ls-tree", "-rz", "revision"): b"100644 blob old\tsrc/entry.py\0",
        ("cat-file", "blob", "staged"): b"fixture private content",
        ("cat-file", "blob", "old"): b"fixture private content",
        ("cat-file", "--batch-all-objects", "--batch-check=%(objectname) %(objecttype)"): b"old blob\nstaged blob\nloose blob\n",
        ("cat-file", "blob", "loose"): b"fixture private content",
    }
    monkeypatch.setattr(audit_release, "git", lambda path, *command: commands[command])
    findings, count = audit_release.audit(repo, denylist, True)
    assert count == 2
    assert any("Git index" in item and "external denylist" in item for item in findings)
    assert any("Git history" in item and "external denylist" in item for item in findings)
    assert any("Git blob loose" in item and "external denylist" in item for item in findings)
    assert "Git history: expected 1 commit, found 2" in findings
    assert "Git history: author email uses a personal domain" in findings

    for oid in ("staged", "old", "loose"):
        commands["cat-file", "blob", oid] = b"VALUE = 1"
    commands["rev-list", "--count", "--all"] = b"1\n"
    commands[metadata_command] = b"Release Author\0author@example.org\0Release Committer\0committer@example.org\0Release\n\0"
    assert audit_release.audit(repo, denylist, True) == ([], 2)


def test_single_commit_with_no_history_fails(repo):
    findings, _ = audit_release.audit(repo, None, True)
    assert findings == ["Git history: repository has no Git metadata"]


@pytest.fixture
def git_repo(repo):
    audit_release.git(repo, "init", "--initial-branch=release", "--template=")
    return repo


def commit(
    repo, *, author="Release Author <author@example.org>",
    committer_name="Release Committer", committer_email="committer@example.org", message="Release",
):
    audit_release.git(
        repo, "-c", f"user.name={committer_name}", "-c", f"user.email={committer_email}",
        "-c", "commit.gpgSign=false", "-c", "core.hooksPath=/dev/null",
        "commit", "--allow-empty", "--author", author, "-m", message,
    )


def test_external_denylist_scans_git_metadata_on_all_branches(git_repo, tmp_path, capsys):
    commit(git_repo)
    audit_release.git(git_repo, "checkout", "-b", "other")
    secrets = {
        "author name": "Private Author",
        "author email": "private-author@example.org",
        "committer name": "Private Committer",
        "committer email": "private-committer@example.org",
        "commit message": "private message detail",
    }
    commit(
        git_repo,
        author=f"{secrets['author name']} <{secrets['author email']}>",
        committer_name=secrets["committer name"],
        committer_email=secrets["committer email"],
        message=f"Historical subject\n\nMessage body\n{secrets['commit message']}",
    )
    audit_release.git(git_repo, "checkout", "release")
    denylist = tmp_path / "rules"
    denylist.write_text("\n".join(secrets.values()) + "\n")

    assert audit_release.main(["--repo", str(git_repo)]) == 0
    assert audit_release.main(["--repo", str(git_repo), "--denylist", str(denylist)]) == 1
    errors = capsys.readouterr().err.splitlines()
    for line, (field, value) in enumerate(secrets.items(), 1):
        assert f"Git history {field}: matched external denylist line {line}" in errors
        assert all(value not in error for error in errors)


def test_single_commit_rejects_personal_committer_email(git_repo, capsys):
    email = "committer@" + "protonmail.com"
    commit(git_repo, committer_email=email)

    args = ["--repo", str(git_repo)]
    assert audit_release.main(args) == 1
    errors = capsys.readouterr().err.splitlines()
    assert "Git history committer email: matched personal mail domain" in errors

    assert audit_release.main([*args, "--require-single-commit"]) == 1
    errors = capsys.readouterr().err.splitlines()
    assert "Git history: committer email uses a personal domain" in errors
    assert all(email not in error for error in errors)
