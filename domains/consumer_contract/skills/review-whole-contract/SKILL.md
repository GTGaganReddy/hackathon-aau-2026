---
name: review-whole-contract
description: Use when the user uploaded a contract and wants it reviewed without naming one clause: how to read all of it, collect facts, find every problematic clause and keep only findings backed by fetched law.
---

# How to review a whole uploaded contract

Use this when the user uploaded a contract and did not point to one clause.

1. Open `uploads/INDEX.md`, then read every page of the contract (`uploads/<file_id>__<name>/page-NNN.txt`). Do not stop at the first problem.
2. Fill what you can from the document before asking anything: contract type, parties, contract date, price. Cite the page you took each value from.
3. Make a list of candidate clauses while reading. Look for: price or fee changes, termination and notice, minimum term and automatic renewal, liability exclusions, arbitration or court choice, form requirements for notices, and general terms that are unclear. Note the page of each.
4. For each candidate, search the law with `fetch_ris` (laws allowed in `domain.json`) for the contract date. Read the fetched paragraph text and check that it really covers the clause. The hints in `domain.json` are unverified: use them to know where to look, not as conclusions.
5. Keep a clause in the report only if you have both its exact wording from the contract and a fetched legal text it conflicts with. A clause that looks odd but has no verified legal basis is left out, not guessed at.
6. Order the findings by how much they matter to a private person (money, ability to leave, loss of rights first).
7. Ask the user at most one question, and only for something the document does not contain (for example whether they are a private person).
