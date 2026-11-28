"""Prepare the demo: build the demo contract, load the law library (RAG) and warm the RIS cache.

    .venv\Scripts\python.exe demo\setup_demo.py

Needs the OpenAI key for embeddings (text-embedding-3-large): Settings -> OpenAI API key in the app,
or OPENAI_API_KEY in .env. Re-running is safe (already indexed files are skipped).
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from app.rag.index import RagIndex, embedding_key  # noqa: E402

subprocess.run([sys.executable, str(ROOT / "demo" / "make_demo_contract.py")], check=True)

if not embedding_key():
    sys.exit("No OpenAI key for embeddings: add it in Settings (OpenAI API key) or as OPENAI_API_KEY in .env")
rag = RagIndex()
for pdf in sorted((ROOT / "demo" / "library").glob("*.pdf")):
    doc = rag.ingest(pdf, title="EU Directive 93/13/EEC on unfair terms in consumer contracts" if "93-13" in pdf.name else None)
    print(f"library: {pdf.name}: {doc.get('status', 'indexed')} ({doc.get('chunk_count', doc.get('chunks', '?'))} chunks)")
hits = rag.search("arbitration consumer right to take legal action", 3)
print("search check:", [(h.get("filename") or h.get("title"), h.get("page_number") or h.get("pages")) for h in hits])

subprocess.run([sys.executable, str(ROOT / "scripts" / "warm_ris_cache.py")], check=False)
print("Demo ready. Upload demo/FitLife_Membership_Agreement.docx and write: Review this contract.")
