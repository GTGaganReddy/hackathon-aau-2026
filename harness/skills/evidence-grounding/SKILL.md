---
name: evidence-grounding
description: Use for every answer that states facts or law. The rules the engine enforces after you answer, so you can meet them on the first try instead of having claims removed.
---

# Evidence grounding

The engine checks your answer after you return it. Anything that fails is removed, not corrected. Work so that nothing fails.

1. **Facts come from sources, never from memory.** A fact about the case comes from the user's words, the profile, or a page of an uploaded file. Law comes only from `fetch_ris` (or an allowed official web page via `web_fetch`).
2. **Quote exactly.** Every citation carries a `quote` copied character for character from the fetched law text or the contract page. A paraphrase is not a quote; it fails.
3. **Right version of the law.** Fetch the paragraph for the date that matters (usually the contract date). A paragraph fetched for another date does not count.
4. **Cite the right Abs./Z.** If you name a pinpoint (e.g. `Abs. 1 Z 5`), the quote must be inside that part of the paragraph.
5. **The quote must carry the claim.** A separate checker later reads only your claim and your quotes. If the quote is about something else, or the claim depends on a condition the quote does not contain (for example "unless individually negotiated"), the claim is removed or marked as only partly supported. Quote the condition too, or state it in the claim.
6. **Contract wording verbatim.** Flagged clauses quote the contract exactly as it is on that page.
7. **Missing fact → ask, don't assume.** If a required fact is not in the sources, ask the user one question.
8. **No source → say so.** If no fetched source supports a statement, leave it out. A shorter, fully sourced answer beats a complete one with gaps.

`knowledge/` holds notes and a law library to help you find the right source quickly. It is a map, not evidence: to cite, fetch the source with the tools.
