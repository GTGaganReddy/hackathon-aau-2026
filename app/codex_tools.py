"""Bounded evidence tools over stdio MCP, shared by the Claude Code and Codex runners.

Usage: python app/codex_tools.py <session_id> <data_dir> <run_id>
Every retrieved source is appended to data/<sid>/evidence.jsonl so the engine can verify citations.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")  # CLIs do not always forward the app's environment to MCP servers

from mcp.server.mcpserver import MCPServer  # noqa: E402
from app import evidence, sandbox  # noqa: E402
from app.domain import load_domain, load_state  # noqa: E402
from app.rag.index import RagIndex, WindowTracker, next_radius  # noqa: E402
from app.services import BubbleAnalysis, fetch_official_page, fetch_ris as ris_lookup, merge_search_results  # noqa: E402
from app.store import Store  # noqa: E402


def main() -> None:
    sid, data_dir = sys.argv[1:3]
    run_id = sys.argv[3] if len(sys.argv) > 3 else "manual"
    root = Path(data_dir)
    store = Store(root)
    store.require_session(sid)
    library = RagIndex()
    windows = WindowTracker()  # widens +-5 -> +-10 -> +-20 on repeated reads in this run
    server = MCPServer("contract_workspace", version="0.3.0")
    cfg = load_domain(load_state(root, sid)["domain"])
    allowed_hosts = cfg.get("web_sources", [])

    @server.tool(description="Hybrid search (semantic + keyword) over the document library and this session's uploads. "
                             "Returns five chunks with file_id, page, section and text; offset=5 gets the next five. "
                             "Then read the pages around a hit with open_file_page.")
    async def search_chunks(query: str, offset: int = 0) -> dict:
        offset = max(0, min(offset, 40))
        local = store.search(sid, query, 0, offset + 5)
        library_error = None
        try:
            lib = await asyncio.to_thread(library.search, query, offset + 5, 0)
        except Exception as exc:  # e.g. missing embedding key: say so, keep session results
            lib, library_error = [], str(exc)
        results = merge_search_results(local, lib, query, offset)
        evidence.log(root, sid, run_id, {"type": "search", "query": query, "hits": len(results)})
        for rec in evidence.search_records(results):
            evidence.log(root, sid, run_id, rec)
        out = {"results": results, "next_offset": offset + 5}
        if library_error:
            out["library_error"] = library_error
        return out

    @server.tool(description="Read the pages around a search hit (file_id and page from search_chunks): +-5 pages first. "
                             "If the answer is not there, call it again for the same file and page: the window widens "
                             "automatically (+-10, then +-20). Pass radius only to override.")
    async def open_file_page(file_id: str, page: int, radius: int | None = None) -> dict:
        radius = windows.radius_for(file_id, int(page), radius)
        try:
            window = store.window(sid, file_id, page, radius)
        except KeyError:
            window = await asyncio.to_thread(library.window, file_id, page, radius)
        evidence.log(root, sid, run_id, evidence.file_record(window))
        bigger = next_radius(radius)
        window["next_step"] = (f"Not found? Call open_file_page again for this page to widen to +-{bigger} pages."
                               if bigger > radius else "This is the widest window; search with other terms instead.")
        return window

    @server.tool(description="Fetch the official text of one Austrian statutory paragraph from RIS for a date (YYYY-MM-DD). "
                             "law: KSchG, ABGB or MRG; paragraph like '6' or '6a'. Cite with 'Datenquelle: RIS'.")
    async def fetch_ris(law: str, paragraph: str, as_of: str) -> dict:
        result = await ris_lookup(law, paragraph, as_of)
        evidence.log(root, sid, run_id, evidence.ris_record(result))
        return result

    @server.tool(description="Return ONE essential missing question to the user and stop drafting.")
    def ask_user(question: str) -> dict:
        evidence.log(root, sid, run_id, {"type": "ask_user", "question": question})
        return {"question": question, "instruction": "Return this question now in the 'question' field; do not guess the answer."}

    @server.tool(description="Save a user-stated preference to the user profile (e.g. consumer_status), with its source.")
    def remember_preference(name: str, value: str, source: str) -> dict:
        store.set_preference(sid, name[:80], value[:500], source[:500])
        return {"saved": name}

    @server.tool(description="Fetch one https page from an official site of this domain and return its text. "
                             "Allowed sites are listed in the domain config. Cite it with type 'web', url and an exact quote.")
    async def web_fetch(url: str) -> dict:
        page = await fetch_official_page(url, allowed_hosts)
        evidence.log(root, sid, run_id, {"type": "web", "url": page["url"], "requested_url": url,
                                         "title": page["title"], "text": page["text"]})
        return page

    @server.tool(description="Ask the Bubble file-analysis service (code interpreter) a question about up to five "
                             "uploaded or Bubble files, e.g. compute totals or compare tables. Returns a text answer.")
    async def analyze_files(question: str, file_ids: list[str]) -> dict:
        analysis = BubbleAnalysis()
        if not analysis.enabled:
            return {"error": "Bubble file analysis is not configured (BUBBLE_ANALYSIS_URL); use run_python_analysis if Docker runs."}
        files = []
        for fid in file_ids[:5]:
            try:
                f = store.file(sid, fid)
                files.append((f["filename"], Path(f["path"]).read_bytes()))
            except KeyError:
                doc = library.document(fid)
                files.append((doc["filename"], Path(doc["path"]).read_bytes()))
        return await analysis.analyze(question, files)

    @server.tool(description="Code interpreter: run Python (language='python') or bash (language='bash') in an isolated "
                             "Linux sandbox with internet access. /work/inputs/ holds the uploaded originals under their "
                             "own names (inputs/final/ the approved final contract, if any). Write every file the user "
                             "should get to /work/out/ (it is offered for download in the chat). Files persist between "
                             "calls. Available: LibreOffice (soffice --headless --convert-to pdf|docx --outdir out "
                             "inputs/<file>), python-docx, PyMuPDF (fitz), pdf2docx, Pillow, requests, pandas, openpyxl, "
                             "reportlab, curl. Returns stdout, stderr and the files that changed.")
    async def run_code(code: str, language: str = "python") -> dict:
        result = await sandbox.run_code(root, sid, code, language)
        evidence.log(root, sid, run_id, {"type": "code", "language": language, "exit": result.get("exit_code"),
                                         "files": result.get("files_changed", []), "error": result.get("error")})
        return result

    server.run(transport="stdio")


if __name__ == "__main__":
    main()
