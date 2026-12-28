"""Small, crash-safe metadata helpers for resumable downloads.

The downloader keeps payload bytes in a ``.part`` file and writes this module's metadata beside it.  Metadata is deliberately boring JSON so an interrupted
job can be inspected or recovered without importing the application.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

RESUME_VERSION = 1


@dataclass
class ResumeMetadata:
    """State needed to continue a range download.

    ``completed_chunks`` contains zero-based chunk indexes.  The list is kept
    sorted and de-duplicated when it is serialised.
    """

    stream_key: str
    total_size: int
    chunk_size: int
    completed_chunks: set[int] = field(default_factory=set)
    version: int = RESUME_VERSION

    @property
    def chunk_count(self) -> int:
        if self.total_size <= 0 or self.chunk_size <= 0:
            return 0
        return (self.total_size + self.chunk_size - 1) // self.chunk_size

    def normalise(self) -> None:
        self.stream_key = str(self.stream_key)
        self.total_size = int(self.total_size)
        self.chunk_size = int(self.chunk_size)
        self.version = int(self.version or RESUME_VERSION)
        count = self.chunk_count
        self.completed_chunks = {
            int(index)
            for index in self.completed_chunks
            if isinstance(index, int | str) and str(index).lstrip("-").isdigit()
        }
        if count:
            self.completed_chunks = {index for index in self.completed_chunks if 0 <= index < count}
        else:
            self.completed_chunks = set()

    def as_dict(self) -> dict[str, Any]:
        self.normalise()
        completed = sorted(self.completed_chunks)
        # Keep the explicit name used by the downloader and a short alias for
        # older/manual sidecars that used ``completed``.
        return {
            "version": self.version,
            "stream_key": self.stream_key,
            "total_size": self.total_size,
            "chunk_size": self.chunk_size,
            "completed_chunks": completed,
            "completed": completed,
            "updated_at": int(time.time()),
        }


def sidecar_path(part_path: Path) -> Path:
    """Return the metadata sidecar path for a part file."""

    return Path(f"{part_path}.json")


def _parse_metadata(payload: object) -> ResumeMetadata | None:
    if not isinstance(payload, dict):
        return None
    try:
        stream_key = str(payload.get("stream_key") or "")
        total_size = int(payload.get("total_size") or 0)
        chunk_size = int(payload.get("chunk_size") or 0)
        raw_completed = payload.get("completed_chunks", payload.get("completed", []))
        if not isinstance(raw_completed, list):
            return None
        completed = {int(index) for index in raw_completed}
        version = int(payload.get("version") or RESUME_VERSION)
    except TypeError, ValueError, OverflowError:
        return None
    if not stream_key or total_size <= 0 or chunk_size <= 0:
        return None
    state = ResumeMetadata(stream_key, total_size, chunk_size, completed, version)
    state.normalise()
    return state


def load_metadata(
    path: Path,
    *,
    stream_key: str,
    total_size: int,
    chunk_size: int,
) -> ResumeMetadata | None:
    """Load compatible metadata, returning ``None`` for stale/corrupt data."""

    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError:
        return None
    state = _parse_metadata(payload)
    if state is None:
        return None
    if (
        state.version != RESUME_VERSION
        or state.stream_key != str(stream_key)
        or state.total_size != int(total_size)
        or state.chunk_size != int(chunk_size)
    ):
        return None
    return state


def flush_metadata(path: Path, state: ResumeMetadata) -> None:
    """Atomically flush metadata so cancellation cannot leave half-written JSON."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state.as_dict(), ensure_ascii=False, sort_keys=True) + "\n"
    fd, raw_tmp = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    tmp = Path(raw_tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def discard_metadata(path: Path) -> None:
    """Remove a completed or invalid sidecar."""

    Path(path).unlink(missing_ok=True)


def reset_part(part_path: Path, metadata_path: Path | None = None) -> None:
    """Drop bytes and metadata after a stream identity/size mismatch."""

    Path(part_path).unlink(missing_ok=True)
    if metadata_path is not None:
        discard_metadata(metadata_path)
