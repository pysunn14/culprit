#!/usr/bin/env python3
"""Audit a release tree, its Git index, commit metadata, and blobs."""

from __future__ import annotations


import argparse
import os
import re
import subprocess
import sys
from itertools import batched
from pathlib import Path, PurePosixPath

TEXT_SUFFIXES = {".css", ".html", ".js", ".json", ".lock", ".md", ".py", ".toml", ".txt"}
ROOT_FILES = {".gitignore", "LICENSE", "README.md", "README.ko.md", "pyproject.toml", "uv.lock"}
TEXT_ROOTS = {"docs", "scripts", "src", "tests"}
ARTIFACT_TEXT_SUFFIXES = {
    "formal": {".lean", ".toml", ".json"},
    "benchmarks": {".py", ".json", ".md"},
    "paper": {".md"},
}
LEAN_BUILD_DIR = PurePosixPath("formal/.lake")
WEB_ROOT = PurePosixPath("src/culprit/web")
WEB_ICONS = {
    "apple-touch-icon.png", "icon-16.png", "icon-32.png", "icon-192.png",
    "icon-512.png", "icon-512-maskable.png",
}
PACK_NAMES = {"sample", "manor"}
PACK_IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
PRIVATE_DIRS = {".aws", ".codex", ".git", ".lake", ".local", ".state", ".venv", "__pycache__", "outputs"}
GENERATED_FILES = {"events.jsonl", "request_payload.json", "result.json", "stats.json", "stderr.txt"}
PERSONAL_DOMAINS = {
    "gmail.com", "googlemail.com", "hotmail.com", "outlook.com",
    "icloud.com", "yahoo.com", "naver.com", "daum.net", "proton.me", "protonmail.com",
}
# Fragments keep the detector's source free of the literal evidence it searches for.
BUILTIN_RULES = {
    "API key prefix": r"(?<![\w-])s" + "k-",
    "JWT": r"e" + r"yJ[A-Za-z0-9_-]+\.",
    "application credential prefix": r"oai" + r"app_",
    "literal authorization header": r"(?<![\w-])Bea" + r"rer [A-Za-z0-9._-]+",
    "macOS home path": "/" + "Users" + "/",
    "Windows home path": r"[A-Z]:\\+" + r"Users\\+",
    "local service configuration": "Launch" + "Agent",
    "personal mail domain": r"@(?:" + "|".join(re.escape(domain) for domain in sorted(PERSONAL_DOMAINS)) + ")",
}
BUILTINS = [
    (label, re.compile(pattern, re.IGNORECASE if label not in {"JWT", "literal authorization header"} else 0))
    for label, pattern in BUILTIN_RULES.items()
]


def read_denylist(path: Path | None) -> list[tuple[str, re.Pattern]]:
    """Read one case-insensitive literal or a regex: / re: prefixed expression per line."""
    rules = []
    if path is not None:
        for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            prefix, _, pattern = line.partition(":")
            if prefix in {"regex", "re", "literal"} and ":" in line:
                pattern = pattern.strip()
            else:
                prefix, pattern = "literal", line
            try:
                if not pattern:
                    raise ValueError
                compiled = re.compile(re.escape(pattern) if prefix == "literal" else pattern, re.IGNORECASE)
            except (ValueError, re.error):
                raise ValueError(f"Invalid denylist rule at line {number}") from None
            rules.append((f"external denylist line {number}", compiled))
    return rules


def git(repo: Path, *args: str) -> bytes:
    # Ignore environment overrides that could point Git at another repository or replace historical objects.
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    result = subprocess.run(
        ["git", "--no-replace-objects", "-C", str(repo), *args],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, check=False,
    )
    if result.returncode:
        raise ValueError(f"Git inspection failed ({args[0]})")
    return result.stdout


def git_entries(repo: Path, *command: str) -> list[tuple[str, str, str]]:
    """Return (path, file mode, object id) records from the index or a commit."""
    entries = []
    for record in git(repo, *command).split(b"\0"):
        if record:
            metadata, name = record.split(b"\t", 1)
            fields = metadata.decode("ascii").split()
            oid = fields[1] if command[0] == "ls-files" else fields[2]
            entries.append((os.fsdecode(name), fields[0], oid))
    return entries


def binary_matches(suffix: str, data: bytes) -> bool:
    if suffix == ".pdf":
        return data.startswith(b"%PDF-")
    if suffix == ".png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix in {".jpg", ".jpeg"}:
        return data.startswith(b"\xff\xd8\xff")
    if suffix == ".gif":
        return data.startswith((b"GIF87a", b"GIF89a"))
    if suffix == ".webp":
        return data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    return suffix == ".woff2" and data.startswith(b"wOF2")


def allowed_type(name: str) -> str | None:
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in PRIVATE_DIRS or part in {".", ".."} for part in path.parts):
        return None
    lower = path.name.lower()
    if (lower.startswith((".env", "credentials")) or lower in GENERATED_FILES
            or lower in {".ds_store", "auth.json", "host.json"}):
        return None
    if name in ROOT_FILES:
        return "text"
    if path == PurePosixPath("formal/lean-toolchain"):
        return "text"
    if len(path.parts) >= 2:
        root = path.parts[0]
        if path.suffix in ARTIFACT_TEXT_SUFFIXES.get(root, ()):
            return "text"
        if root == "paper" and path.suffix == ".pdf":
            return ".pdf"
    is_pack = len(path.parts) >= 3 and path.parts[0] == "content" and path.parts[1] in PACK_NAMES
    if path == WEB_ROOT / "fonts/Galmuri14.woff2":
        return path.suffix
    if path.parent == WEB_ROOT / "icons" and path.name in WEB_ICONS:
        return ".png"
    if is_pack and path.suffix in PACK_IMAGES:
        return path.suffix
    if (is_pack or (len(path.parts) >= 2 and path.parts[0] in TEXT_ROOTS)) and path.suffix in TEXT_SUFFIXES:
        return "text"
    return None


def audit(repo: Path, denylist: Path | None, require_single_commit: bool) -> tuple[list[str], int]:
    problems = set()
    if denylist is not None and denylist.resolve().is_relative_to(repo):
        raise ValueError("The denylist must be outside the repository")
    rules = [*BUILTINS, *read_denylist(denylist)]

    def scan(where: str, value: str) -> None:
        for label, pattern in rules:
            if pattern.search(value):
                problems.add(f"{where}: matched {label}")

    def display(name: str) -> str:
        # Avoid echoing a credential found in a filename.
        if any(pattern.search(name) for _, pattern in rules):
            return "<redacted path>"
        return ascii(name)

    def inspect(where: str, name: str, data: bytes) -> None:
        kind = allowed_type(name)
        if kind is None:
            problems.add(f"{where}: path or extension is not allowed")
        elif kind == "text":
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                problems.add(f"{where}: text file is not UTF-8")
            if any(value < 32 and value not in (9, 10, 12, 13) for value in data):
                problems.add(f"{where}: text file contains binary data")
        elif not binary_matches(kind, data):
            problems.add(f"{where}: file does not match its allowed binary format")
        scan(where, name)
        scan(where, data.decode("utf-8", errors="replace"))

    if not repo.is_dir():
        raise ValueError("Repository directory does not exist")
    names = set()
    lean_build = repo / LEAN_BUILD_DIR
    for directory, dirs, files in os.walk(repo):
        if Path(directory) == repo and ".git" in dirs:
            dirs.remove(".git")
        if Path(directory) == lean_build.parent and lean_build.name in dirs and not lean_build.is_symlink():
            # Generated builds are skipped on disk. Any indexed or historical entry is still rejected.
            dirs.remove(lean_build.name)
        for leaf in (*files, *(name for name in dirs if (Path(directory) / name).is_symlink())):
            path = (Path(directory) / leaf).relative_to(repo).as_posix()
            if path != ".git":
                names.add(path)
    if (repo / ".git").exists():
        staged = git_entries(repo, "ls-files", "--stage", "-z")
        names.update(name for name, _, _ in staged)
        commits = git(repo, "rev-list", "--all").decode("ascii").splitlines()
        if require_single_commit:
            count = int(git(repo, "rev-list", "--count", "--all"))
            if count != 1:
                problems.add(f"Git history: expected 1 commit, found {count}")
        # NULs delimit fields and commits so multiline messages stay intact.
        metadata = git(
            repo, "log", "--all", "-z", "--encoding=UTF-8", "--no-show-signature",
            "--format=%an%x00%ae%x00%cn%x00%ce%x00%B",
        ).decode("utf-8", errors="replace")
        fields = ("author name", "author email", "committer name", "committer email", "commit message")
        for values in batched(metadata.split("\0")[:-1], len(fields), strict=True):
            for field, value in zip(fields, values):
                scan(f"Git history {field}", value)
                if require_single_commit and field in {"author email", "committer email"}:
                    domain = value.rpartition("@")[2].lower()
                    if any(domain == item or domain.endswith("." + item) for item in PERSONAL_DOMAINS):
                        problems.add(f"Git history: {field} uses a personal domain")
        indexed = dict.fromkeys(staged, "index")
        for commit in commits:
            for entry in git_entries(repo, "ls-tree", "-rz", commit):
                indexed.setdefault(entry, "history")
        checked_blobs = set()
        for (name, mode, oid), source in sorted(indexed.items()):
            where = f"Git {source} {display(name)}"
            if mode not in {"100644", "100755"}:
                scan(where, name)
                problems.add(f"{where}: entry is not a regular file")
                continue
            inspect(where, name, git(repo, "cat-file", "blob", oid))
            checked_blobs.add(oid)
        objects = git(repo, "cat-file", "--batch-all-objects", "--batch-check=%(objectname) %(objecttype)")
        for row in objects.decode("ascii").splitlines():
            oid, kind = row.split()
            if kind == "blob" and oid not in checked_blobs:
                data = git(repo, "cat-file", "blob", oid)
                scan(f"Git blob {oid}", data.decode("utf-8", errors="replace"))
    elif require_single_commit:
        problems.add("Git history: repository has no Git metadata")

    for name in sorted(names):
        path = repo / name
        where = f"File {display(name)}"
        # A tracked file can be absent from the working tree. Its index blob was still inspected.
        if not path.exists() and not path.is_symlink():
            continue
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(repo):
            scan(where, name)
            problems.add(f"{where}: entry is not a regular file inside the repository")
            continue
        inspect(where, name, path.read_bytes())

    return sorted(problems), len(names)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True, help="Root of the release tree")
    parser.add_argument("--denylist", type=Path, help="External file of literals and regex: rules")
    parser.add_argument(
        "--require-single-commit", action="store_true",
        help="Require one commit and reject personal author and committer email domains",
    )
    args = parser.parse_args(argv)
    try:
        problems, count = audit(args.repo.resolve(), args.denylist, args.require_single_commit)
    except (OSError, ValueError) as exc:
        print(f"Release audit could not run ({type(exc).__name__ if isinstance(exc, OSError) else exc})", file=sys.stderr)
        return 1
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print(f"Release audit failed with {len(problems)} findings.", file=sys.stderr)
        return 1
    print(f"Release audit passed for {count} files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
