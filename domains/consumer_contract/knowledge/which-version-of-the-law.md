---
title: Which version of the law applies
description: Read when the contract date is known or changes. Explains why law is fetched for the contract date and what to do when it is missing.
---

# Which version of the law applies

A consumer contract is judged by the law in force when it was concluded.

- Fetch every paragraph with `fetch_ris(law, paragraph, as_of=<contract date>)`. Citations fetched for another date are rejected by the engine.
- If the contract date is not in the documents and the user has not given it, ask for it before giving a legal assessment. Do not use today's date as a stand-in.
- If the user corrects the date, the engine fetches the new version itself and only the sections that depend on the date are rewritten.
- The law library in `knowledge/law/` shows which version each cached copy is. Use it to find the right Abs./Z quickly, then fetch for the contract date to cite.
