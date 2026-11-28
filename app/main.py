"""Hackathon app: chat, bounded retrieval, RIS and document preview."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile, Request, Depends
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from dotenv import load_dotenv

import uuid
from datetime import datetime

from . import evidence, workspace
from .domain import (apply_result, detect_lang, enrich_blocks, build_prompt, list_domains, load_domain, load_state, merge_parameters, param,
                     parse_payload, prefill_from_profile, ris_citations_to_fetch, save_state)
from .pdf import render_pdf
from .runners import run_model
from .rag.index import RagIndex, embedding_key
from .services import BubbleAnalysis, OfficeMCP, fetch_ris, merge_search_results
from .store import Store
from .providers import device_login, delete_key, save_key, select_provider, selected_provider, status as provider_status


ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
DATA = Path(os.getenv("APP_DATA_DIR", str(ROOT / "data"))).resolve()
store = Store(DATA)
app = FastAPI(title="Contract Workspace")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    offset: int = Field(default=0, ge=0, le=40)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=12000)
    mode: str = "review"
    domain: str | None = Field(default=None, max_length=60)
    lang: str | None = Field(default=None, pattern="^(de|en)$")


class PreferenceRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=500)


class ProviderRequest(BaseModel):
    provider: str


class KeyRequest(BaseModel):
    key: str = Field(min_length=20, max_length=500)


def local_settings_request(request: Request) -> None:
    """Keep local credential controls inaccessible to other web origins."""
    if request.url.hostname not in {"127.0.0.1", "localhost", "testserver"}:
        raise HTTPException(403, "Settings are available only on localhost")
    origin = request.headers.get("origin")
    if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
        raise HTTPException(403, "Cross-origin settings request blocked")


def fail(exc: Exception) -> HTTPException:
    if isinstance(exc, KeyError):
        return HTTPException(404, str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(400, str(exc))
    return HTTPException(502, str(exc))


@app.get("/")
def index() -> FileResponse:
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/health")
def health() -> dict[str, Any]:
    providers = provider_status(DATA)
    selected = providers["selected"]
    ready = {"claude_account": providers["claude_logged_in"],
             "codex_account": providers["codex_logged_in"],
             "claude_api": providers["anthropic_api_key"],
             "codex_api": providers["openai_api_key"] and providers["codex_installed"]}.get(selected, False)
    return {
        "status": "ok", "agent_ready": ready, "provider": selected,
        "library_documents": len(RagIndex().documents()), "embeddings_ready": bool(embedding_key()), "bubble_analysis_ready": BubbleAnalysis().enabled, "office_mcp_ready": OfficeMCP().enabled,
        "codex_cli_installed": providers["codex_installed"],
        "codex_logged_in": providers["codex_logged_in"],
        "claude_cli_installed": providers["claude_installed"],
        "claude_logged_in": providers["claude_logged_in"],
        "code_runtime": "Docker (starts when available)",
    }


@app.get("/api/domains")
def domains() -> list[dict[str, str]]:
    return list_domains()


@app.get("/api/domains/{domain_id}")
def domain_details(domain_id: str) -> dict[str, Any]:
    """Plain-language view of a domain for the UI (e.g. a progress checklist): no engine internals."""
    try:
        cfg = load_domain(domain_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {
        "id": cfg["id"], "title": cfg["title"], "description": cfg.get("description", ""),
        "parameters": [{"name": p["name"], "label": p.get("label", p["name"]), "required_in": p.get("required_in", []),
                        "question": p.get("question", {})} for p in cfg["parameters"]],
    }


@app.get("/api/settings/providers", dependencies=[Depends(local_settings_request)])
def get_providers() -> dict[str, Any]:
    return provider_status(DATA)


@app.put("/api/settings/provider", dependencies=[Depends(local_settings_request)])
def put_provider(req: ProviderRequest) -> dict[str, Any]:
    try:
        select_provider(DATA, req.provider)
        return provider_status(DATA)
    except ValueError as exc:
        raise fail(exc) from exc


@app.put("/api/settings/keys/{provider}", dependencies=[Depends(local_settings_request)])
def put_key(provider: str, req: KeyRequest) -> dict[str, Any]:
    try:
        save_key(provider, req.key)
        return provider_status(DATA)
    except ValueError as exc:
        raise fail(exc) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.delete("/api/settings/keys/{provider}", dependencies=[Depends(local_settings_request)])
def remove_key(provider: str) -> dict[str, Any]:
    try:
        delete_key(provider)
        return provider_status(DATA)
    except ValueError as exc:
        raise fail(exc) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.post("/api/settings/codex-login", dependencies=[Depends(local_settings_request)])
def start_codex_login() -> dict[str, Any]:
    try:
        return device_login.start()
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/settings/codex-login", dependencies=[Depends(local_settings_request)])
def codex_login_state() -> dict[str, Any]:
    return device_login.state()


@app.delete("/api/settings/codex-login", dependencies=[Depends(local_settings_request)])
def cancel_codex_login() -> dict[str, bool]:
    device_login.cancel()
    return {"cancelled": True}


@app.post("/api/sessions")
def create_session() -> dict[str, str]:
    return {"id": store.create_session()}


@app.get("/api/sessions/{sid}")
def get_session(sid: str) -> dict[str, Any]:
    try:
        draft = DATA / sid / "draft.pdf"
        state = load_state(DATA, sid)
        saved = (json.loads((DATA / sid / "draft.json").read_text(encoding="utf-8"))
                 if (DATA / sid / "draft.json").is_file() else None)
        if saved:  # personal-detail tags, also for drafts saved before tags existed
            saved["blocks"] = enrich_blocks(load_domain(state["domain"]), saved.get("blocks", []), state.get("params", {}))
        return {"id": sid, "files": store.files(sid), "messages": store.messages(sid),
                "preferences": store.preferences(sid),
                "draft_url": f"/api/sessions/{sid}/draft.pdf" if draft.is_file() else None,
                "draft": saved, "mode": state.get("mode"), "domain": state.get("domain")}
    except Exception as exc:
        raise fail(exc) from exc


@app.post("/api/sessions/{sid}/files")
async def upload(sid: str, file: UploadFile = File(...)) -> dict[str, Any]:
    try:
        content = await file.read(25 * 1024 * 1024 + 1)
        return store.add_file(sid, file.filename or "upload", content)
    except Exception as exc:
        raise fail(exc) from exc


@app.get("/api/sessions/{sid}/files/{fid}")
def original(sid: str, fid: str) -> FileResponse:
    try:
        f = store.file(sid, fid)
        return FileResponse(f["path"], filename=f["filename"], content_disposition_type="inline")
    except Exception as exc:
        raise fail(exc) from exc


@app.post("/api/sessions/{sid}/search")
async def search(sid: str, req: SearchRequest) -> dict[str, Any]:
    try:
        candidate_count = req.offset + 5
        local = store.search(sid, req.query, 0, candidate_count)
        library_error = None
        try:
            remote = await asyncio.to_thread(RagIndex().search, req.query, candidate_count, 0)
        except Exception as exc:
            remote, library_error = [], str(exc)
        return {"results": merge_search_results(local, remote, req.query, req.offset),
                "next_offset": req.offset + 5, "library_error": library_error}
    except Exception as exc:
        raise fail(exc) from exc


@app.get("/api/sessions/{sid}/files/{fid}/window")
def window(sid: str, fid: str, page: int = 1, radius: int = 2) -> dict[str, Any]:
    try:
        return store.window(sid, fid, page, min(20, max(0, radius)))
    except Exception as exc:
        raise fail(exc) from exc


@app.get("/api/library")
def library_documents() -> list[dict[str, Any]]:
    return RagIndex().documents()


@app.post("/api/library", dependencies=[Depends(local_settings_request)])
async def library_ingest(file: UploadFile = File(...), title: str | None = None) -> dict[str, Any]:
    """Chunk, embed and index a (large) reference document into the library RAG."""
    import tempfile
    suffix = Path(file.filename or "upload.pdf").suffix.lower()
    if suffix not in {".pdf", ".docx", ".txt", ".md"}:
        raise HTTPException(400, "Upload a PDF, DOCX, TXT or MD file")
    content = await file.read(200 * 1024 * 1024 + 1)
    if len(content) > 200 * 1024 * 1024:
        raise HTTPException(400, "File exceeds the 200 MB library limit")
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / Path(file.filename or f"upload{suffix}").name
        path.write_bytes(content)
        try:
            return await asyncio.to_thread(RagIndex().ingest, path, title)
        except Exception as exc:
            raise fail(exc) from exc


@app.get("/api/library/{fid}/window")
def library_window(fid: str, page: int = 1, radius: int = 5) -> dict[str, Any]:
    try:
        return RagIndex().window(fid, page, min(20, max(0, radius)))
    except Exception as exc:
        raise fail(exc) from exc


@app.get("/api/library/{fid}/file")
def library_file(fid: str) -> FileResponse:
    try:
        doc = RagIndex().document(fid)
        return FileResponse(doc["path"], filename=doc["filename"], content_disposition_type="inline")
    except Exception as exc:
        raise fail(exc) from exc


@app.get("/api/ris")
async def ris(law: str, paragraph: str, as_of: str) -> dict[str, Any]:
    try:
        return await fetch_ris(law, paragraph, as_of)
    except Exception as exc:
        raise fail(exc) from exc


async def run_turn(sid: str, message: str, mode: str, domain_id: str | None, provider: str, runner=None,
                   lang: str | None = None) -> dict[str, Any]:
    """One user turn: fill schema -> model with tools -> verify -> (search again once) -> ask or draft."""
    runner = runner or run_model
    state = load_state(DATA, sid, domain_id)
    cfg = load_domain(state["domain"])
    prefs = store.preferences(sid)
    prefill_from_profile(cfg, state, prefs)
    history, files = store.messages(sid), store.files(sid)
    state["has_files"] = bool(files)  # an uploaded document can stand in for a pasted clause
    doc_text = workspace.upload_text(store, sid) if files else ""
    uploads = workspace.upload_evidence(store, sid)  # every uploaded page is in the agent's workspace
    all_evidence = lambda: evidence.read(DATA, sid) + uploads
    workspace.build(store, sid, cfg, state, prefs, state.get("draft"))
    retry_note, steps = "", []
    for attempt in range(2):
        run_id = uuid.uuid4().hex
        system, prompt = build_prompt(cfg, state, mode, message, history, files, prefs, retry_note, lang, doc_text)
        payload = parse_payload(await runner(provider, store, sid, system, prompt, run_id))
        run_evidence = evidence.read(DATA, sid, run_id)
        steps += [{k: e.get(k) for k in ("type", "query", "hits", "law", "paragraph", "as_of", "file_id", "pages", "question", "tool", "target")
                   if e.get(k) is not None} for e in run_evidence]
        asked = next((m["text"] for m in reversed(history) if m["role"] == "assistant"), "")
        merged = merge_parameters(cfg, state, payload, all_evidence(), message, asked)
        for law, paragraph, as_of in ris_citations_to_fetch(cfg, state, payload, all_evidence()):
            try:
                record = evidence.ris_record(await fetch_ris(law, paragraph, as_of))
                evidence.log(DATA, sid, run_id, {**record, "fetched_by": "engine"})
                steps.append({"type": "ris", "law": law, "paragraph": paragraph, "as_of": as_of, "fetched_by": "engine"})
            except Exception as exc:  # citation stays unverified and is rejected below
                merged[1].append(f"Could not fetch {law} § {paragraph} for {as_of}: {exc}")
        response = apply_result(cfg, state, mode, payload, all_evidence(), message, merged, lang, doc_text)
        searchable = [m for m in response["missing"] if "file" in (param(cfg, m) or {}).get("sources", [])]
        searched = any(e.get("type") in {"search", "workspace"} for e in run_evidence)
        if attempt == 0 and searchable and files and not searched:
            retry_note = (f"Required parameters {searchable} are still missing and you did not search. "
                          "Look in the uploaded files now (Grep/Read in uploads/, or search_chunks); only ask the user if nothing is found.")
            continue
        break
    # Learning: facts the user stated that the domain marks as profile facts (profile_key) are
    # remembered in data/profile.json and pre-filled in every later conversation.
    learned = []
    for name in response.get("changed_parameters", []):
        spec, item = param(cfg, name) or {}, state["params"].get(name, {})
        if spec.get("profile_key") and item.get("source", {}).get("type") in {"input", "user"}:
            store.set_preference(sid, spec["profile_key"], str(item["value"])[:500],
                                 f"Learned from a conversation on {datetime.now().date().isoformat()}")
            learned.append(spec["profile_key"])
    response["learned"] = learned
    response["proposed_parameters"] = {k: v for k, v in state["params"].items() if v.get("proposed")}
    state["mode"] = mode
    save_state(DATA, sid, state)
    response["steps"] = steps
    response["provider"] = provider
    return response


@app.post("/api/sessions/{sid}/chat")
async def chat(sid: str, req: ChatRequest) -> dict[str, Any]:
    try:
        store.require_session(sid)
        if req.mode not in {"create", "review"}:
            raise ValueError("mode must be create or review")
        response = await run_turn(sid, req.message, req.mode, req.domain, selected_provider(DATA), lang=req.lang)
        store.add_message(sid, "user", req.message)
        store.add_message(sid, "assistant", str(response.get("reply", "")))
        blocks = response.get("blocks") or []
        if blocks:
            title = str(response.get("draft_title") or "Contract draft")[:120]
            citations = response.get("citations") or []
            path = DATA / sid / "draft.pdf"
            render_pdf(path, title, blocks, citations, lang=req.lang or detect_lang(req.message))
            (DATA / sid / "draft.json").write_text(
                json.dumps({"title": title, "blocks": blocks, "citations": citations}, ensure_ascii=False),
                encoding="utf-8",
            )
            response["pdf_url"] = f"/api/sessions/{sid}/draft.pdf"
            office = OfficeMCP()
            if office.enabled:
                try:
                    response["office_result"] = await office.create_document(title, blocks)
                except Exception as exc:
                    response["office_error"] = str(exc)
        return response
    except Exception as exc:
        raise fail(exc) from exc


@app.get("/api/sessions/{sid}/draft.pdf")
def draft_pdf(sid: str) -> FileResponse:
    try:
        store.require_session(sid)
        path = DATA / sid / "draft.pdf"
        if not path.is_file():
            raise KeyError("No draft yet")
        return FileResponse(path, media_type="application/pdf", filename="draft.pdf",
                            content_disposition_type="inline")  # display in the preview pane, not download
    except Exception as exc:
        raise fail(exc) from exc


VERIFY_MOCK_SECONDS = 3.0  # mock delay for the Verify button until the real check (behind login) exists


@app.post("/api/sessions/{sid}/verify")
async def verify(sid: str) -> dict[str, Any]:
    """Mock for the Verify button: waits, then answers that verification is not available yet."""
    try:
        store.require_session(sid)
    except Exception as exc:
        raise fail(exc) from exc
    await asyncio.sleep(VERIFY_MOCK_SECONDS)  # non-blocking: other requests keep being served
    return {"status": "mock", "verified": None, "message": "Verification is not available yet; it needs login."}


@app.put("/api/sessions/{sid}/preferences")
def set_preference(sid: str, req: PreferenceRequest) -> dict[str, str]:
    try:
        store.set_preference(sid, req.name, req.value, "User edited in workspace")
        return {"status": "saved"}
    except Exception as exc:
        raise fail(exc) from exc


@app.delete("/api/sessions/{sid}/preferences/{name}")
def delete_preference(sid: str, name: str) -> dict[str, str]:
    try:
        store.delete_preference(sid, name)
        return {"status": "deleted"}
    except Exception as exc:
        raise fail(exc) from exc
