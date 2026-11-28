"""Small local demo store. Bubble remains the durable document system."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import pymupdf as fitz
from docx import Document


class Store:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "demo.sqlite3"
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS files (
                    id TEXT PRIMARY KEY, session_id TEXT NOT NULL, filename TEXT NOT NULL,
                    path TEXT NOT NULL, page_count INTEGER NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(id)
                );
                CREATE TABLE IF NOT EXISTS chunks (
                    id TEXT PRIMARY KEY, file_id TEXT NOT NULL, page_number INTEGER NOT NULL,
                    chunk_index INTEGER NOT NULL, text TEXT NOT NULL,
                    FOREIGN KEY(file_id) REFERENCES files(id)
                );
                CREATE TABLE IF NOT EXISTS pages (
                    file_id TEXT NOT NULL, page_number INTEGER NOT NULL, text TEXT NOT NULL,
                    PRIMARY KEY(file_id, page_number), FOREIGN KEY(file_id) REFERENCES files(id)
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                    chunk_id UNINDEXED, text, tokenize='unicode61'
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                    role TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS preferences (
                    session_id TEXT NOT NULL, name TEXT NOT NULL, value TEXT NOT NULL,
                    source TEXT NOT NULL, PRIMARY KEY(session_id, name)
                );
            """)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def create_session(self) -> str:
        sid = str(uuid.uuid4())
        with self._db() as db:
            db.execute("INSERT INTO sessions(id) VALUES (?)", (sid,))
        (self.root / sid).mkdir()
        return sid

    def require_session(self, sid: str) -> None:
        with self._db() as db:
            if not db.execute("SELECT 1 FROM sessions WHERE id=?", (sid,)).fetchone():
                raise KeyError("Session not found")

    def add_file(self, sid: str, filename: str, content: bytes) -> dict[str, Any]:
        self.require_session(sid)
        suffix = Path(filename).suffix.lower()
        if suffix not in {".pdf", ".docx", ".txt"}:
            raise ValueError("Upload a PDF, DOCX or TXT file")
        if len(content) > 25 * 1024 * 1024:
            raise ValueError("File exceeds the 25 MB demo limit")
        fid = str(uuid.uuid4())
        safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", Path(filename).name)[:120]
        path = self.root / sid / f"{fid}{suffix}"
        path.write_bytes(content)
        if suffix == ".pdf":
            with fitz.open(path) as pdf:
                pages = [page.get_text(sort=True) for page in pdf]
        elif suffix == ".docx":
            from .contract_doc import docx_text
            pages = [docx_text(path)]  # tables (e.g. the signature block) included, in reading order
        else:
            pages = [content.decode("utf-8", errors="replace")]
        with self._db() as db:
            db.execute("INSERT INTO files VALUES (?,?,?,?,?)", (fid, sid, safe_name, str(path), len(pages)))
            n = 0
            for page_no, page in enumerate(pages, 1):
                db.execute("INSERT INTO pages VALUES (?,?,?)", (fid, page_no, page))
                for text in self._split(page):
                    cid = str(uuid.uuid4())
                    db.execute("INSERT INTO chunks VALUES (?,?,?,?,?)", (cid, fid, page_no, n, text))
                    db.execute("INSERT INTO chunks_fts(chunk_id,text) VALUES (?,?)", (cid, text))
                    n += 1
        return {"id": fid, "filename": safe_name, "page_count": len(pages), "chunk_count": n}

    @staticmethod
    def _split(text: str, limit: int = 1100, overlap: int = 160) -> list[str]:
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            return []
        out = []
        pos = 0
        while pos < len(text):
            end = min(pos + limit, len(text))
            if end < len(text):
                cut = text.rfind(" ", pos + limit // 2, end)
                if cut > pos:
                    end = cut
            out.append(text[pos:end].strip())
            if end == len(text):
                break
            pos = max(pos + 1, end - overlap)
        return out

    def files(self, sid: str) -> list[dict[str, Any]]:
        self.require_session(sid)
        with self._db() as db:
            rows = db.execute("SELECT id, filename, page_count FROM files WHERE session_id=? ORDER BY rowid", (sid,))
            return [dict(x) for x in rows]

    def file(self, sid: str, fid: str) -> dict[str, Any]:
        with self._db() as db:
            row = db.execute("SELECT * FROM files WHERE id=? AND session_id=?", (fid, sid)).fetchone()
        if not row:
            raise KeyError("File not found")
        return dict(row)

    def search(self, sid: str, query: str, offset: int = 0, limit: int = 5) -> list[dict[str, Any]]:
        self.require_session(sid)
        words = re.findall(r"\w+", query, re.UNICODE)[:12]
        if not words:
            return []
        fts_query = " OR ".join('"' + w.replace('"', '') + '"' for w in words)
        with self._db() as db:
            rows = db.execute("""
                SELECT c.id, c.file_id, f.filename, c.page_number, c.chunk_index,
                       c.text, bm25(chunks_fts) AS rank
                FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.chunk_id
                JOIN files f ON f.id=c.file_id
                WHERE f.session_id=? AND chunks_fts MATCH ?
                ORDER BY rank LIMIT ? OFFSET ?
            """, (sid, fts_query, limit, offset)).fetchall()
        return [dict(x) for x in rows]

    def window(self, sid: str, fid: str, page: int, radius: int = 2) -> dict[str, Any]:
        f = self.file(sid, fid)
        if page < 1 or page > f["page_count"]:
            raise ValueError("Page is outside the document")
        start, end = max(1, page - radius), min(f["page_count"], page + radius)
        with self._db() as db:
            rows = db.execute("""
                SELECT page_number, text FROM pages
                WHERE file_id=? AND page_number BETWEEN ? AND ? ORDER BY page_number
            """, (fid, start, end)).fetchall()
            if not rows:
                rows = db.execute("""
                    SELECT page_number, text FROM chunks
                    WHERE file_id=? AND page_number BETWEEN ? AND ? ORDER BY page_number, chunk_index
                """, (fid, start, end)).fetchall()
        pages = []
        for number in range(start, end + 1):
            parts = [r["text"] for r in rows if r["page_number"] == number]
            pages.append({"page": number, "text": "\n".join(parts)})
        return {"file_id": fid, "filename": f["filename"], "start_page": start, "end_page": end, "pages": pages}

    def indexed_text(self, sid: str, fid: str, max_chars: int = 2_000_000) -> str:
        self.file(sid, fid)
        with self._db() as db:
            rows = db.execute("SELECT page_number,text FROM pages WHERE file_id=? ORDER BY page_number", (fid,)).fetchall()
            if not rows:
                rows = db.execute("SELECT page_number,text FROM chunks WHERE file_id=? ORDER BY chunk_index", (fid,)).fetchall()
        return "\n".join(f"[Page {row['page_number']}] {row['text']}" for row in rows)[:max_chars]

    def add_message(self, sid: str, role: str, body: str) -> None:
        self.require_session(sid)
        with self._db() as db:
            db.execute("INSERT INTO messages(session_id,role,text) VALUES (?,?,?)", (sid, role, body))

    def messages(self, sid: str) -> list[dict[str, str]]:
        self.require_session(sid)
        with self._db() as db:
            return [dict(x) for x in db.execute(
                "SELECT role,text,created_at FROM messages WHERE session_id=? ORDER BY id", (sid,)
            )]

    # ---- user profile: one small JSON file shared by all conversations (the app's memory)
    @property
    def profile_path(self) -> Path:
        return self.root / "profile.json"

    def _profile(self) -> dict[str, dict[str, str]]:
        try:
            return json.loads(self.profile_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_profile(self, profile: dict[str, dict[str, str]]) -> None:
        self.profile_path.write_text(json.dumps(profile, ensure_ascii=False, indent=1), encoding="utf-8")

    def preferences(self, sid: str) -> list[dict[str, str]]:
        self.require_session(sid)
        return [{"name": k, "value": v["value"], "source": v.get("source", "")}
                for k, v in sorted(self._profile().items())]

    def set_preference(self, sid: str, name: str, value: str, source: str) -> None:
        self.require_session(sid)
        profile = self._profile()
        profile[name] = {"value": value, "source": source}
        self._save_profile(profile)

    def delete_preference(self, sid: str, name: str) -> None:
        self.require_session(sid)
        profile = self._profile()
        profile.pop(name, None)
        self._save_profile(profile)
