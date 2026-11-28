"""Support check: does the cited source actually back the claim?

The engine already proves that every quote exists in a source that was really fetched, for the right date
(provenance). That does not prove the quote *supports* what the AI says: a correct but irrelevant paragraph
would pass. After a review, a separate model call with no tools, no workspace and no memory of the agent's
reasoning gets each claim with exactly the sources it cites and judges it: supports / partial / unsupported.

- unsupported -> the claim is removed (finding dropped, report line dropped), like an uncited claim
- partial     -> kept, marked, with the reason (shown to the customer and the lawyer)
- check fails -> results are kept unchanged and the response says the check did not run (never silent)
"""

from __future__ import annotations

import json
from typing import Any

from .domain import _block_text, parse_payload, render_blocks, template

VERDICTS = {"supports", "partial", "unsupported"}

SYSTEM = (
    "You are a strict legal fact-checker. You get claims from an AI review of a contract. Each claim comes with the "
    "exact contract wording it is about (if any) and the exact source quotes it cites (Austrian law from RIS, or "
    "contract pages). Judge ONLY from these quotes; do not use outside knowledge to fill gaps, and do not judge "
    "whether the claim is wise, only whether the quoted sources back it.\n"
    "- supports: the quoted source states what the claim relies on, and it fits the contract wording.\n"
    "- partial: the source backs part of it, or backs it only under a condition the claim leaves out.\n"
    "- unsupported: the quote is about something else, says the opposite, or the claim needs more than the quote says.\n"
    "Output ONLY JSON: {\"results\": [{\"id\": \"...\", \"verdict\": \"supports|partial|unsupported\", "
    "\"reason\": \"one short sentence, in the language given\"}]}. One result per claim id."
)


def _sources(citations: dict[str, Any], ids: list[str]) -> list[dict[str, str]]:
    out = []
    for cid in ids:
        c = citations.get(cid)
        if c and c.get("quote"):
            out.append({"source": c.get("label") or c.get("law") or "", "quote": c["quote"]})
    return out


def items(state: dict[str, Any], response: dict[str, Any]) -> list[dict[str, Any]]:
    """The claims this turn produced that cite something: new findings and the updated report sections."""
    draft = state.get("draft") or {}
    citations = draft.get("citations") or {}
    out = []
    if "dropped_findings" in response:  # the model returned findings this turn
        for f in draft.get("findings") or []:
            src = _sources(citations, f.get("cite", []))
            if src:
                out.append({"id": f"f{f['n']}", "claim": f"{f.get('title', '')}: {f.get('issue', '')}",
                            "contract_wording": f.get("quote", ""), "sources": src})
    for sec in response.get("updated_sections") or []:
        for i, b in enumerate((draft.get("sections") or {}).get(sec) or []):
            src = _sources(citations, b.get("cite", []))
            if src and b.get("type") != "heading":
                out.append({"id": f"s:{sec}:{i}", "claim": _block_text(b), "sources": src})
    return out


def prompt(claims: list[dict[str, Any]], lang: str) -> tuple[str, str]:
    return SYSTEM, json.dumps({"language_for_reasons": "German" if lang == "de" else "English",
                               "claims": claims}, ensure_ascii=False)


def parse(raw: Any, claims: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """Verdict per claim id. A claim the checker skipped counts as unchecked, not as supported."""
    data = parse_payload(raw)
    known = {c["id"] for c in claims}
    out = {}
    for r in data.get("results") or []:
        if isinstance(r, dict) and r.get("id") in known and r.get("verdict") in VERDICTS:
            out[r["id"]] = {"verdict": r["verdict"], "reason": str(r.get("reason") or "")[:300]}
    if not out:
        raise ValueError("the checker returned no usable verdicts")
    return out


def apply(cfg: dict[str, Any], state: dict[str, Any], response: dict[str, Any], mode: str,
          verdicts: dict[str, dict[str, str]], lang: str) -> dict[str, int]:
    """Drop unsupported claims, mark partial ones, then rebuild the response from the draft."""
    draft = state["draft"]
    removed_findings, removed_lines, partial = [], [], 0

    findings = []
    for f in draft.get("findings") or []:
        v = verdicts.get(f"f{f['n']}")
        if v and v["verdict"] == "unsupported":
            removed_findings.append({**f, "reason": f"source does not support it: {v['reason']}"})
            continue
        f = {k: x for k, x in f.items() if k not in {"support", "support_note"}} if v else f
        if v and v["verdict"] == "partial":
            f = {**f, "support": "partial", "support_note": v["reason"]}
            partial += 1
        findings.append(f)
    for n, f in enumerate(findings, 1):
        f["n"] = n
    draft["findings"] = findings

    for sec, blocks in (draft.get("sections") or {}).items():
        kept = []
        for i, b in enumerate(blocks):
            v = verdicts.get(f"s:{sec}:{i}")
            if v and v["verdict"] == "unsupported":
                removed_lines.append({"section": sec, "text": _block_text(b)[:300], "reason": v["reason"]})
                continue
            if v and v["verdict"] == "partial":
                b = {**b, "support": "partial", "support_note": v["reason"]}
                partial += 1
            kept.append(b)
        draft["sections"][sec] = kept

    tpl = template(cfg, mode)
    used = {c for blocks in draft["sections"].values() for b in blocks for c in b.get("cite", [])}
    used |= {c for f in findings for c in f["cite"] + (f.get("revision") or {}).get("cite", [])}
    draft["citations"] = {k: v for k, v in draft["citations"].items() if k in used}
    response["findings"] = findings
    response["citations"] = list(draft["citations"].values())
    response["blocks"] = render_blocks(cfg, tpl, draft, lang, state["params"])
    response.setdefault("dropped_findings", []).extend(removed_findings)
    response.setdefault("dropped_claims", []).extend(removed_lines)

    cited = [s["id"] for s in tpl.get("sections", []) if s.get("requires_citation")]
    if tpl.get("refuse_if_uncited", True) and cited and not any(draft["sections"].get(s) for s in cited):
        response.update({"refused": True, "blocks": [], "citations": [], "findings": [], "reply": (
            "Ich kann dazu keine belegte Aussage machen: Die gefundenen Quellen stützen die Bewertung nicht." if lang == "de"
            else "I can't make a sourced statement on this: the sources found do not support the assessment.")})
        state.pop("draft", None)
    summary = {"checked": len(verdicts), "unsupported": len(removed_findings) + len(removed_lines), "partial": partial}
    response["support_check"] = summary
    return summary
