"""Add reference documents (e.g. 200-page PDFs) to the library RAG:
chunk (Bubble ImprovedChunker) -> embed (text-embedding-3-large) -> Qdrant + FTS5, with page/section metadata.

Usage:
  .venv\\Scripts\\python.exe scripts\\ingest_library.py docs\\*.pdf          # ingest files
  .venv\\Scripts\\python.exe scripts\\ingest_library.py folder\\ --force     # re-index a folder
  .venv\\Scripts\\python.exe scripts\\ingest_library.py --list
  .venv\\Scripts\\python.exe scripts\\ingest_library.py --delete <file_id>
  .venv\\Scripts\\python.exe scripts\\ingest_library.py --search "Preisanpassung Entgelt"
Needs OPENAI_API_KEY (or EMBEDDING_API_KEY) in .env.
"""

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from app.rag.index import RagIndex  # noqa: E402

SUFFIXES = {".pdf", ".docx", ".txt", ".md"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--title", help="display title (single file only)")
    ap.add_argument("--force", action="store_true", help="re-index even if the same file is already indexed")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--delete")
    ap.add_argument("--search")
    args = ap.parse_args()
    rag = RagIndex()

    if args.list:
        for d in rag.documents():
            print(f"{d['file_id']}  {d['page_count']:>4} p  {d['chunk_count']:>5} chunks  {d['filename']}  ({d['title']})")
        return 0
    if args.delete:
        rag.delete(args.delete)
        print("deleted", args.delete)
        return 0
    if args.search:
        for r in rag.search(args.search, top_k=5):
            print(f"[{r['score']}] {r['filename']} p.{r['page_number']} {r['pages']} {r['retrieval_channels']} §{r['section'][:60]}")
            print("    ", r["text"][:200].replace("\n", " "))
        return 0

    files = []
    for raw in args.paths:
        p = Path(raw)
        files += sorted(x for x in p.rglob("*") if x.suffix.lower() in SUFFIXES) if p.is_dir() else [p]
    if not files:
        ap.print_help()
        return 1
    failed = 0
    for f in files:
        started = time.time()
        try:
            r = rag.ingest(f, title=args.title if len(files) == 1 else None, force=args.force)
            print(f"{r['status']:<16} {f.name}: {r['page_count']} pages, {r['chunk_count']} chunks "
                  f"({time.time() - started:.0f}s) id={r['file_id']}")
        except Exception as exc:
            failed += 1
            print(f"FAILED           {f.name}: {exc}")
    return 1 if failed else 0


sys.exit(main())
