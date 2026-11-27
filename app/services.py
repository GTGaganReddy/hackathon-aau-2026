"""Adapters for RIS, official web pages, Bubble file analysis and the Office MCP."""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import httpx
import pymupdf as fitz


# RIS "Gesetzesnummer" identifies the consolidated law exactly (verified against the live API).
LAWS = {
    "MRG": {"title": "Mietrechtsgesetz", "gesetzesnummer": "10002531"},
    "ABGB": {"title": "Allgemeines bürgerliches Gesetzbuch", "gesetzesnummer": "10001622"},
    "KSchG": {"title": "Konsumentenschutzgesetz", "gesetzesnummer": "10002462"},
}
LAW_TITLES = {k: v["title"] for k, v in LAWS.items()}
RIS_API = "https://data.bka.gv.at/ris/api/v2.6/Bundesrecht"


def _ris_cache_dir() -> Path:
    root = Path(os.getenv("APP_DATA_DIR") or Path(__file__).resolve().parent.parent / "data")
    return root.resolve() / "ris_cache"


def _segments(root: ElementTree.Element) -> list[dict[str, Any]]:
    """Statutory text split by Absatz and Ziffer, from the RIS XML structure:
    <absatz typ="abs">(1) ...</absatz> starts an Absatz, <listelem>5. ...</listelem> a Ziffer."""
    out: list[dict[str, Any]] = []
    abs_no: str | None = None
    z_no: str | None = None
    for el in root.iter():
        if el.get("ct") != "text":
            continue
        text = " ".join(" ".join(el.itertext()).split())
        if not text:
            continue
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "absatz":
            m = re.match(r"^(?:§\s*\d+[a-z]?\.\s*)?\((\d+[a-z]?)\)", text)
            if m:
                abs_no = m.group(1)
            z_no = None
        elif tag == "listelem":
            m = re.match(r"^(\d+[a-z]?)\.\s", text)
            if m:
                z_no = m.group(1)
        out.append({"abs": abs_no, "z": z_no, "text": text})
    return out


def _paragraph_text(root: ElementTree.Element) -> str:
    """Only the statutory text (ct="text"), without RIS page headers and metadata."""
    parts = [" ".join(" ".join(el.itertext()).split()) for el in root.iter() if el.get("ct") == "text"]
    text = " ".join(p for p in parts if p)
    if text:
        return text
    body = root.find("{*}nutzdaten")
    return " ".join(" ".join(body.itertext()).split()) if body is not None else ""


def merge_search_results(local: list[dict[str, Any]], remote: list[dict[str, Any]],
                         query: str, offset: int, limit: int = 5) -> list[dict[str, Any]]:
    """Lightweight rank fusion for the two stores; each response has at most five chunks."""
    terms = set(re.findall(r"\w+", query.casefold()))
    ranked: list[tuple[float, dict[str, Any]]] = []
    for source_name, rows in (("session", local), ("library", remote)):
        for rank, row in enumerate(rows):
            text = str(row.get("text") or row.get("text_preview") or "")
            coverage = len(terms & set(re.findall(r"\w+", text.casefold()))) / max(1, len(terms))
            score = 1 / (5 + rank) + 0.10 * coverage
            ranked.append((score, {**row, "source_store": source_name}))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [row for _, row in ranked[offset:offset + limit]]


def normalize_law(law: str) -> str:
    key = next((k for k in LAWS if k.casefold() == str(law).strip().casefold()), None)
    if not key:
        raise ValueError("Supported laws: " + ", ".join(LAWS))
    return key


def normalize_paragraph(paragraph: str) -> str:
    number = re.sub(r"^\s*§\s*", "", str(paragraph)).strip().replace(" ", "")
    if not re.fullmatch(r"\d+[a-zA-Z]?", number):
        raise ValueError("Use a paragraph number such as 6 or 16a")
    return number


async def fetch_ris(law: str, paragraph: str, as_of: str) -> dict[str, Any]:
    """Fetch one applicable section from RIS; fall back to the local cache when offline.

    RIS lists § 6a, § 6b and § 6c with Paragraphnummer "6", so the exact paragraph is
    selected by its ELI path segment (/P6/, /P6a/), never by the number field alone.
    """
    key = normalize_law(law)
    date.fromisoformat(as_of)
    number = normalize_paragraph(paragraph)
    cache = _ris_cache_dir() / f"{key}_{number}_{as_of}.json"
    try:
        result = await _fetch_ris_live(key, number, as_of)
    except (httpx.TransportError, httpx.HTTPStatusError) as exc:
        if cache.is_file():
            cached = json.loads(cache.read_text(encoding="utf-8"))
            cached["from_cache"] = True
            return cached
        raise ConnectionError(f"RIS unreachable and no cached copy of {key} § {number} for {as_of}: {exc}") from exc
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return result


async def _fetch_ris_live(key: str, number: str, as_of: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=25, follow_redirects=True) as client:
        response = await client.get(
            RIS_API,
            params={
                "Applikation": "BrKons",
                "Gesetzesnummer": LAWS[key]["gesetzesnummer"],
                "Abschnitt.Von": re.sub(r"\D", "", number),
                "Abschnitt.Bis": re.sub(r"\D", "", number),
                "Abschnitt.Typ": "Paragraph",
                "Fassung.FassungVom": as_of,
                "DokumenteProSeite": "Fifty",
            },
        )
        response.raise_for_status()
        result = response.json().get("OgdSearchResult", {})
        refs = result.get("OgdDocumentResults", {}).get("OgdDocumentReference") or []
        if isinstance(refs, dict):
            refs = [refs]
        segment = f"/p{number.lower()}/"
        matches = []
        for ref in refs:
            data = ref.get("Data", {})
            bundesrecht = data.get("Metadaten", {}).get("Bundesrecht", {})
            url = bundesrecht.get("Eli") or data.get("Metadaten", {}).get("Allgemein", {}).get("DokumentUrl", "")
            if segment in url.lower():
                matches.append(data)
        if not matches:
            raise LookupError(f"No {key} § {number} applicable on {as_of} was returned by RIS")
        # If RIS returns several versions, keep the latest one already in force on as_of.
        def in_force(d: dict[str, Any]) -> str:
            return d["Metadaten"]["Bundesrecht"]["BrKons"].get("Inkrafttretensdatum") or ""
        match = max((m for m in matches if in_force(m) <= as_of), key=in_force, default=matches[0])
        metadata = match["Metadaten"]
        urls = match.get("Dokumentliste", {}).get("ContentReference", {}).get("Urls", {}).get("ContentUrl", [])
        if isinstance(urls, dict):
            urls = [urls]
        xml_url = next((x["Url"] for x in urls if x.get("DataType") == "Xml"), None)
        if not xml_url:
            raise LookupError("RIS returned metadata without an XML content URL")
        content = await client.get(xml_url)
        content.raise_for_status()
    root = ElementTree.fromstring(content.content)
    br = metadata["Bundesrecht"]["BrKons"]
    return {
        "law": key,
        "title": metadata["Bundesrecht"].get("Kurztitel", LAWS[key]["title"]),
        "paragraph": number,
        "as_of": as_of,
        "effective_from": br.get("Inkrafttretensdatum"),
        "effective_until": br.get("Ausserkrafttretensdatum"),
        "text": _paragraph_text(root),
        "segments": _segments(root),
        "citation_url": metadata["Bundesrecht"].get("Eli") or metadata["Allgemein"].get("DokumentUrl"),
        "xml_url": xml_url,
        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "attribution": "Datenquelle: RIS (CC BY 4.0)",
    }


def host_allowed(host: str, allowed: list[str]) -> bool:
    host = (host or "").lower().rstrip(".")
    return any(host == a.lower() or host.endswith("." + a.lower()) for a in allowed)


async def fetch_official_page(url: str, allowed_hosts: list[str], max_chars: int = 20000) -> dict[str, Any]:
    """Fetch one https page from an allowlisted official site and return its visible text."""
    from html.parser import HTMLParser
    from urllib.parse import urlparse

    parsed = urlparse(url)
    if parsed.scheme != "https" or not host_allowed(parsed.hostname or "", allowed_hosts):
        raise ValueError(f"Only https pages on official sites are allowed: {', '.join(allowed_hosts)}")
    async with httpx.AsyncClient(timeout=25, follow_redirects=True, headers={"User-Agent": "ClauseStudio/0.2"}) as client:
        r = await client.get(url)
        r.raise_for_status()
    final = urlparse(str(r.url))
    if final.scheme != "https" or not host_allowed(final.hostname or "", allowed_hosts):
        raise ValueError("The page redirected to a site outside the allowlist")
    ctype = r.headers.get("content-type", "")
    if "pdf" in ctype:
        with fitz.open(stream=r.content, filetype="pdf") as pdf:
            text = "\n".join(page.get_text(sort=True) for page in pdf)
        title = ""
    else:
        class _Text(HTMLParser):
            def __init__(self) -> None:
                super().__init__()
                self.parts: list[str] = []
                self.skip = 0
                self.title = ""
                self.in_title = False

            def handle_starttag(self, tag: str, attrs: Any) -> None:
                if tag in {"script", "style", "nav", "footer", "header", "noscript"}:
                    self.skip += 1
                self.in_title = tag == "title"

            def handle_endtag(self, tag: str) -> None:
                if tag in {"script", "style", "nav", "footer", "header", "noscript"} and self.skip:
                    self.skip -= 1
                self.in_title = False

            def handle_data(self, data: str) -> None:
                if self.in_title:
                    self.title += data
                elif not self.skip:
                    self.parts.append(data)

        p = _Text()
        p.feed(r.text)
        text, title = " ".join(" ".join(p.parts).split()), " ".join(p.title.split())
    return {"url": str(r.url), "title": title, "text": " ".join(text.split())[:max_chars],
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


class BubbleAnalysis:
    """Bubble Pro file analysis ("code interpreter"): POST {BUBBLE_ANALYSIS_URL}/analyze, multipart
    question + files (max 5). Optional shared secret BUBBLE_ANALYSIS_KEY. Returns {answer, artifacts, warnings}."""

    def __init__(self) -> None:
        self.base = os.getenv("BUBBLE_ANALYSIS_URL", "").rstrip("/")
        self.key = os.getenv("BUBBLE_ANALYSIS_KEY", "").strip()
        self.user_id = os.getenv("BUBBLE_USER_ID", "").strip()

    @property
    def enabled(self) -> bool:
        return bool(self.base)

    async def analyze(self, question: str, files: list[tuple[str, bytes]]) -> dict[str, Any]:
        if not self.enabled:
            raise RuntimeError("Bubble file analysis is not configured (BUBBLE_ANALYSIS_URL)")
        headers = {"X-User-Id": self.user_id, **({"Authorization": f"Bearer {self.key}"} if self.key else {})}
        async with httpx.AsyncClient(timeout=300) as client:
            r = await client.post(f"{self.base}/analyze", headers=headers,
                                  data={"question": question, "user_id": self.user_id},
                                  files=[("files", (name, data)) for name, data in files[:5]])
            r.raise_for_status()
            result = r.json()
        # chart images are not needed by the model; keep the text answer and warnings
        return {"answer": result.get("answer", ""), "warnings": result.get("warnings", []),
                "artifact_count": len(result.get("artifacts") or [])}


class OfficeMCP:
    def __init__(self) -> None:
        self.url = os.getenv("OFFICE_MCP_URL", "")
        self.token = os.getenv("OFFICE_MCP_TOKEN", "")

    @property
    def enabled(self) -> bool:
        return bool(self.url and self.token)

    async def create_document(self, title: str, blocks: list[dict[str, Any]]) -> dict[str, str]:
        if not self.enabled:
            raise RuntimeError("Office MCP is not configured")
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        headers = {"Authorization": f"Bearer {self.token}"}
        async with streamablehttp_client(self.url, headers=headers) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(
                    "create_document", {"title": title, "blocks": blocks, "page_size": "A4"}
                )
                if result.isError:
                    raise RuntimeError("Office MCP could not create the document")
                raw = "\n".join(getattr(item, "text", "") for item in result.content)
                def link(label: str) -> str:
                    match = re.search(r"\[" + re.escape(label) + r"\]\((https?://[^)]+)\)", raw)
                    return match.group(1) if match else ""
                return {
                    "document_id": (re.search(r"Document id: `([^`]+)`", raw) or [None, ""])[1],
                    "viewer_url": link("Open the viewer"),
                    "pdf_url": link("PDF"),
                    "raw": raw,
                }
