"""Local filesystem storage adapter (spec section 4, decision D3).

Same interface an S3-compatible adapter would implement; swapped by
config later. Safety rules: filenames are sanitized (no path separators
or traversal), every object lives under ``<storage_root>/<project_id>/``
and the stored filename is the source UUID, so a hostile filename can
never escape the storage root or collide with another source.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from app.core.config import settings

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_filename(name: str) -> str:
    """Strip directories and unsafe characters from an uploaded filename."""
    base = os.path.basename(name or "file")
    base = _SAFE_NAME.sub("_", base).strip("._")
    return base or "file"


class LocalStorageAdapter:
    """Store source files under ``storage_root/<project_id>/<source_id>``."""

    def __init__(self, storage_root: str | Path | None = None):
        self.root = Path(storage_root or settings.storage_dir)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, project_id: str, source_id: str) -> Path:
        # source_id is a server-generated UUID; never user-controlled.
        return self.root / str(project_id) / str(source_id)

    def save(self, *, project_id: str, source_id: str, data: bytes) -> str:
        """Write bytes; return the locator (relative path inside the root)."""
        path = self._path(project_id, source_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return str(path.relative_to(self.root))

    def read(self, locator: str) -> bytes:
        """Read bytes by locator; rejects any locator escaping the root."""
        path = (self.root / locator).resolve()
        if not str(path).startswith(str(self.root.resolve()) + os.sep):
            raise ValueError("locator escapes storage root")
        return path.read_bytes()

    def delete(self, locator: str) -> None:
        path = (self.root / locator).resolve()
        if not str(path).startswith(str(self.root.resolve()) + os.sep):
            raise ValueError("locator escapes storage root")
        try:
            path.unlink()
        except FileNotFoundError:
            pass
