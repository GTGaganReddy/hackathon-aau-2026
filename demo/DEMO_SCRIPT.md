# Demo script: Clause Studio (≈ 8 minutes)

The story: **Anna**, a private person in Klagenfurt, is about to sign a gym membership. She uploads it, sees what is
wrong, fixes one clause herself, asks a real lawyer to sign it off, and gets a contract she can sign.

Contract: [`FitLife_Membership_Agreement.docx`](FitLife_Membership_Agreement.docx), 2 pages, seven planted problems
(the rest of the contract is fair). In the dry run the agent found all seven in about 2 minutes.

| Clause | Problem | Law the agent cites |
|---|---|---|
| 4.3 | Studio may raise the fee at its own discretion | KSchG § 6 Abs. 1 Z 5 |
| 5.2 | Termination only by registered letter | KSchG § 6 Abs. 1 Z 4 |
| 5.4 | Automatic 12-month renewal, silence = consent, no reminder | KSchG § 6 Abs. 1 Z 2 |
| 6.2 | No liability even for personal injury | KSchG § 6 Abs. 1 Z 9 |
| 7.2 | Full fees while the studio is closed for its own reasons | KSchG § 6 Abs. 1 Z 6 · ABGB § 879 Abs. 3 |
| 9.1 | Arbitral tribunal appointed by the studio | KSchG § 6 Abs. 2 Z 7 |
| 9.2 | Exclusive court in Vienna | KSchG § 14 |

## Before the demo (10 minutes earlier)

1. **Docker Desktop** is running (code interpreter).
2. Start the server in your own terminal (so it keeps running):
   `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload`
3. `.\.venv\Scripts\python.exe demo\setup_demo.py`: builds the contract, loads the EU Directive into the library
   (embeddings with text-embedding-3-large), warms the RIS cache. Needs the OpenAI key (Settings → OpenAI API key).
4. Browser tab 1: `http://127.0.0.1:8765/` → **New conversation**, language **EN**. The header says *Agent ready*.
5. Browser tab 2: `http://127.0.0.1:8765/lawyer`. Lawyer name already typed once (it is remembered).
6. Your profile already says *private person*, so the agent will not ask. (On a fresh machine it asks once: answer
   "Yes, as a private person.")
7. Have `demo/FitLife_Membership_Agreement.docx` ready in Explorer.

## 1. The problem (30 s)

> "Most people sign contracts they don't understand. A lawyer costs 200 euros an hour. Clause Studio is the
> 15-euro expert: it reads the whole contract, checks every point against Austrian law, and only says what it can
> prove."

## 2. Upload and review (2–3 min, mostly waiting: talk over it)

1. Drag the contract into the chat (or **＋**). Write: **`Review this contract.`** → send.
2. While it works (≈ 2 min), say what happens underneath (the architecture page helps):
   - "The agent works in a harness: the contract, skills that tell it how to review, and knowledge notes. It opens
     only what it needs."
   - "It checks the law live in **RIS**, the official Austrian legal database, for the date the contract was signed."
   - "Every citation is checked by the engine, not the AI: was the paragraph really fetched, for the right date, is
     the quote word for word in it?"
   - "Then a second AI call with no tools reads each claim with its quote and asks only: does this source support it?"
3. The contract opens on the right with **7 numbered highlights** and the list on top.

## 3. Understand the problems (1 min)

1. **Hover** highlight **6.2** (liability): the problem and the exact words of KSchG § 6 Abs. 1 Z 9.
   > "Every flag is the exact wording of the contract, and every reason is backed by the law text it quotes."
2. Click a green **RIS** tag: the paragraph opens on ris.bka.gv.at, the real source.
3. Optional: **☰ Show report** for the written assessment with a source tag on each line, then back.

## 4. Fix one clause yourself (1 min)

1. **Click** highlight **5.2** (registered letter). It appears above the chat box.
2. Press **Suggest a fair version**.
3. After ≈ 20 s the clause shows as a redline: old words struck through, new wording in green.
   > "Only that clause changed. The rest of the report and the other flags are untouched; the engine enforces that."

### Optional: the RAG moment (1 min)

Click highlight **9.1** (arbitration) and ask: **`Is this also unfair under EU law?`**
The agent searches the document library, finds the **EU Unfair Terms Directive 93/13/EEC, Annex point (q)** on page 5,
and cites it next to the Austrian paragraph.
> "Austrian law comes live from RIS. Documents that are not in RIS, like EU directives or a law firm's own guides,
> go into the library: chunked by section, embedded, searched semantically and by keyword. Same rule: quoted word
> for word or it does not count."

## 5. Ask a real lawyer (30 s)

1. Top right: **⚖ Ask a lawyer**.
2. *Do you also need a notary?* → **No** (a gym contract needs none; see the note below).
3. Message: **`I want to be able to cancel by e-mail. Is the rest OK to sign?`** → **Send to a lawyer**.
4. The button now says **⏳ Waiting for a lawyer**.

## 6. The lawyer's side (2 min) – switch to tab 2

1. The case is under **Open**. Click it. Left: cases. Middle: AI assistant. Right: the contract with the AI's flags.
   > "The lawyer doesn't start from zero. They check the AI's work."
2. Click flag **4.3** (price increase) → in the editor, replace the wording with:
   **`may adjust the monthly fee once per calendar year in line with the Austrian consumer price index (VPI 2020), with at least one month's written notice`** → **Save wording** (the flag turns into a red/green redline).
3. Click flag **5.2**: the customer's fix is already there → **✓ Approve flag**.
4. Optional: ask the AI in the middle: **`Is clause 7.2 really void, or only grossly disadvantageous?`**: it answers
   with RIS citations.
5. Approve the other flags quickly (**✓ Approve flag**), or leave them: Approve & sign will remind you once that
   approved flags without new wording stay unchanged; click it again to sign as it is.
6. Bottom: your name, note **`Fine to sign with these changes.`** → **Approve & sign**.

## 7. Back to Anna (30 s) – tab 1

1. Within ~10 s: **✓ Verified by …** in the header, and a chat message.
2. Click it. Two (three) downloads:
   - **Final contract**: just the contract with the approved changes, Anna's own layout, ready to sign (PDF).
   - **Final contract as Word file**: her own document, only the changed words replaced.
   - **Lawyer's report**: the review with the approval stamp, notes per clause and sources.
3. Open the final contract: clause 4.3 has the lawyer's wording, the signature lines are at the end.
   > "From upload to a lawyer-approved contract in under ten minutes. Every legal statement on the way has a
   > source you can click."

## Optional extra: the code interpreter (1 min)

In the chat: **`Put the FitLife logo from <link> at the top and give me the contract as PDF.`**
The agent runs Python and LibreOffice in a local Docker sandbox and returns the files as downloads.
> "Like a coding agent, but in a box: it can only see this conversation's files."

## If something goes wrong

| Symptom | Fix |
|---|---|
| "Agent not ready" | Settings → Claude account must say *Signed in*; else `scripts\claude_login.py` |
| Review takes > 4 min | Keep talking (architecture). Claude usage limit? Switch to the ChatGPT account in Settings |
| A question appears ("private person?") | Answer "Yes, as a private person." and continue |
| The lawyer tab shows no case | Wait 15 s (it refreshes) or reload the page |
| Logo/PDF step says Docker is not available | Start Docker Desktop; `docker build -t clause-sandbox sandbox` once |

## The notary question (Austria)

- A gym or software contract needs **no notary**. A notary is required only for certain deeds (e.g. a notarial deed
  for some contracts such as gifts without actual handover or marriage contracts, and certified signatures for
  land-register filings). This is general information; check the specific case.
- **It can be done fully digitally.** Since 2021 Austrian notaries can carry out notarial acts and signature
  certifications by video conference (Notariatsordnung, § 69b and § 90a NO). Identity is checked with **ID Austria**,
  or by video identification plus a qualified electronic signature; signing happens in the video call. Per the
  Chamber of Notaries this works for nearly all notarial acts, wills being the exception.
- So in the product, "Yes, I need a notary" can lead to a video appointment instead of an office visit.
