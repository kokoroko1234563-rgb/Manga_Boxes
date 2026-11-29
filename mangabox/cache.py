"""Tiny on-disk JSON cache with TTL, keyed by a hash of the request."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any


class DiskCache:
    def __init__(self, root: Path, namespace: str, ttl_hours: float = 24.0):
        self.dir = Path(root) / namespace
        self.dir.mkdir(parents=True, exist_ok=True)
        self.ttl = ttl_hours * 3600

    def _path(self, key: Any) -> Path:
        raw = json.dumps(key, sort_keys=True, ensure_ascii=False)
        return self.dir / (hashlib.sha256(raw.encode()).hexdigest()[:32] + ".json")

    def get(self, key: Any) -> Any | None:
        p = self._path(key)
        if not p.exists():
            return None
        try:
            blob = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if time.time() - blob.get("ts", 0) > self.ttl:
            return None
        return blob.get("value")

    def set(self, key: Any, value: Any) -> None:
        p = self._path(key)
        p.write_text(json.dumps({"ts": time.time(), "key": key, "value": value}, ensure_ascii=False), encoding="utf-8")
