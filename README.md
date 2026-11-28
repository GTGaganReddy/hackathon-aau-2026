# Clause Studio – the $15-an-hour expert

A domain-agnostic agent that lets a non-expert finish a professional task:
**Task → Understand → Decide → Done**, with a verifiable, cited report.

A domain is only a JSON file in [`domains/`](domains/):

| Part | What it says | Example (`consumer_contract.json`) |
|---|---|---|
| `parameters` | what we must know, per mode, with allowed sources | `contract_date` (sources: input, file, user) |
| sources | `input` / `profile` / `file` (RAG page) / `user` + allowed RIS `laws` | `["KSchG", "ABGB", "MRG"]` |
| `clause_rules` | **unverified** search hints clause → paragraph, with `verify_terms` checked against live RIS text | price change → KSchG § 6 Abs. 1 Z 5 |
| `output` | report sections, `depends_on` parameters, `requires_citation` | `assessment` needs citations |

Domain B ([`event_permit_carinthia.json`](domains/event_permit_carinthia.json)) is a config-only draft: it collects the event facts and refuses permit statements until an official source is retrieved.

## Getting started (new team members start here)

You need: **Python 3.11+** (3.13 tested), **Git**, and a **Claude account** (Pro or higher) – no API keys.

**1. Get the code** (accept the GitHub invitation first)
```bash
git clone https://github.com/GTGaganReddy/hackathon-aau-2026.git
cd hackathon-aau-2026
```

**2. Install** (once, ~2 minutes)

| Windows (PowerShell) | macOS / Linux |
|---|---|
| `python -m venv .venv` | `python3 -m venv .venv` |
| `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` | `.venv/bin/python -m pip install -r requirements.txt` |

Below, `PY` means `.\.venv\Scripts\python.exe` (Windows) or `.venv/bin/python` (macOS/Linux).

**3. Connect your own Claude account** (once; opens the browser)
```bash
PY scripts/claude_login.py            # sign in
PY scripts/claude_login.py --status   # should print: Signed in: True
```

**4. Start the app**
```bash
PY scripts/warm_ris_cache.py                                  # optional: caches the law texts
PY -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload
```
Open **http://127.0.0.1:8765/** – the header should say *Agent ready*. `--reload` restarts the server when you save a Python file; for HTML/CSS/JS changes just refresh the browser (Ctrl+F5).

**5. Try it** (answers take 10–30 s)
1. Type: `Bitte prüfe: „Das Studio ist berechtigt, den Monatsbeitrag jederzeit nach eigenem Ermessen zu erhöhen.“`
2. It asks one question at a time – answer e.g. `Als Privatperson, am 2024-03-01.`
3. The report appears on the right, with numbered sources and "Datenquelle: RIS".
4. Then: `Korrektur: Der Vertrag wurde am 2026-02-01 abgeschlossen.` – only the affected parts change.
5. Add `?details=1` to the URL to see what the agent collected and checked behind the scenes.

**Review a whole contract:** upload it and write "review this". The contract opens on the right with every problem highlighted; hover a highlight for the reason, click it to discuss or fix just that clause in the chat (shown as a redline).

**Lawyer review (demo):** after a review, press *⚖ Ask a lawyer* (notary yes/no, then a message). Open **http://127.0.0.1:8765/lawyer** in a second tab: cases on the left, chat with the AI about the case in the middle, the contract on the right. Click a flag to approve/reject it or edit its wording, then *Approve & sign*. The customer then downloads a verified PDF with the lawyer's review and the contract as approved. No logins: the lawyer page works only on the same computer.

**6. Check nothing is broken:** `PY -m unittest discover -s tests` (all tests must pass).

**Troubleshooting**
- *Connect an agent* / not ready → run step 3 again; Settings (⚙) must show "Claude account · Signed in".
- Port 8765 busy → use `--port 8766` and open that port.
- Claude usage limit reached → wait, or switch to the ChatGPT account in Settings.
- `.env` is optional; you only need it for the document library (OpenAI key for embeddings). Never commit `.env`.

**Working with Git** – never push to `main` directly:
```bash
git checkout -b ui/progress-checklist      # one branch per task
git add -A && git commit -m "Add progress checklist"
git push -u origin ui/progress-checklist   # then open a Pull Request on GitHub
```

## Run (owner setup, Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env          # optional: OpenAI key for the library RAG, Office MCP values
.\.venv\Scripts\python.exe scripts\warm_ris_cache.py   # caches RIS texts for offline use
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765/`. Keep it on localhost (no multi-user auth).

### Sign in with your own accounts (no API keys)

- **Claude account (default):** the app runs the official Claude Code CLI (`claude -p`) with your own login.
  The CLI ships with `claude-agent-sdk`; sign in once with `scripts/claude_login.py`.
- **ChatGPT account (Codex):** Settings → *Connect ChatGPT* (device code), or once in a terminal:
  `& "$env:LOCALAPPDATA\OpenAI\Codex\bin\<version>\codex.exe" login`.
  The Codex desktop app's binary is found automatically; set `CODEX_BIN` otherwise.

Choose the runner in **Settings**. API-key runners remain available as an option but are not needed.
Before the demo, check a provider live (≈1 minute): `.\.venv\Scripts\python.exe scripts\demo_check.py [claude_account|codex_account]`.
Speed: the Claude runner uses `--effort low` by default (`CLAUDE_EFFORT`, ≈25 % faster in our runs); answers take ~10–25 s.
These are personal, local logins on your own machine; do not host this app for other users with your account.

## The harness: skills, knowledge, grounding

Everything the agent may use is assembled per turn into one read-only workspace ([`app/workspace.py`](app/workspace.py)).
The agent first sees only an index (one line per item) and opens what the task needs (progressive disclosure).

| What | Where (repo) | In the workspace |
|---|---|---|
| Shared skills, for every domain | `harness/skills/<name>/SKILL.md` | `skills/<name>/SKILL.md` |
| Domain skills (same name overrides a shared one) | `domains/<id>/skills/<name>/SKILL.md` | `skills/<name>/SKILL.md` |
| Domain know-how notes | `domains/<id>/knowledge/*.md` | `knowledge/notes/` |
| Law library: every allowed paragraph fetched before, verbatim, in the version closest to the contract date | `data/ris_cache/` (local) | `knowledge/law/` |

Skills use the [Agent Skills](https://github.com/anthropics/skills) format: a `SKILL.md` with `name` and a `description`
that says *when* to use it. Knowledge notes have `title` and `description`. To add know-how to a domain, drop a file in.

Grounding is enforced outside the model, in three layers:
1. **Provenance**: a citation counts only if its source was really fetched (RIS for the contract date, allowed web page)
   or its quote is verbatim on that page of the upload ([`app/domain.py`](app/domain.py)).
2. **Support check**: after each review, a separate model call with no tools judges only "does this quote back this claim?"
   Unsupported claims are removed, partly supported ones are marked ([`app/support.py`](app/support.py)).
3. **Refusal**: if nothing sourced remains, the app refuses instead of answering.

Knowledge is a map, not evidence: the agent uses it to find the right source quickly, then has to fetch and quote it.

## Code interpreter (Docker)

The agent has a `run_code` tool: Python or bash in a Docker container, like a coding agent, but never on your computer.
Each conversation has a work folder (`data/<sid>/work/`, mounted at `/work`): `inputs/` holds the uploaded originals
(and `inputs/final/` the lawyer-approved contract), and every file the agent writes to `out/` appears as a download
in its chat reply. Inside: LibreOffice (real Word ↔ PDF), python-docx, PyMuPDF, pdf2docx, Pillow, requests, pandas,
internet access. Outside: nothing (only that folder, unprivileged user, no capabilities, memory/CPU/time limits;
your Claude/ChatGPT login never enters the container). Ask e.g. *"put this logo at the top and give me a PDF"*.

Setup once: install and start **Docker Desktop**, then `docker build -t clause-sandbox sandbox` (≈5 min).
`/api/sandbox` says whether it is ready. `SANDBOX_NETWORK=none` in `.env` cuts the container's internet access.
The legal review itself stays read-only and grounded; code output is never accepted as a legal source.

## How a turn works

1. The engine loads the domain config and the session state (`data/<sid>/state.json`), fills parameters from the profile,
   and builds the agent's **workspace** ([`app/workspace.py`](app/workspace.py)), a read-only folder in the system temp dir:
   every uploaded page as text (`uploads/<file_id>__<name>/page-NNN.txt`), the domain's **skills** (`domains/<id>/skills/*.md`,
   playbooks the agent reads when they apply), `domain.json`, `state.json`, `profile.json` and the current draft.
   The agent explores it with `Read`/`Grep`/`Glob` in as many steps as it needs (no shell, no writes, no web); each step is shown in the facts panel.
   With an uploaded contract it reviews the whole document; it does not ask for a pasted clause (`waived_if_files` in the domain config).
   It may also return `proposed_parameters` (facts the schema lacks); they are shown as agent-proposed and never gate or replace a schema parameter.
2. The model (Claude Code or Codex) gets the schema, known/missing parameters, the workspace and these MCP tools (stdio MCP, [`app/codex_tools.py`](app/codex_tools.py)):
   `search_chunks`, `open_file_page`, `fetch_ris`, `web_fetch` (https, only the domain's `web_sources` allowlist),
   `ask_user`, `remember_preference`, `analyze_files` (Bubble Pro file analysis), `run_python_analysis` (local Docker fallback).
   Every retrieved source is logged to `data/<sid>/evidence.jsonl`.
3. The engine checks the answer ([`app/domain.py`](app/domain.py)):
   - parameter values only from allowed sources; a file source must name a real page of an upload (or a library page that was opened);
     a file citation counts only if its quote is verbatim on that page
   - missing required parameter + uploaded files + no search yet → one retry that must search; then **ask the user** (no draft on guesses)
   - every citation must match logged evidence; RIS citations must be for the relevant date (contract date).
     If the user just gave/corrected the date, the engine fetches that version itself, and quotes must appear verbatim in it
   - a cited Abs./Z. must exist in the RIS XML structure and contain the quote, otherwise it is removed from the label;
     web citations need a fetched page and a verbatim quote
   - at most one question per turn (the model's question if it is a single one, else the configured question)
   - statements in `requires_citation` sections without a verified citation are removed; if nothing cited remains → **refusal**
   - when a parameter changes, only sections whose `depends_on` includes it are replaced
4. Output: chat reply + facts panel (parameters, missing, mapping checks, steps) + PDF report with numbered sources and "Datenquelle: RIS (CC BY 4.0)".

RIS: OGD API v2.6, law selected by *Gesetzesnummer*, paragraph selected by its ELI path (`/P6/` vs `/P6a/`), version by `Fassung.FassungVom`. Results are cached in `data/ris_cache/` and used when offline.

## Testing (for the team: do this after `git pull`)

Two parts: **A. automatic tests** (2 minutes, tells you if code is broken) and **B. a manual walk-through on the sample
contract** (15 minutes, tells you if the app works as a user sees it). Report what you find in the group chat with the
step number and a screenshot.

### Setup once (after `git pull`)

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt        # new packages, if any
```

1. **Docker Desktop**: install and start it (code interpreter). Check: `docker info` prints a version.
2. **Build the sandbox image** (≈ 5 min, once): `docker build -t clause-sandbox sandbox`
3. **OpenAI key** (only for the document library, embeddings `text-embedding-3-large`): in the app, Settings → *OpenAI API key*,
   or `OPENAI_API_KEY=...` in `.env`. Never commit it. Ask the owner for the demo key.
4. **Prepare the demo** (builds the sample contract, loads the EU Directive into the library, warms the law cache):
   `.\.venv\Scripts\python.exe demo\setup_demo.py`
5. **Sign in** to Claude (`scripts\claude_login.py`) or ChatGPT (Settings → Connect ChatGPT). Start the server in your own
   terminal: `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload`

### A. Automatic tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

**Expected: `Ran 53 tests ... OK`** (takes 20–40 s; the law tests need internet once, afterwards they use `data/ris_cache`).
A test that says *skipped* is fine (e.g. the Docker test when Docker is off). `FAIL` or `ERROR` is not: copy the
output and send it. One file at a time: `... -m unittest tests.test_lawyer -v`.

| Test file | What it proves |
|---|---|
| `tests/test_core.py` (19) | RIS fetch for the right paragraph and date (KSchG § 6 vs § 6a, ABGB § 879), clause rules checked against the law text, Abs./Z. checks, citations rejected when not fetched, refusal without sources, one question per turn, partial update when a fact changes, profile learning, a second domain by config only |
| `tests/test_workspace.py` (11) | Harness: skills and knowledge notes in the agent's folder, law library per contract date, whole-contract review without a pasted clause, file citations verbatim on the right page, clause-focused turns change only that clause, agent-proposed facts, profile stored as clean options |
| `tests/test_support.py` (4) | Support check: an unsupported claim is removed, partial support is marked, a failed check keeps results and says so |
| `tests/test_lawyer.py` (9) | Lawyer review: request with notary, autosave, approve/reject/edit flags, AI chat with verified sources, AI-drafted contract report and "Check this draft", verified PDF, **final contract** (Word edited in place, signature table kept, no stamp/notes) |
| `tests/test_sandbox.py` (3) | Code interpreter: inputs prepared, outputs offered, no path escape, a real run in Docker as a non-root user |
| `tests/test_rag.py` (4) | Library: ingest a 60-page PDF, hybrid search, ±5 page window widening, RRF formula, delete |
| `tests/test_smoke.py` (2), `tests/test_settings.py` (1) | Upload and search API; settings and key controls |

### B. Manual walk-through (sample files in `demo/`)

Sample contract: `demo/FitLife_Membership_Agreement.docx` (a fictional gym contract with **7 planted problems**).
Follow `demo/DEMO_SCRIPT.md` for the full story; the checklist below is what must work.

| # | Do | Expected |
|---|---|---|
| 1 | Open `http://127.0.0.1:8765/`, **New conversation**, upload the contract, write `Review this contract.` | After 1½–3 min: the contract opens with **7 numbered highlights** (4.3, 5.2, 5.4, 6.2, 7.2, 9.1, 9.2) and a list on top. No question asked (or one: "private person?" → answer *Yes*) |
| 2 | Hover a highlight | Card with the problem and the law quote. Click a green **RIS** tag: ris.bka.gv.at opens |
| 3 | **☰ Show report** | Report; every line has source tags. Some may say *partly supported* (the support check) |
| 4 | Click highlight **5.2**, press **Suggest a fair version** | ≈ 20 s later: old words struck through in red, new wording in green. Report and other flags unchanged |
| 5 | Click **9.1**, ask `Is this also unfair under EU law?` | Answer cites the **EU Directive 93/13/EEC, page 5** (library) next to KSchG § 6 Abs. 2 Z 7 (RIS). Needs step 3 of the setup |
| 6 | **⚖ Ask a lawyer** → notary **No** → a message → Send | Button says *⏳ Waiting for a lawyer* |
| 7 | Open `http://127.0.0.1:8765/lawyer`, click the case | Three columns: cases, AI chat, contract with the flags. The customer's message is shown |
| 8 | Click flag **4.3**, rewrite the wording, **Save wording**; click **5.2** → **✓ Approve flag** | Flag turns into a red/green redline; the progress bar counts |
| 9 | Ask the lawyer-side AI `Is clause 7.2 really void?` | Answer with numbered RIS sources |
| 10 | Enter your name, **Approve & sign** (if it warns about unchanged flags, click again) | Case moves to *Decided* |
| 11 | Back in the customer tab (≤ 15 s) | Button turns to **✓ Verified by …**. Click it: **Final contract (PDF)**, **Word**, **Lawyer's report** |
| 12 | Open the final contract | Only the contract, clause 4.3 with the lawyer's wording, **signature lines at the end**, no stamp, notes or sources. The Word file opens in Word with the original layout |
| 13 | In the chat: `Put this logo at the top and give me the contract as PDF: https://www.python.org/static/img/python-logo.png` | A download appears in the reply (PDF and Word) with the logo above the title |
| 14 | New conversation, `I would like to have a house rental agreement`, answer the questions | One question at a time; then a draft with source tags. **⚖ Ask a lawyer** → in `/lawyer` the case opens as *Draft & flags*; **AI report** shows open placeholders, facts used, legal basis; **Check this draft** adds flags |

Things to try to break it: upload a PDF instead of the Word file, a contract with no problems, a scanned PDF, an empty
message, two uploads, switching DE/EN, reloading the page in the middle of a lawyer review (work is autosaved).
Known limits: a PDF upload can't be edited in place, so its final contract is rebuilt from text; the lawyer page has
no login (localhost only); cases and the library are stored per computer in `data/`.

## Library RAG (copied from the Bubble Local RAG)

Big reference documents (e.g. 200-page PDFs) live in a local library index under `data/rag/`, built from the Bubble RAG components:

| Step | Component |
|---|---|
| extract | PyMuPDF → elements `{type: Title/NarrativeText/ListItem, text, page_number}` (headings by font size/bold) – [`app/rag/extract.py`](app/rag/extract.py) |
| chunk | Bubble `ImprovedChunker`, copied verbatim (section-aware, page numbers, section path, metadata context prefix) – [`app/rag/improved_chunker.py`](app/rag/improved_chunker.py) |
| embed | `text-embedding-3-large` via any OpenAI-compatible `/embeddings` (`OPENAI_API_KEY`) |
| store | Qdrant local mode (vectors + payload: file, title, pages, section) + SQLite FTS5 (lexical) |
| search | semantic + lexical fused with RRF k=60 (Bubble `_fuse_hybrid_results`); a hit spanning several pages is centred on the page that matches the query |
| read | `open_file_page` returns ±5 pages around the hit from the stored original; reading the same spot again widens to ±10, then ±20 (`RAG_WINDOW_STEPS`) |

```powershell
.\.venv\Scripts\python.exe scripts\ingest_library.py "C:\docs\Mietrecht_Kommentar.pdf" --title "Mietrecht Kommentar"
.\.venv\Scripts\python.exe scripts\ingest_library.py "C:\docs\folder"        # all PDFs/DOCX/TXT/MD
.\.venv\Scripts\python.exe scripts\ingest_library.py --list
.\.venv\Scripts\python.exe scripts\ingest_library.py --search "Kaution Rückzahlung"
```

Or in the UI: Sources → *Add to library*. Session uploads (the contract under review) stay in the per-conversation store; `search_chunks` searches both.
If the embedding key is missing, library search fails with a clear message (no silent fallback).

**Code interpreter:** the Bubble Pro file analysis service (`POST {BUBBLE_ANALYSIS_URL}/analyze`, multipart question + files ≤ 5) is still used remotely via `analyze_files`; untested here because the service was not running.

## UI language

The header toggle switches the UI between German and English; replies and the configured questions follow it.

## Data handling

Messages and retrieved evidence are sent to Anthropic (Claude) or OpenAI (Codex) for processing. Library chunks and search queries are sent to the embedding provider (OpenAI by default) when indexing and searching. Uploads stay local until a tool selects their text. RIS queries go to the Austrian government API. `OFFICE_MCP_URL`/`OFFICE_MCP_TOKEN` enable editable Word output. `run_python_analysis` uses local Docker (`python:3.13-slim`, no network).

## Code map

- `domains/*.json` – domain configs (the only thing a new domain needs)
- `harness/skills/` – shared skills; `domains/<id>/skills/`, `domains/<id>/knowledge/` – domain skills and notes
- `app/workspace.py` – the harness (workspace, skills, knowledge, law library); `app/support.py` – support check
- `app/cases.py`, `static/lawyer.*` – lawyer review (Counsel desk at /lawyer)
- `app/domain.py` – engine: state, prompt, parameter merge, citation verification, refusal, partial updates
- `app/runners.py` – Claude Code CLI runner + dispatch; `app/codex_agent.py` – Codex CLI runner
- `app/codex_tools.py` – shared MCP tool server (logs evidence); `app/evidence.py` – evidence log
- `app/rag/` – library RAG (Bubble chunker, extraction, Qdrant + FTS5, RRF, page windows); `scripts/ingest_library.py`
- `app/services.py` – RIS (with cache), official web pages, Bubble file analysis, Office MCP; `app/store.py` – session uploads, memory
- `app/providers.py` – CLI discovery and login status; `app/main.py` – HTTP API; `static/` – UI
