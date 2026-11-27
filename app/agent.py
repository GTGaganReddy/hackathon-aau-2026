"""Claude Agent SDK orchestration with bounded evidence tools."""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pymupdf as fitz

from .rag.index import RagIndex
from .store import Store
from .providers import get_key


def _result(value: Any, error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}], "isError": error}


async def run_python(store: Store, sid: str, code: str, file_ids: list[str]) -> dict[str, Any]:
    """Run analysis in a disposable, offline container with selected page text only."""
    if len(code) > 12000 or len(file_ids) > 5:
        raise ValueError("Code or selected file count exceeds the analysis limit")
    if not shutil.which("docker"):
        raise RuntimeError("Docker is required for isolated code execution")
    library = RagIndex()
    with tempfile.TemporaryDirectory(prefix="bubble-analysis-") as temp:
        folder = Path(temp)
        manifest = []
        for fid in file_ids:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", fid):
                raise ValueError("Invalid selected file id")
            try:
                f = store.file(sid, fid)
                text = store.indexed_text(sid, fid)
                filename = f["filename"]
            except KeyError:
                doc = library.document(fid)
                raw = Path(doc["path"]).read_bytes()
                if len(raw) > 25 * 1024 * 1024:
                    raise ValueError("Selected library file exceeds the 25 MB analysis limit")
                with fitz.open(stream=raw, filetype="pdf") as pdf:
                    text = "\n".join(
                        f"[Page {n + 1}] {page.get_text(sort=True)}" for n, page in enumerate(pdf)
                    )[:2_000_000]
                filename = doc["filename"]
            target = folder / f"{fid}.txt"
            target.write_text(text, encoding="utf-8")
            manifest.append({"file_id": fid, "filename": filename, "path": f"/workspace/{fid}.txt"})
        (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        command = [
            "docker", "run", "--rm", "-i", "--network", "none", "--read-only",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", "256m", "--cpus", "1", "--pids-limit", "64",
            "--user", "65534:65534", "--tmpfs", "/tmp:rw,noexec,nosuid,size=16m",
            "--mount", f"type=bind,src={folder},dst=/workspace,readonly",
            "python:3.13-slim", "python", "-",
        ]
        proc = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(code.encode()), timeout=15)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise TimeoutError("Analysis exceeded 15 seconds")
        return {"exit_code": proc.returncode, "stdout": out.decode(errors="replace")[:12000],
                "stderr": err.decode(errors="replace")[:2000], "manifest": manifest}


async def run_agent(store: Store, sid: str, system: str, prompt: str, run_id: str) -> str:
    """Optional API-key path (Claude Agent SDK). Uses the same stdio tool server as the CLI runners."""
    api_key = get_key("anthropic") or os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("Add an Anthropic API key in Settings to use the API-key runner")
    try:
        from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query
    except ImportError as exc:
        raise RuntimeError("Install requirements.txt to enable the Claude Agent SDK") from exc
    from .runners import TOOL_SERVER, tool_server

    options = ClaudeAgentOptions(
        system_prompt=system,
        mcp_servers={TOOL_SERVER: {"type": "stdio", **tool_server(store, sid, run_id)}},
        allowed_tools=[f"mcp__{TOOL_SERVER}__*"],
        tools=[],
        max_turns=14,
        env={"ANTHROPIC_API_KEY": api_key},
    )
    final = ""
    async for event in query(prompt=prompt, options=options):
        if isinstance(event, ResultMessage):
            if event.subtype != "success":
                raise RuntimeError(f"Agent stopped: {event.subtype}")
            final = event.result or ""
    if not final:
        raise RuntimeError("Agent returned no answer")
    return final
