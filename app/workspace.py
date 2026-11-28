"""The harness: the agent's workspace, holding everything it may use, opened only when needed.

Each turn the engine builds one read-only folder per session (outside the repo, so no project settings leak in):

    README.md                     the index: what is where, one line per skill and knowledge note
    uploads/INDEX.md              file_id, filename, page count of every upload
    uploads/<file_id>__<name>/page-001.txt ...   every uploaded page as plain text
    skills/<name>/SKILL.md        playbooks in the Agent Skills format (name + description up front):
                                  shared ones from harness/skills/, domain ones from domains/<id>/skills/
    knowledge/notes/*.md          domain know-how (domains/<id>/knowledge/), each with a title and description
    knowledge/law/INDEX.md        law library: every paragraph of an allowed law fetched before (data/ris_cache),
    knowledge/law/<LAW>-<n>.md    verbatim, split into Abs./Z, in the version closest to the contract date
    domain.json, state.json, profile.json, draft.json

Progressive disclosure: the agent first sees only the index (names and one-line descriptions) and opens a
skill, note or law text when the task needs it. It explores with Read/Grep/Glob; it cannot write, run shell
commands or leave the folder. Knowledge is a map, not evidence: the engine accepts a legal citation only if
the tools fetched it (fetch_ris) for the right date, and a file citation only if its quote is verbatim on that
page of the upload (see `upload_evidence`). A separate support check then tests that each quote backs its claim.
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
HARNESS_DIR = ROOT / "harness"

README = """# Workspace

You are working on a task for the user. Everything you may look at is in this folder (read-only).
Start here, then open only what the task needs.

- `uploads/INDEX.md`  the uploaded files: file_id, name, number of pages
- `uploads/<file_id>__<name>/page-NNN.txt`  the full text of each uploaded page (cite as file_id + page + exact quote)
- `skills/<name>/SKILL.md`  playbooks: open the ones whose description fits the task BEFORE you start
- `knowledge/notes/`  short notes with know-how for this domain
- `knowledge/law/INDEX.md`  law library: paragraphs fetched before, verbatim. A map to find the right Abs./Z;
  to cite law, fetch it with `fetch_ris` for the right date
- `domain.json`  the parameter schema, allowed laws and the report sections you must fill
- `state.json`  what is already known about this case and where each value came from
- `profile.json`  remembered facts about the user
- `draft.json`  the document the user currently sees (if any)

Use Grep, Glob and Read as often as you need. Use the MCP tools for what is not in this folder
(RIS law text, official web pages, the document library, asking the user).

To make or change files (convert Word/PDF, edit a document, add a logo, build a table) use the `run_code` tool:
it runs Python or bash in a sandbox where /work/inputs/ holds the original uploads and /work/out/ is where results
for the user go. This folder here is read-only; the sandbox is where you work on files.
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


# ---------------------------------------------------------------- skills and knowledge

def frontmatter(text: str) -> tuple[dict[str, str], str]:
    """`---\\nname: x\\ndescription: y\\n---\\nbody` -> ({name, description}, body). No frontmatter -> ({}, text)."""
    m = re.match(r"---\s*\n(.*?)\n---\s*\n?", text, re.S)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, text[m.end():]


def _first_line(body: str, fallback: str) -> str:
    return next((ln.strip("# ").strip() for ln in body.splitlines() if ln.strip()), fallback)


def skill_list(domain_id: str) -> list[dict[str, Any]]:
    """Shared harness skills, then the domain's. A domain skill with the same name replaces the shared one.
    Accepts the Agent Skills layout (<name>/SKILL.md) and plain <name>.md files."""
    found: dict[str, dict[str, Any]] = {}
    for scope, folder in (("shared", HARNESS_DIR / "skills"), ("domain", DOMAINS_DIR / domain_id / "skills")):
        if not folder.is_dir():
            continue
        files = sorted(folder.glob("*/SKILL.md")) + sorted(folder.glob("*.md"))
        for f in files:
            meta, body = frontmatter(f.read_text(encoding="utf-8"))
            name = re.sub(r"[^a-z0-9-]", "-", (meta.get("name") or (f.parent.name if f.name == "SKILL.md" else f.stem)).lower())
            found[name] = {"name": name, "description": meta.get("description") or _first_line(body, name),
                           "source": f, "scope": scope}
    return list(found.values())


def knowledge_list(domain_id: str) -> list[dict[str, Any]]:
    folder = DOMAINS_DIR / domain_id / "knowledge"
    out = []
    for f in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        meta, body = frontmatter(f.read_text(encoding="utf-8"))
        out.append({"file": f.name, "title": meta.get("title") or _first_line(body, f.stem),
                    "description": meta.get("description", ""), "source": f})
    return out


def law_library(ris_cache: Path, laws: list[str], as_of: str | None) -> list[dict[str, Any]]:
    """Cached RIS paragraphs of the allowed laws, one entry per paragraph, in the version closest to `as_of`
    (the latest version on or before it, else the earliest after it)."""
    allowed = {x.casefold() for x in laws}
    versions: dict[tuple[str, str], list[Path]] = {}
    for f in ris_cache.glob("*.json") if ris_cache.is_dir() else []:
        m = re.fullmatch(r"(.+)_([0-9]+[a-z]?)_(\d{4}-\d{2}-\d{2})\.json", f.name)
        if m and m.group(1).casefold() in allowed:
            versions.setdefault((m.group(1), m.group(2)), []).append(f)
    out = []
    for (law, para), files in versions.items():
        files.sort(key=lambda p: p.stem[-10:])
        before = [p for p in files if not as_of or p.stem[-10:] <= as_of]
        pick = before[-1] if before else files[0]
        try:
            data = json.loads(pick.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        out.append({"law": law, "paragraph": para, "data": data, "versions": [p.stem[-10:] for p in files]})
    return sorted(out, key=lambda x: (x["law"], int(re.match(r"\d+", x["paragraph"]).group()), x["paragraph"]))


def _law_markdown(entry: dict[str, Any], as_of: str | None) -> str:
    d = entry["data"]
    lines = [f"# {d.get('law', entry['law'])} § {entry['paragraph']} ({d.get('title', '')})", "",
             f"Version in force on {d.get('as_of')} (in force from {d.get('effective_from') or '?'}). "
             f"Cached versions: {', '.join(entry['versions'])}.",
             f"Source: {d.get('citation_url', '')} · {d.get('attribution', 'Datenquelle: RIS (CC BY 4.0)')}", "",
             f"To cite: fetch_ris(\"{entry['law']}\", \"{entry['paragraph']}\", \"{as_of or 'contract date'}\"). "
             "This copy is for finding the right Abs./Z, not evidence.", ""]
    current = object()
    for s in d.get("segments") or []:
        if s.get("abs") != current:
            current = s.get("abs")
            lines += ["", f"## Abs. {current}" if current else "## (heading)"]
        lines.append(f"- {'Z ' + s['z'] + ': ' if s.get('z') else ''}{s.get('text', '')}")
    if not d.get("segments"):
        lines.append(d.get("text", ""))
    return "\n".join(lines) + "\n"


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

    readme = README
    skills = skill_list(cfg["id"])
    for s in skills:
        target = root / "skills" / s["name"]
        target.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(s["source"], target / "SKILL.md")
        # supporting files next to a SKILL.md (templates, examples) come along
        if s["source"].name == "SKILL.md":
            for extra in s["source"].parent.iterdir():
                if extra.is_file() and extra.name != "SKILL.md":
                    shutil.copyfile(extra, target / extra.name)
    if skills:
        readme += "\n## Skills (open the ones that fit)\n" + "\n".join(
            f"- `skills/{s['name']}/SKILL.md`: {s['description']}" for s in skills) + "\n"

    notes = knowledge_list(cfg["id"])
    if notes:
        (root / "knowledge" / "notes").mkdir(parents=True, exist_ok=True)
        for n in notes:
            shutil.copyfile(n["source"], root / "knowledge" / "notes" / n["file"])
        readme += "\n## Knowledge notes\n" + "\n".join(
            f"- `knowledge/notes/{n['file']}`: {n['title']}. {n['description']}" for n in notes) + "\n"

    from .domain import ris_date  # local import: domain does not depend on the workspace
    as_of = ris_date(cfg, state) if cfg.get("ris_date_parameter") in state.get("params", {}) else None
    library = law_library(store.root / "ris_cache", cfg.get("laws") or [], as_of)
    if library:
        (root / "knowledge" / "law").mkdir(parents=True, exist_ok=True)
        rows = ["# Law library", "",
                f"Paragraphs fetched from RIS before, verbatim{' (version closest to ' + as_of + ')' if as_of else ''}. "
                "Use them to find the right paragraph and Abs./Z; to cite, call fetch_ris for the right date.", "",
                "| file | paragraph | version | first words |", "|---|---|---|---|"]
        for e in library:
            name = f"{e['law']}-{e['paragraph']}.md"
            (root / "knowledge" / "law" / name).write_text(_law_markdown(e, as_of), encoding="utf-8")
            first = " ".join(str(e["data"].get("text", "")).split())[:90]
            rows.append(f"| {name} | {e['law']} § {e['paragraph']} | {e['data'].get('as_of')} | {first} |")
        (root / "knowledge" / "law" / "INDEX.md").write_text("\n".join(rows) + "\n", encoding="utf-8")
        readme += f"\n## Law library\n- `knowledge/law/INDEX.md`: {len(library)} cached paragraphs of " \
                  f"{', '.join(sorted({e['law'] for e in library}))}\n"
    (root / "README.md").write_text(readme, encoding="utf-8")

    dump = lambda name, value: (root / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    dump("domain.json", {k: v for k, v in cfg.items() if k != "clause_rules"} | {"clause_rules_unverified_hints": cfg.get("clause_rules", [])})
    dump("state.json", state.get("params", {}))
    dump("profile.json", preferences)
    dump("draft.json", draft or {})
    return root
