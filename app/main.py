"""Hackathon app: chat, bounded retrieval, RIS and document preview."""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile, Request, Depends
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from dotenv import load_dotenv

import time
import uuid
from datetime import datetime

from . import cases, evidence, sandbox, support, workspace
from .domain import (apply_result, detect_lang, enrich_blocks, build_prompt, list_domains, load_domain, load_state, merge_parameters, param,
                     parse_payload, prefill_from_profile, ris_citations_to_fetch, ris_date, save_state, short_reply,
                     verify_citations)
from .pdf import render_pdf
from .runners import run_model, run_plain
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
    focus: int | None = Field(default=None, ge=1, le=500)  # number of the flagged clause the user selected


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
    return HTTPException(502, str(exc) or f"{type(exc).__name__} (see the server console)")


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


@app.get("/api/sessions/{sid}/files/{fid}/text")
def file_text(sid: str, fid: str) -> dict[str, Any]:
    """All pages of an upload, as indexed: the text the findings' highlight offsets refer to."""
    try:
        f = store.file(sid, fid)
        return store.window(sid, fid, 1, max(0, int(f["page_count"]) - 1))
    except Exception as exc:
        raise fail(exc) from exc


# ---------------------------------------------------------------- lawyer review

class LawyerRequest(BaseModel):
    note: str = Field(default="", max_length=2000)
    notary: bool = False  # "Do you also need a notary?"
    lang: str | None = Field(default=None, pattern="^(de|en)$")


class LawyerDecision(BaseModel):
    decision: str = Field(pattern="^(approved|changes_requested)$")
    name: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=4000)
    finding_notes: dict[str, dict[str, Any]] = Field(default_factory=dict)


class LawyerWork(BaseModel):
    finding_notes: dict[str, dict[str, Any]] = Field(default_factory=dict)


class LawyerChat(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    focus: int | None = Field(default=None, ge=1, le=500)


def lawyer_view(case: dict[str, Any]) -> dict[str, Any]:
    """The case as the lawyer page needs it: an AI-drafted contract also comes as pages and with its drafting report."""
    drafted = not case.get("files")
    return {**case, "draft_pages": cases.draft_pages(case) if drafted else [],
            "draft_report": cases.draft_report(case) if drafted else None}


def session_originals(sid: str) -> list[dict[str, Any]]:
    out = []
    for f in store.files(sid):
        try:
            out.append({"file_id": f["id"], "filename": f["filename"], "path": store.file(sid, f["id"])["path"]})
        except KeyError:
            continue
    return out


def case_originals(case: dict[str, Any]) -> list[dict[str, Any]]:
    """The uploaded files themselves (path on disk), so a Word original can be changed in place."""
    out = []
    for f in case.get("files") or []:
        try:
            out.append({"file_id": f["id"], "filename": f["filename"], "path": store.file(case["sid"], f["id"])["path"]})
        except KeyError:
            continue
    return out


def case_contract(case: dict[str, Any]) -> list[dict[str, Any]]:
    """Full text of the case's uploads (the text the flags' offsets refer to)."""
    out = []
    for f in case.get("files") or []:
        try:
            meta = store.file(case["sid"], f["id"])
            out.append(store.window(case["sid"], f["id"], 1, max(0, int(meta["page_count"]) - 1)))
        except (KeyError, ValueError):
            continue
    return out


@app.post("/api/sessions/{sid}/lawyer")
def request_lawyer(sid: str, req: LawyerRequest) -> dict[str, Any]:
    """Customer: 'Do you want a real lawyer to look at it?' -> yes."""
    try:
        store.require_session(sid)
        path = DATA / sid / "draft.json"
        draft = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
        case = cases.create(DATA, sid, draft, store.files(sid), req.note, req.lang or "en", req.notary)
        return cases.summary(case)
    except Exception as exc:
        raise fail(exc) from exc


@app.get("/api/sessions/{sid}/lawyer")
def lawyer_status(sid: str) -> dict[str, Any] | None:
    case = cases.latest_for_session(DATA, sid)
    return cases.summary(case) if case else None


@app.get("/api/sessions/{sid}/verified.pdf")
def verified_pdf(sid: str) -> FileResponse:
    case = cases.latest_for_session(DATA, sid)
    if not case or case["status"] != "approved" or not cases.verified_path(DATA, case["id"]).is_file():
        raise HTTPException(404, "No verified document yet")
    return FileResponse(cases.verified_path(DATA, case["id"]), media_type="application/pdf",
                        filename="verified-review.pdf")


FINAL_FORMAT = 2  # bump when the final contract's layout changes, so older files are made again


def final_contract_file(case: dict[str, Any] | None, ext: str = "pdf") -> FileResponse:
    """The final contract of an approved case (made on approval; made again on download if older than the layout)."""
    if not case or case["status"] != "approved":
        raise HTTPException(404, "No approved contract yet")
    path = cases.final_path(DATA, case["id"], ext)
    if not path.is_file() or case.get("final_format") != FINAL_FORMAT:
        try:
            cases.render_final(DATA, case, case_contract(case), case_originals(case))
            case["final_format"] = FINAL_FORMAT
            cases.save(DATA, case)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
    if not path.is_file():
        raise HTTPException(404, "The final contract is only available as PDF for this upload")
    media = "application/pdf" if ext == "pdf" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return FileResponse(path, media_type=media, filename=cases.final_filename(case, ext))


@app.get("/api/sessions/{sid}/contract.pdf")
def customer_final_contract(sid: str) -> FileResponse:
    return final_contract_file(cases.latest_for_session(DATA, sid))


@app.get("/api/sessions/{sid}/contract.docx")
def customer_final_contract_docx(sid: str) -> FileResponse:
    return final_contract_file(cases.latest_for_session(DATA, sid), "docx")


@app.get("/api/sessions/{sid}/work/out/{rel:path}")
def work_output(sid: str, rel: str) -> FileResponse:
    """A file the agent made in the code interpreter."""
    try:
        path = sandbox.output_path(DATA, sid, rel)
    except KeyError as exc:
        raise HTTPException(404, "File not found") from exc
    return FileResponse(path, filename=path.name)


@app.get("/api/sessions/{sid}/work")
def work_outputs(sid: str) -> list[dict[str, Any]]:
    return sandbox.outputs(DATA, sid)


_SANDBOX_STATUS: dict[str, Any] = {"at": 0.0, "value": None}


@app.get("/api/sandbox")
def sandbox_status() -> dict[str, Any]:
    if time.time() - _SANDBOX_STATUS["at"] > 30:
        _SANDBOX_STATUS.update(at=time.time(), value=sandbox.status())
    return _SANDBOX_STATUS["value"]


@app.get("/lawyer")
def lawyer_page() -> FileResponse:
    return FileResponse(ROOT / "static" / "lawyer.html")


@app.get("/api/lawyer/cases", dependencies=[Depends(local_settings_request)])
def lawyer_cases() -> list[dict[str, Any]]:
    return [cases.summary(c) for c in cases.all_cases(DATA)]


@app.get("/api/lawyer/cases/{case_id}", dependencies=[Depends(local_settings_request)])
def lawyer_case(case_id: str) -> dict[str, Any]:
    try:
        return lawyer_view(cases.open_case(DATA, case_id))  # opening a waiting case marks it "in review" for the customer
    except Exception as exc:
        raise fail(exc) from exc


@app.get("/api/lawyer/cases/{case_id}/files/{fid}/text", dependencies=[Depends(local_settings_request)])
def lawyer_case_text(case_id: str, fid: str) -> dict[str, Any]:
    try:
        case = cases.load(DATA, case_id)
        f = store.file(case["sid"], fid)
        return store.window(case["sid"], fid, 1, max(0, int(f["page_count"]) - 1))
    except Exception as exc:
        raise fail(exc) from exc


@app.post("/api/lawyer/cases/{case_id}/decision", dependencies=[Depends(local_settings_request)])
def lawyer_decide(case_id: str, req: LawyerDecision) -> dict[str, Any]:
    try:
        case = cases.load(DATA, case_id)
        return cases.decide(DATA, case_id, req.decision, req.name, req.note, req.finding_notes, case_contract(case),
                            case_originals(case))
    except Exception as exc:
        raise fail(exc) from exc


@app.put("/api/lawyer/cases/{case_id}/work", dependencies=[Depends(local_settings_request)])
def lawyer_work(case_id: str, req: LawyerWork) -> dict[str, Any]:
    """Autosave: approve/reject per flag, comments, edited wording."""
    try:
        return {"work": cases.save_work(DATA, case_id, req.finding_notes)}
    except Exception as exc:
        raise fail(exc) from exc


@app.post("/api/lawyer/cases/{case_id}/chat", dependencies=[Depends(local_settings_request)])
async def lawyer_chat(case_id: str, req: LawyerChat) -> dict[str, Any]:
    """The lawyer asks the AI about the case. Same tools and workspace as the customer's agent; legal statements
    are verified the same way. Never changes the customer's review."""
    try:
        case = cases.load(DATA, case_id)
        sid = case["sid"]
        state = load_state(DATA, sid)
        cfg = load_domain(state["domain"])
        root = workspace.build(store, sid, cfg, state, store.preferences(sid), state.get("draft"))
        if not case.get("files"):
            cases.write_draft_to_workspace(case, root)
        as_of = ris_date(cfg, state)
        system, prompt = cases.lawyer_prompt(case, as_of, req.message, req.focus)
        run_id = uuid.uuid4().hex
        sandbox.prepare(DATA, sid, session_originals(sid))
        started = time.time()
        payload = parse_payload(await run_model(selected_provider(DATA), store, sid, system, prompt, run_id))
        ev = evidence.read(DATA, sid) + workspace.upload_evidence(store, sid) + cases.draft_evidence(case)
        verified, rejected = verify_citations(payload.get("citations") or [], ev, as_of)
        sources = [c for c in verified.values() if c.get("quote_verified")]
        number = {c["id"]: i for i, c in enumerate(sources, 1)}
        reply = re.sub(r"\s*\[(c\d+)\]", lambda m: f" [{number[m.group(1)]}]" if m.group(1) in number else "",
                       str(payload.get("reply") or "").strip())
        numbers = {f["n"] for f in cases.all_findings(case)}
        sug = payload.get("suggestion") if isinstance(payload.get("suggestion"), dict) else None
        if not sug or sug.get("n") not in numbers or not str(sug.get("text") or "").strip():
            sug = None
        else:
            sug = {"n": sug["n"], "text": str(sug["text"]).strip()[:5000]}
        steps = [e.get("tool") or e.get("type") for e in evidence.read(DATA, sid, run_id)]
        answer = {"role": "assistant", "text": reply[:6000] or "-",
                  "sources": sources, "unverified": len(rejected) + len(verified) - len(sources),
                  "suggestion": sug, "steps": len(steps), "files": sandbox.outputs(DATA, sid, since=started - 1)}
        chat = cases.add_chat(DATA, case_id, [{"role": "lawyer", "text": req.message, "focus": req.focus}, answer])
        return {"message": chat[-1], "chat": chat}
    except Exception as exc:
        raise fail(exc) from exc


@app.post("/api/lawyer/cases/{case_id}/check-draft", dependencies=[Depends(local_settings_request)])
async def lawyer_check_draft(case_id: str) -> dict[str, Any]:
    """The lawyer asks the AI to check a contract the AI drafted. Same agent, workspace and tools as a review; a flag
    survives only with verbatim draft wording, a verified law quote, and a passed support check."""
    try:
        case = cases.load(DATA, case_id)
        if case.get("files"):
            raise ValueError("This case has an uploaded contract: its flags come from the customer's review")
        if case["status"] not in cases.OPEN:
            raise ValueError("This case has already been decided")
        if not cases.draft_pages(case):
            raise ValueError("There is no drafted contract to check")
        sid, provider = case["sid"], selected_provider(DATA)
        state = load_state(DATA, sid)
        cfg = load_domain(state["domain"])
        root = workspace.build(store, sid, cfg, state, store.preferences(sid), state.get("draft"))
        cases.write_draft_to_workspace(case, root)
        as_of, lang = ris_date(cfg, state), case.get("lang") or "en"
        run_id = uuid.uuid4().hex
        payload = parse_payload(await run_model(provider, store, sid, *cases.draft_review_prompt(case, as_of, lang), run_id))
        verified, _ = verify_citations(payload.get("citations") or [],
                                       evidence.read(DATA, sid) + cases.draft_evidence(case), as_of)
        flags, dropped = cases.draft_flags(case, payload.get("findings"), verified)
        law = lambda f: [verified[c[2:]] for c in f["cite"]]
        check: dict[str, Any] = {"checked": 0, "unsupported": 0, "partial": 0}
        claims = [{"id": f"f{f['n']}", "claim": f"{f['title']}: {f['issue']}", "contract_wording": f["quote"],
                   "sources": [{"source": c.get("label"), "quote": c["quote"]} for c in law(f)]} for f in flags]
        if claims:
            try:
                verdicts = support.parse(await run_plain(provider, *support.prompt(claims, lang)), claims)
                kept = []
                for f in flags:
                    v = verdicts.get(f"f{f['n']}")
                    if v and v["verdict"] == "unsupported":
                        dropped.append({**f, "reason": f"source does not support it: {v['reason']}"})
                        continue
                    if v and v["verdict"] == "partial":
                        f.update(support="partial", support_note=v["reason"])
                        check["partial"] += 1
                    kept.append(f)
                check.update(checked=len(verdicts), unsupported=len(flags) - len(kept))
                start = len(case["snapshot"].get("findings") or [])
                for i, f in enumerate(kept, start + 1):
                    f["n"] = i
                flags = kept
            except Exception as exc:  # flags stay, the lawyer is told the check did not run
                check = {"error": str(exc)[:200]}
        used = {c for f in flags for c in f["cite"]}
        citations = [{**verified[c[2:]], "id": c} for c in sorted(used)]
        case = cases.load(DATA, case_id)  # reload: the lawyer may have saved work meanwhile
        case["draft_review"] = {"findings": flags, "citations": citations, "ran_at": cases._now(),
                                "reply": str(payload.get("reply") or "")[:1000], "dropped": len(dropped),
                                "support_check": check}
        cases.save(DATA, case)
        return lawyer_view(case)
    except Exception as exc:
        raise fail(exc) from exc


@app.get("/api/lawyer/cases/{case_id}/contract.pdf", dependencies=[Depends(local_settings_request)])
def lawyer_final_contract(case_id: str) -> FileResponse:
    try:
        case = cases.load(DATA, case_id)
    except KeyError as exc:
        raise HTTPException(404, "Case not found") from exc
    return final_contract_file(case)


@app.get("/api/lawyer/cases/{case_id}/contract.docx", dependencies=[Depends(local_settings_request)])
def lawyer_final_contract_docx(case_id: str) -> FileResponse:
    try:
        case = cases.load(DATA, case_id)
    except KeyError as exc:
        raise HTTPException(404, "Case not found") from exc
    return final_contract_file(case, "docx")


@app.get("/api/lawyer/cases/{case_id}/verified.pdf", dependencies=[Depends(local_settings_request)])
def lawyer_verified_pdf(case_id: str) -> FileResponse:
    path = cases.verified_path(DATA, case_id) if re.fullmatch(r"[a-f0-9]{32}", case_id) else None
    if not path or not path.is_file():
        raise HTTPException(404, "Not approved yet")
    return FileResponse(path, media_type="application/pdf", filename="verified-review.pdf")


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
                   lang: str | None = None, focus: int | None = None, checker=None) -> dict[str, Any]:
    """One user turn: fill schema -> model with tools -> verify -> (search again once) -> ask or draft."""
    checker = checker or (run_plain if runner is None else None)  # tests with a fake agent skip the real check
    runner = runner or run_model
    state = load_state(DATA, sid, domain_id)
    cfg = load_domain(state["domain"])
    prefs = store.preferences(sid)
    prefill_from_profile(cfg, state, prefs)
    # old free-text profile entries (e.g. "Verbraucher gegenüber Unternehmer (Fitnessstudio)") are rewritten to the
    # clean option, so no detail of an earlier contract follows the user into new conversations
    for p in cfg["parameters"]:
        key, item = p.get("profile_key"), state["params"].get(p["name"], {})
        old = next((x for x in prefs if x["name"] == key), None) if key else None
        if old and item.get("source", {}).get("type") == "profile" and item.get("value") != old["value"]:
            store.set_preference(sid, key, item["value"], old.get("source", ""))
    prefs = store.preferences(sid)
    history, files = store.messages(sid), store.files(sid)
    state["has_files"] = bool(files)  # an uploaded document can stand in for a pasted clause
    doc_text = workspace.upload_text(store, sid) if files else ""
    uploads = workspace.upload_evidence(store, sid)  # every uploaded page is in the agent's workspace
    all_evidence = lambda: evidence.read(DATA, sid) + uploads
    workspace.build(store, sid, cfg, state, prefs, state.get("draft"))
    # code interpreter: the conversation's originals (and an approved final contract) go to /work/inputs
    approved = cases.latest_for_session(DATA, sid)
    finals = []
    if approved and approved["status"] == "approved":
        for ext in ("pdf", "docx"):
            finals.append((cases.final_path(DATA, approved["id"], ext), cases.final_filename(approved, ext)))
    sandbox.prepare(DATA, sid, session_originals(sid), finals)
    turn_started = time.time()
    retry_note, steps = "", []
    # a selected flagged clause: this turn is about that clause only (the engine enforces it in apply_result)
    selected = next((f for f in (state.get("draft") or {}).get("findings", []) if f.get("n") == focus), None) if focus else None
    for attempt in range(2):
        run_id = uuid.uuid4().hex
        system, prompt = build_prompt(cfg, state, mode, message, history, files, prefs, retry_note, lang, doc_text, selected)
        payload = parse_payload(await runner(provider, store, sid, system, prompt, run_id))
        run_evidence = evidence.read(DATA, sid, run_id)
        steps += [{k: e.get(k) for k in ("type", "query", "hits", "law", "paragraph", "as_of", "file_id", "pages", "question", "tool", "target", "language", "exit", "files", "error")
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
        response = apply_result(cfg, state, mode, payload, all_evidence(), message, merged, lang, doc_text, selected)
        searchable = [m for m in response["missing"] if "file" in (param(cfg, m) or {}).get("sources", [])]
        searched = any(e.get("type") in {"search", "workspace"} for e in run_evidence)
        if attempt == 0 and searchable and files and not searched and not selected:
            retry_note = (f"Required parameters {searchable} are still missing and you did not search. "
                          "Look in the uploaded files now (Grep/Read in uploads/, or search_chunks); only ask the user if nothing is found.")
            continue
        break
    # Support check: a separate call without tools judges whether each cited source really backs its claim
    if checker and response.get("blocks") and not selected:
        claims = support.items(state, response)
        if claims:
            try:
                raw = await checker(provider, *support.prompt(claims, lang or detect_lang(message)))
                summary = support.apply(cfg, state, response, mode, support.parse(raw, claims), lang or detect_lang(message))
                steps.append({"type": "support_check", **summary})
            except Exception as exc:  # never silent: the results stay, and the user is told the check did not run
                response["support_check"] = {"error": str(exc)[:200]}
                response.setdefault("warnings", []).append(f"Support check did not run: {exc}")
                steps.append({"type": "support_check", "error": str(exc)[:200]})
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
    # files the agent made in the sandbox this turn are offered for download with the reply
    response["files"] = sandbox.outputs(DATA, sid, since=turn_started - 1)
    if response["files"] and response.get("question") and str(payload.get("reply") or "").strip() \
            and not payload.get("sections") and not payload.get("findings"):
        # a pure file job (convert, add a logo, ...): answer it; the review's open question can wait for a review
        response.update(reply=short_reply(str(payload["reply"]), lang or detect_lang(message), True, max_sentences=3),
                        question=None)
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
        response = await run_turn(sid, req.message, req.mode, req.domain, selected_provider(DATA), lang=req.lang,
                                  focus=req.focus)
        store.add_message(sid, "user", req.message)
        store.add_message(sid, "assistant", str(response.get("reply", "")))
        blocks = response.get("blocks") or []
        if blocks:
            title = str(response.get("draft_title") or "Contract draft")[:120]
            citations = response.get("citations") or []
            path = DATA / sid / "draft.pdf"
            render_pdf(path, title, blocks, citations, lang=req.lang or detect_lang(req.message))
            (DATA / sid / "draft.json").write_text(
                json.dumps({"title": title, "blocks": blocks, "citations": citations,
                            "findings": response.get("findings") or []}, ensure_ascii=False),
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
