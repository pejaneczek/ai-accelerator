"""Audit trail shared by every asset.

Each record is one JSON line answering three questions:
  * identity     - who the asset acted as (and on whose behalf, when known)
  * data_touched - which data it read or wrote (refs like 'orders.json#NW-10001')
  * action       - what it did, with inputs/outputs (truncated, secrets redacted)

Records from one run share a ``run_id``, so an eval run's records sit next to
the records of the agent it exercised.
"""

from __future__ import annotations

import getpass
import json
import socket
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping

from accelerator.config import Setting, resolve_path
from accelerator.credentials import redact


def audit_settings() -> list[Setting]:
    return [
        Setting("audit.enabled", True, "Write an audit trail (identity, data touched, actions) as JSON lines.", (bool,)),
        Setting("audit.path", "audit/audit.jsonl", "Audit log file, relative to the config file. Point it at durable storage in production.", (str,)),
        Setting(
            "audit.identity", None,
            "Identity the asset acts under, e.g. a service account name. Null records the OS user and host running the process.",
            (str,),
        ),
        Setting("audit.max_detail_chars", 2000, "Truncate logged inputs/outputs to this many characters per field.", (int,)),
    ]


def identity_for(cfg: Mapping[str, Any], on_behalf_of: str | None = None) -> dict[str, Any]:
    configured = cfg.get("audit", {}).get("identity")
    if configured:
        ident: dict[str, Any] = {"principal": configured, "source": "config"}
    else:
        ident = {"principal": f"{getpass.getuser()}@{socket.gethostname()}", "source": "process"}
    if on_behalf_of:
        ident["on_behalf_of"] = on_behalf_of
    return ident


def _truncate(obj: Any, limit: int) -> Any:
    if isinstance(obj, str):
        return obj if len(obj) <= limit else obj[:limit] + f"... [{len(obj) - limit} more chars]"
    if isinstance(obj, Mapping):
        return {k: _truncate(v, limit) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_truncate(v, limit) for v in obj]
    return obj


@dataclass
class PendingAction:
    data: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)
    outcome: str = "ok"

    def touch(self, *refs: str) -> None:
        self.data.extend(refs)


class AuditLog:
    def __init__(self, path: Path | None, asset: str, asset_name: str, identity: Mapping[str, Any],
                 run_id: str | None = None, max_detail_chars: int = 2000):
        self.path = path
        self.asset = asset
        self.asset_name = asset_name
        self.identity = dict(identity)
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self.max_detail_chars = max_detail_chars
        self._lock = threading.Lock()

    @classmethod
    def from_config(cls, cfg: Mapping[str, Any], asset: str, run_id: str | None = None,
                    on_behalf_of: str | None = None) -> "AuditLog":
        a = cfg["audit"]
        path = resolve_path(cfg, a["path"]) if a["enabled"] else None
        return cls(path, asset, cfg["name"], identity_for(cfg, on_behalf_of), run_id, a["max_detail_chars"])

    @property
    def enabled(self) -> bool:
        return self.path is not None

    def child(self, asset: str, asset_name: str, on_behalf_of: str | None = None) -> "AuditLog":
        """Same file, run_id and identity, recorded under another asset (eval -> agent)."""
        ident = dict(self.identity)
        if on_behalf_of:
            ident["on_behalf_of"] = on_behalf_of
        return AuditLog(self.path, asset, asset_name, ident, self.run_id, self.max_detail_chars)

    def with_run(self, run_id: str | None = None, on_behalf_of: str | None = None) -> "AuditLog":
        ident = dict(self.identity)
        if on_behalf_of:
            ident["on_behalf_of"] = on_behalf_of
        return AuditLog(self.path, self.asset, self.asset_name, ident, run_id, self.max_detail_chars)

    def record(self, action: str, *, data: list[str] | None = None, detail: Mapping[str, Any] | None = None,
               outcome: str = "ok") -> dict[str, Any] | None:
        if self.path is None:
            return None
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "run_id": self.run_id,
            "asset": self.asset,
            "asset_name": self.asset_name,
            "identity": self.identity,
            "action": action,
            "outcome": outcome,
            "data_touched": sorted(set(data or [])),
            "detail": _truncate(dict(detail or {}), self.max_detail_chars),
        }
        entry = redact(entry)
        line = json.dumps(entry, default=str, ensure_ascii=False)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        return entry

    @contextmanager
    def action(self, name: str, detail: Mapping[str, Any] | None = None) -> Iterator[PendingAction]:
        """Record an action when the block ends; an exception is recorded as outcome 'error' and re-raised."""
        pending = PendingAction(detail=dict(detail or {}))
        try:
            yield pending
        except Exception as e:
            pending.detail["error"] = f"{type(e).__name__}: {e}"
            self.record(name, data=pending.data, detail=pending.detail, outcome="error")
            raise
        self.record(name, data=pending.data, detail=pending.detail, outcome=pending.outcome)


def read_log(path: str | Path, run_id: str | None = None) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.is_file():
        return []
    rows = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if run_id is None or r["run_id"] == run_id]
