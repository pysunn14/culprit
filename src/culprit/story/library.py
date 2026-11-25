"""Official chapter order and the player's saved progress and custom cases."""

import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from fcntl import LOCK_EX, flock
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator

from ..llm import _home
from ..pack import LoadedPack
from .case import StoryCase, load_story

SLUG_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$"
Slug = Annotated[str, StringConstraints(strict=True, pattern=SLUG_PATTERN)]
SLUG = TypeAdapter(Slug)


class LockedChapter(ValueError):
    pass


class EntryNotFound(ValueError):
    pass


class ChapterEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: Slug
    number: int = Field(ge=1, strict=True)
    title: str = Field(min_length=1)
    file: str = Field(min_length=1)
    scenario_art: str | None = None
    subtitle: str = ""


class ChapterCatalog(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    directory: Path = Field(exclude=True)
    chapters: tuple[ChapterEntry, ...] = Field(min_length=1)

    @classmethod
    def load(cls, pack: LoadedPack) -> "ChapterCatalog | None":
        directory = pack.directory.resolve() / "chapters"
        index = directory / "index.json"
        if not index.exists() and not index.is_symlink():
            return None
        if directory.is_symlink() or not index.resolve().is_relative_to(directory):
            raise ValueError("chapter index must be inside the pack's chapters directory")
        data = json.loads(index.read_text(encoding="utf-8"))
        content = data if isinstance(data, dict) else {"chapters": data}
        if "directory" in content:
            raise ValueError("chapter index must use the pack's chapters directory")
        return cls.model_validate({**content, "directory": directory})

    @model_validator(mode="after")
    def validate_chapters(self):
        if len({entry.id for entry in self.chapters}) != len(self.chapters):
            raise ValueError("chapter IDs must be unique")
        if len({entry.number for entry in self.chapters}) != len(self.chapters):
            raise ValueError("chapter numbers must be unique")
        for entry in self.chapters:
            self.path_for(entry)
        ordered = tuple(sorted(self.chapters, key=lambda entry: entry.number))
        object.__setattr__(self, "chapters", ordered)
        return self

    def path_for(self, entry: ChapterEntry) -> Path:
        relative = Path(entry.file)
        if relative.is_absolute() or ".." in relative.parts or "\\" in entry.file or "\0" in entry.file:
            raise ValueError(f"chapter {entry.id}: file must be relative to chapters")
        path = (self.directory / relative).resolve()
        if not path.is_relative_to(self.directory) or not path.is_file() or path == self.directory / "index.json":
            raise ValueError(f"chapter {entry.id}: {entry.file!r} is not a case file inside chapters")
        return path


class ActiveEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["chapter", "custom", "standalone"]
    id: Slug
    label: str


class Completion(BaseModel):
    cleared_at: datetime
    best_elapsed_ms: int = Field(ge=0, strict=True)


class CustomEntry(BaseModel):
    id: Slug
    title: str
    scenario_art: str | None
    created_at: datetime


COMPLETIONS = TypeAdapter(dict[Slug, Completion])
CUSTOM_INDEX = TypeAdapter(dict[Slug, CustomEntry])


def _read_index(path: Path, schema: TypeAdapter) -> dict:
    try:
        return schema.validate_json(path.read_bytes())
    except FileNotFoundError:
        return {}


@contextmanager
def _write_lock(index: Path) -> Iterator[None]:
    index.parent.mkdir(parents=True, exist_ok=True)
    with index.with_suffix(".lock").open("a") as lock:
        flock(lock, LOCK_EX)
        yield


def _atomic_write(path: Path, data: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as pending:
        temp = Path(pending.name)
        try:
            pending.write(data)
            pending.flush()
            os.fsync(pending.fileno())
            pending.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


class ProgressStore:
    def __init__(self, state_dir: Path, pack_slug: str):
        self.path = state_dir / "progress" / f"{SLUG.validate_python(pack_slug)}.json"

    def read(self) -> dict[str, Completion]:
        return _read_index(self.path, COMPLETIONS)

    def record_clear(self, chapter_id: str, elapsed_ms: int) -> None:
        chapter_id = SLUG.validate_python(chapter_id)
        with _write_lock(self.path):
            progress = self.read()
            previous = progress.get(chapter_id)
            if previous is not None and previous.best_elapsed_ms <= elapsed_ms:
                return
            progress[chapter_id] = Completion(
                cleared_at=previous.cleared_at if previous else datetime.now(timezone.utc),
                best_elapsed_ms=elapsed_ms,
            )
            _atomic_write(self.path, COMPLETIONS.dump_json(progress, indent=2))


class CustomStore:
    def __init__(self, state_dir: Path, pack_slug: str, pack: LoadedPack):
        self.directory = state_dir / "custom" / SLUG.validate_python(pack_slug)
        self.index = self.directory / "index.json"
        self.pack = pack

    def list_custom(self) -> list[dict]:
        return [entry.model_dump(mode="json") for entry in _read_index(self.index, CUSTOM_INDEX).values()]

    def import_case(self, payload: dict) -> dict:
        case = StoryCase.model_validate(payload)
        case.validate_pack(self.pack)
        encoded = case.model_dump_json().encode()
        ident = sha256(encoded).hexdigest()
        with _write_lock(self.index):
            entries = _read_index(self.index, CUSTOM_INDEX)
            entry = entries.get(ident)
            if entry is None:
                entry = CustomEntry(id=ident, title=case.title, scenario_art=case.scenario_art,
                                    created_at=datetime.now(timezone.utc))
                _atomic_write(self.directory / f"{ident}.json", encoded)
                entries[ident] = entry
                _atomic_write(self.index, CUSTOM_INDEX.dump_json(entries, indent=2))
        return entry.model_dump(mode="json")

    def load_case(self, custom_id: str) -> StoryCase:
        custom_id = SLUG.validate_python(custom_id)
        with _write_lock(self.index):
            if custom_id not in _read_index(self.index, CUSTOM_INDEX):
                raise EntryNotFound(f"unknown custom story: {custom_id}")
            path = self.directory / f"{custom_id}.json"
            if path.is_symlink():
                raise ValueError("custom story must be a saved file inside the custom directory")
            case = load_story(path)
            case.validate_pack(self.pack)
            return case

    def delete_case(self, custom_id: str) -> None:
        custom_id = SLUG.validate_python(custom_id)
        with _write_lock(self.index):
            entries = _read_index(self.index, CUSTOM_INDEX)
            if custom_id in entries:
                del entries[custom_id]
                _atomic_write(self.index, CUSTOM_INDEX.dump_json(entries, indent=2))
            # The index is authoritative. A retry can remove a file left behind after the index was saved.
            if re.fullmatch(r"[0-9a-f]{64}", custom_id):
                (self.directory / f"{custom_id}.json").unlink(missing_ok=True)


class StoryLibrary:
    def __init__(self, pack: LoadedPack, catalog: ChapterCatalog, state_dir: Path | None = None):
        self.pack = pack
        self.catalog = catalog
        state_dir = _home() if state_dir is None else Path(state_dir)
        name = pack.directory.resolve().name
        slug = name if re.fullmatch(SLUG_PATTERN, name) else sha256(name.encode()).hexdigest()
        self.progress = ProgressStore(state_dir, slug)
        self.custom = CustomStore(state_dir, slug, pack)

    @classmethod
    def load(cls, pack: LoadedPack, state_dir: Path | None = None) -> "StoryLibrary | None":
        catalog = ChapterCatalog.load(pack)
        return cls(pack, catalog, state_dir) if catalog is not None else None

    def _chapters_with_progress(self):
        progress = self.progress.read()
        previous = None
        for entry in self.catalog.chapters:
            yield entry, previous is None or previous in progress, progress.get(entry.id)
            previous = entry.id

    def select(self, kind: str, ident: str) -> tuple[StoryCase, ActiveEntry]:
        ident = SLUG.validate_python(ident)
        if kind == "custom":
            case = self.custom.load_case(ident)
            return case, ActiveEntry(kind="custom", id=ident, label=case.title)
        if kind != "chapter":
            raise ValueError("kind must be chapter or custom")
        for entry, unlocked, _ in self._chapters_with_progress():
            if entry.id == ident:
                if not unlocked:
                    raise LockedChapter(f"chapter {entry.number} is locked")
                case = load_story(self.catalog.path_for(entry))
                case.validate_pack(self.pack)
                return case, ActiveEntry(kind="chapter", id=ident, label=entry.title)
        raise EntryNotFound(f"unknown chapter: {ident}")

    def snapshot(self, active: ActiveEntry | None) -> dict:
        chapters = [
            {**entry.model_dump(exclude={"file"}), "unlocked": unlocked, "cleared": clear is not None,
             "cleared_at": clear.cleared_at.isoformat() if clear else None,
             "best_elapsed_ms": clear.best_elapsed_ms if clear else None}
            for entry, unlocked, clear in self._chapters_with_progress()
        ]
        return {"chapters": chapters, "custom": self.custom.list_custom(),
                "active": active.model_dump() if active else None}
