"""Library RAG, built from the Bubble Local RAG components:

- chunking : ImprovedChunker (copied verbatim), metadata contextual prefixes (Bubble default)
- vectors  : OpenAI-compatible embeddings (default text-embedding-3-large), Qdrant in local mode
- lexical  : SQLite FTS5 over the same chunks (like personal_chunk_index_fts)
- fusion   : reciprocal rank fusion, k=60 (as _fuse_hybrid_results)
- windows  : a hit points to file + page; the agent reads +-N pages from the stored original,
             and the window widens on repeated reads (5 -> 10 -> 20 by default)
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import httpx
import pymupdf as fitz

from .extract import extract_elements
from .improved_chunker import ContextualPrefixGenerator, ImprovedChunker

ROOT = Path(__file__).resolve().parent.parent.parent
WINDOW_STEPS = [int(x) for x in os.getenv("RAG_WINDOW_STEPS", "5,10,20").split(",")]
MAX_WINDOW_CHARS = int(os.getenv("RAG_MAX_WINDOW_CHARS", "160000"))
RRF_K = int(os.getenv("HYBRID_RRF_K", "60"))
LEXICAL_TOP_K = int(os.getenv("HYBRID_LEXICAL_TOP_K", "20"))


def embedding_key() -> str | None:
    key = os.getenv("EMBEDDING_API_KEY") or os.getenv("OPENAI_API_KEY")
    if key:
        return key.strip()
    try:
        from ..providers import get_key
        return get_key("openai")
    except Exception:
        return None


class RagIndex:
    def __init__(self, root: Path | None = None) -> None:
        base = Path(os.getenv("APP_DATA_DIR") or ROOT / "data").resolve()
        self.root = (root or base / "rag").resolve()
        self.files_dir = self.root / "files"
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "rag.sqlite"
        self.qdrant_path = self.root / "qdrant"
        self.collection = os.getenv("RAG_COLLECTION", "library")
        self.model = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-large")
        self.base_url = (os.getenv("EMBEDDING_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        self.batch = int(os.getenv("EMBEDDING_BATCH_SIZE", "64"))
        ctx_mode = os.getenv("CONTEXTUAL_CHUNKING_MODE", "metadata")
        self.chunker = ImprovedChunker(
            max_tokens=int(os.getenv("CHUNK_SIZE", "800")),
            min_tokens=int(os.getenv("CHUNK_MIN_TOKENS", "200")),
            overlap_tokens=int(os.getenv("CHUNK_OVERLAP", "100")),
            contextual_prefix_generator=None if ctx_mode == "off" else ContextualPrefixGenerator(mode="metadata"),
        )
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS documents (
                    file_id TEXT PRIMARY KEY, filename TEXT NOT NULL, title TEXT, path TEXT NOT NULL,
                    page_count INTEGER, chunk_count INTEGER, sha256 TEXT UNIQUE, model TEXT, created_at TEXT
                );
                CREATE TABLE IF NOT EXISTS chunks (
                    chunk_id TEXT PRIMARY KEY, file_id TEXT NOT NULL, chunk_index INTEGER,
                    page_numbers TEXT, section_path TEXT, text TEXT
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                    chunk_id UNINDEXED, file_id UNINDEXED, filename, section_header, text,
                    tokenize='unicode61 remove_diacritics 2'
                );
            """)

    # ------------------------------------------------------------ infrastructure
    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @contextmanager
    def _qdrant(self) -> Iterator[Any]:
        """Qdrant local mode allows one process at a time (app and tool server are separate
        processes), so the client is opened per operation and closed right after."""
        from qdrant_client import QdrantClient

        last: Exception | None = None
        for _ in range(20):
            try:
                client = QdrantClient(path=str(self.qdrant_path))
                break
            except (RuntimeError, BlockingIOError) as exc:  # folder locked by the other process
                last = exc
                time.sleep(0.5)
        else:
            raise RuntimeError(f"Qdrant storage is busy: {last}")
        try:
            yield client
        finally:
            client.close()

    def embed(self, texts: list[str]) -> list[list[float]]:
        key = embedding_key()
        if not key:
            raise RuntimeError("Library RAG needs an embedding key: set OPENAI_API_KEY (or EMBEDDING_API_KEY) in .env")
        vectors: list[list[float]] = []
        with httpx.Client(timeout=120) as client:
            for i in range(0, len(texts), self.batch):
                r = client.post(f"{self.base_url}/embeddings", headers={"Authorization": f"Bearer {key}"},
                                json={"model": self.model, "input": texts[i:i + self.batch]})
                if r.status_code >= 400:
                    raise RuntimeError(f"Embedding request failed ({r.status_code}): {r.text[:300]}")
                data = sorted(r.json()["data"], key=lambda d: d["index"])
                vectors.extend(d["embedding"] for d in data)
        return vectors

    # ------------------------------------------------------------ documents
    def documents(self) -> list[dict[str, Any]]:
        with self._db() as db:
            return [dict(r) for r in db.execute(
                "SELECT file_id, filename, title, page_count, chunk_count, model, created_at FROM documents ORDER BY created_at")]

    def document(self, file_id: str) -> dict[str, Any]:
        with self._db() as db:
            row = db.execute("SELECT * FROM documents WHERE file_id=?", (file_id,)).fetchone()
        if not row:
            raise KeyError("Library document not found")
        return dict(row)

    def ingest(self, source: Path, title: str | None = None, force: bool = False) -> dict[str, Any]:
        source = Path(source)
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        with self._db() as db:
            existing = db.execute("SELECT * FROM documents WHERE sha256=?", (digest,)).fetchone()
        if existing and not force:
            return {**dict(existing), "status": "already_indexed"}
        if existing:
            self.delete(existing["file_id"])

        elements, page_count = extract_elements(source)
        chunks = [c for c in self.chunker.chunk_document(elements, source.name) if str(c.get("text", "")).strip()]
        if not chunks:
            raise ValueError(f"No indexable text in {source.name} (scanned PDF without OCR?)")
        vectors = self.embed([c["text"] for c in chunks])

        file_id = uuid.uuid4().hex
        stored = self.files_dir / f"{file_id}{source.suffix.lower()}"
        shutil.copyfile(source, stored)
        doc_title = title or source.stem.replace("_", " ")

        from qdrant_client.models import Distance, PointStruct, VectorParams

        points, rows = [], []
        for chunk, vector in zip(chunks, vectors):
            chunk_id = str(uuid.uuid4())
            pages = [int(p) for p in chunk.get("page_numbers") or []]
            payload = {
                "file_id": file_id, "filename": source.name, "title": doc_title,
                "chunk_index": chunk.get("chunk_index"), "page_numbers": pages,
                "section_header": chunk.get("section_header") or "", "section_number": chunk.get("section_number") or "",
                "section_title": chunk.get("section_title") or "", "section_path": chunk.get("section_path") or "",
                "has_table": bool(chunk.get("has_table")), "has_list": bool(chunk.get("has_list")),
                "text": chunk["text"],
            }
            points.append(PointStruct(id=chunk_id, vector=vector, payload=payload))
            rows.append((chunk_id, file_id, chunk.get("chunk_index"), json.dumps(pages),
                         payload["section_path"], chunk["text"], source.name, payload["section_header"]))
        with self._qdrant() as client:
            if not client.collection_exists(self.collection):
                client.create_collection(self.collection, vectors_config=VectorParams(size=len(vectors[0]), distance=Distance.COSINE))
            client.upsert(self.collection, points=points, wait=True)
        with self._db() as db:
            db.execute("INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?)",
                       (file_id, source.name, doc_title, str(stored), page_count, len(chunks), digest, self.model,
                        datetime.now(timezone.utc).isoformat(timespec="seconds")))
            for chunk_id, fid, idx, pages, section, text, filename, header in rows:
                db.execute("INSERT INTO chunks VALUES (?,?,?,?,?,?)", (chunk_id, fid, idx, pages, section, text))
                db.execute("INSERT INTO chunks_fts VALUES (?,?,?,?,?)", (chunk_id, fid, filename, header, text))
        return {"file_id": file_id, "filename": source.name, "title": doc_title, "page_count": page_count,
                "chunk_count": len(chunks), "status": "indexed"}

    def delete(self, file_id: str) -> None:
        doc = self.document(file_id)
        from qdrant_client.models import FieldCondition, Filter, FilterSelector, MatchValue

        with self._qdrant() as client:
            if client.collection_exists(self.collection):
                client.delete(self.collection, points_selector=FilterSelector(
                    filter=Filter(must=[FieldCondition(key="file_id", match=MatchValue(value=file_id))])))
        with self._db() as db:
            db.execute("DELETE FROM chunks_fts WHERE file_id=?", (file_id,))
            db.execute("DELETE FROM chunks WHERE file_id=?", (file_id,))
            db.execute("DELETE FROM documents WHERE file_id=?", (file_id,))
        Path(doc["path"]).unlink(missing_ok=True)

    # ------------------------------------------------------------ search
    def _lexical(self, query: str, limit: int) -> list[dict[str, Any]]:
        import re
        words = re.findall(r"\w+", query, re.UNICODE)[:16]
        if not words:
            return []
        fts = " OR ".join('"' + w.replace('"', "") + '"' for w in words)
        with self._db() as db:
            rows = db.execute("""
                SELECT f.chunk_id, c.file_id, c.page_numbers, c.section_path, c.text, d.filename, d.title
                FROM chunks_fts f JOIN chunks c ON c.chunk_id = f.chunk_id JOIN documents d ON d.file_id = c.file_id
                WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT ?""", (fts, limit)).fetchall()
        return [{"id": r["chunk_id"], "file_id": r["file_id"], "filename": r["filename"], "title": r["title"],
                 "page_numbers": json.loads(r["page_numbers"] or "[]"), "section_path": r["section_path"],
                 "text": r["text"]} for r in rows]

    def _semantic(self, query: str, limit: int) -> list[dict[str, Any]]:
        vector = self.embed([query])[0]
        with self._qdrant() as client:
            if not client.collection_exists(self.collection):
                return []
            hits = client.query_points(self.collection, query=vector, limit=limit, with_payload=True).points
        return [{"id": str(h.id), **(h.payload or {})} for h in hits]

    @staticmethod
    def fuse(semantic: list[dict[str, Any]], lexical: list[dict[str, Any]], k: int = RRF_K) -> list[dict[str, Any]]:
        """Reciprocal rank fusion, ported from Bubble's _fuse_hybrid_results."""
        if not lexical:
            return [{**r, "retrieval_channels": ["semantic"]} for r in semantic]
        if not semantic:
            return [{**r, "retrieval_channels": ["lexical"]} for r in lexical]
        agg: dict[str, dict[str, Any]] = {}
        for channel, results in (("semantic", semantic), ("lexical", lexical)):
            for rank, r in enumerate(results, start=1):
                entry = agg.setdefault(r["id"], {"score": 0.0, "payload": dict(r), "channels": set()})
                entry["score"] += 1.0 / (k + rank)
                entry["channels"].add(channel)
                if r.get("text") and not entry["payload"].get("text"):
                    entry["payload"] = dict(r)
        fused = [{**e["payload"], "rrf_score": round(e["score"], 5), "retrieval_channels": sorted(e["channels"])}
                 for e in agg.values()]
        fused.sort(key=lambda r: r["rrf_score"], reverse=True)
        return fused

    def search(self, query: str, top_k: int = 5, offset: int = 0) -> list[dict[str, Any]]:
        if not self.documents():
            return []
        fetch = max(LEXICAL_TOP_K, offset + top_k)
        fused = self.fuse(self._semantic(query, fetch), self._lexical(query, fetch))
        out = []
        for r in fused[offset:offset + top_k]:
            pages = r.get("page_numbers") or []
            out.append({
                "id": r["id"], "file_id": r["file_id"], "filename": r.get("filename"), "title": r.get("title"),
                "page_number": self.best_page(r["file_id"], pages, query), "pages": pages,
                "section": r.get("section_path", ""),
                "text": r.get("text", ""), "score": r.get("rrf_score"), "retrieval_channels": r.get("retrieval_channels"),
                "source_store": "library",
            })
        return out

    def best_page(self, file_id: str, pages: list[int], query: str) -> int:
        """A chunk can span several pages; centre the window on the page that matches the query best."""
        if len(pages) <= 1:
            return pages[0] if pages else 1
        import re
        terms = {w for w in re.findall(r"\w+", query.casefold()) if len(w) > 3}
        try:
            path = Path(self.document(file_id)["path"])
            if path.suffix.lower() != ".pdf" or not terms:
                return pages[0]
            with fitz.open(path) as pdf:
                scores = [(sum(t in pdf[p - 1].get_text().casefold() for t in terms), -p) for p in pages if 1 <= p <= len(pdf)]
            return -max(scores)[1] if scores and max(scores)[0] > 0 else pages[0]
        except (KeyError, RuntimeError, ValueError):
            return pages[0]

    # ------------------------------------------------------------ page windows
    def window(self, file_id: str, page: int, radius: int = WINDOW_STEPS[0]) -> dict[str, Any]:
        doc = self.document(file_id)
        path = Path(doc["path"])
        if path.suffix.lower() != ".pdf":
            with self._db() as db:
                text = "\n\n".join(r["text"] for r in db.execute(
                    "SELECT text FROM chunks WHERE file_id=? ORDER BY chunk_index", (file_id,)))
            return {"file_id": file_id, "filename": doc["filename"], "start_page": 1, "end_page": 1,
                    "pages": [{"page": 1, "text": text[:MAX_WINDOW_CHARS]}], "radius": radius}
        with fitz.open(path) as pdf:
            if not 1 <= page <= len(pdf):
                raise ValueError(f"Page {page} is outside the document (1-{len(pdf)})")
            start, end = max(1, page - radius), min(len(pdf), page + radius)
            pages, used = [], 0
            for n in range(start, end + 1):
                text = pdf[n - 1].get_text(sort=True)
                if used + len(text) > MAX_WINDOW_CHARS:
                    end = n - 1
                    break
                pages.append({"page": n, "text": text})
                used += len(text)
        return {"file_id": file_id, "filename": doc["filename"], "title": doc.get("title"),
                "start_page": start, "end_page": end, "page_count": doc["page_count"], "radius": radius, "pages": pages}


def next_radius(previous: int | None) -> int:
    """5 -> 10 -> 20 (RAG_WINDOW_STEPS): widen the window when the answer was not found."""
    if previous is None:
        return WINDOW_STEPS[0]
    bigger = [s for s in WINDOW_STEPS if s > previous]
    return bigger[0] if bigger else WINDOW_STEPS[-1]


class WindowTracker:
    """Per-run memory of opened windows. Reading the same spot again (a page inside a window
    already opened in this file) means the answer was not there, so the window widens."""

    def __init__(self) -> None:
        self.opened: dict[tuple[str, int], int] = {}

    def radius_for(self, file_id: str, page: int, override: int | None = None) -> int:
        if override is not None:
            radius = max(0, min(int(override), WINDOW_STEPS[-1]))
        else:
            previous = max((r for (f, p), r in self.opened.items() if f == file_id and abs(p - page) <= r), default=None)
            radius = next_radius(previous)
        self.opened[(file_id, int(page))] = radius
        return radius
