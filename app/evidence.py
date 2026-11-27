"""Evidence log: every source a tool actually retrieved, per session and run.

The tool server writes here; the engine reads it back to verify model citations.
A citation that does not match a logged record is rejected.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def _path(root: Path, sid: str) -> Path:
    return root / sid / "evidence.jsonl"


def log(root: Path, sid: str, run_id: str, record: dict[str, Any]) -> None:
    path = _path(root, sid)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"run_id": run_id, **record}, ensure_ascii=False) + "\n")


def read(root: Path, sid: str, run_id: str | None = None) -> list[dict[str, Any]]:
    path = _path(root, sid)
    if not path.is_file():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if run_id is None or r.get("run_id") == run_id]


def ris_record(law: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "ris", "law": law["law"], "paragraph": law["paragraph"], "as_of": law["as_of"],
        "url": law["citation_url"], "effective_from": law.get("effective_from"),
        "text": law.get("text", ""), "segments": law.get("segments") or [],
        "from_cache": bool(law.get("from_cache")),
        "attribution": "Datenquelle: RIS (CC BY 4.0)",
    }


def file_record(window: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "file", "file_id": window["file_id"], "filename": window.get("filename"),
        "pages": [p["page"] for p in window.get("pages", [])],
        "text": "\n".join(p.get("text", "") for p in window.get("pages", [])),
    }


def search_records(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in results:
        page = r.get("page_number") or (r.get("pages") or [None])[0]
        if r.get("file_id") and page:
            out.append({"type": "file", "file_id": r["file_id"], "filename": r.get("filename"),
                        "pages": [int(page)], "text": str(r.get("text") or r.get("text_preview") or "")})
    return out


def norm_para(value: Any) -> str:
    return re.sub(r"[§\s]", "", str(value or "")).lower()
