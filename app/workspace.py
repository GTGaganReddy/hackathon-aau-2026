"""The agent's workspace: a read-only folder with everything it may look at.

Each turn the engine materialises one folder per session (outside the repo, so no project settings leak in):

    README.md          what is where
    uploads/INDEX.md   file_id, filename, page count of every upload
    uploads/<file_id>__<name>/page-001.txt ...   every uploaded page as plain text
    skills/*.md        the domain's playbooks (domains/<id>/skills/), read on demand
    domain.json        the parameter schema, rules and report sections
    state.json         what is already known (with sources), profile.json, draft.json

The agent explores it with Read/Grep/Glob and loops as long as it needs. It cannot write, run
shell commands or leave the folder. Whatever it concludes is still checked by the engine:
a file citation is accepted only if its quote appears verbatim on that page of the upload
(see `upload_evidence`), RIS and web citations only if the MCP tools really fetched them.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from .store import Store

ROOT = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT / "domains"

README = """# Workspace

You are reviewing documents for the user. Everything you may look at is in this folder (read-only).

- `uploads/INDEX.md`  the uploaded files: file_id, name, number of pages
- `uploads/<file_id>__<name>/page-NNN.txt`  the full text of each uploaded page (cite as file_id + page + exact quote)
- `skills/`  playbooks for this kind of task. Read the ones that apply before you analyse.
- `domain.json`  the parameter schema, allowed laws and the report sections you must fill
- `state.json`  what is already known about this case and where each value came from
- `profile.json`  remembered facts about the user
- `draft.json`  the document the user currently sees (if any)

Use Grep, Glob and Read as often as you need. Use the MCP tools for what is not in this folder
(RIS law text, official web pages, the document library, asking the user).
"""


def path(sid: str) -> Path:
    return Path(tempfile.gettempdir()) / "clause-workspaces" / re.sub(r"[^A-Za-z0-9_-]", "", sid)


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:60] or "file"


def _pages(store: Store, sid: str, f: dict[str, Any]) -> list[dict[str, Any]]:
    count = int(f.get("page_count") or 0)
    if count < 1:
        return []
    try:
        return store.window(sid, f["id"], 1, count).get("pages", [])
    except (KeyError, ValueError):
        return []


def upload_text(store: Store, sid: str, max_chars: int = 400_000) -> str:
    """All uploaded text, for keyword hints (not for citations)."""
    parts = [p.get("text", "") for f in store.files(sid) for p in _pages(store, sid, f)]
    return "\n".join(parts)[:max_chars]


def upload_evidence(store: Store, sid: str) -> list[dict[str, Any]]:
    """One evidence record per uploaded page. The agent has the whole upload in its workspace, so a file
    citation counts if its quote is on that page; the engine checks the quote, not whether a tool was called."""
    out = []
    for f in store.files(sid):
        for p in _pages(store, sid, f):
            out.append({"type": "file", "file_id": f["id"], "filename": f["filename"],
                        "pages": [p["page"]], "text": p.get("text", "")})
    return out


def skills_dir(domain_id: str) -> Path:
    return DOMAINS_DIR / domain_id / "skills"


def skill_list(domain_id: str) -> list[dict[str, str]]:
    out = []
    folder = skills_dir(domain_id)
    for f in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        first = next((ln.strip("# ").strip() for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()), f.stem)
        out.append({"file": f.name, "title": first})
    return out


def build(store: Store, sid: str, cfg: dict[str, Any], state: dict[str, Any],
          preferences: list[dict[str, str]], draft: dict[str, Any] | None = None) -> Path:
    root = path(sid)
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    (root / "uploads").mkdir(parents=True, exist_ok=True)

    files = store.files(sid)
    index = ["# Uploaded files", "", "| file_id | name | pages |", "|---|---|---|"]
    for f in files:
        index.append(f"| {f['id']} | {f['filename']} | {f['page_count']} |")
        folder = root / "uploads" / f"{f['id']}__{_safe(f['filename'])}"
        folder.mkdir(parents=True, exist_ok=True)
        for p in _pages(store, sid, f):
            (folder / f"page-{int(p['page']):03d}.txt").write_text(p.get("text", ""), encoding="utf-8")
    if not files:
        index.append("| (none) | | |")
    (root / "uploads" / "INDEX.md").write_text("\n".join(index) + "\n", encoding="utf-8")

    skills = skills_dir(cfg["id"])
    if skills.is_dir():
        shutil.copytree(skills, root / "skills")
    readme = README
    listed = skill_list(cfg["id"])
    if listed:
        readme += "\n## Skills for this domain\n" + "\n".join(f"- `skills/{s['file']}`: {s['title']}" for s in listed) + "\n"
    (root / "README.md").write_text(readme, encoding="utf-8")

    dump = lambda name, value: (root / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    dump("domain.json", {k: v for k, v in cfg.items() if k != "clause_rules"} | {"clause_rules_unverified_hints": cfg.get("clause_rules", [])})
    dump("state.json", state.get("params", {}))
    dump("profile.json", preferences)
    dump("draft.json", draft or {})
    return root
