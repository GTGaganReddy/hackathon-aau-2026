"""Codex CLI runner using native ChatGPT sign-in or a separate OpenAI API key."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path

from . import proc, workspace
from .providers import codex_status, find_codex, get_key
from .runners import TOOL_SERVER, tool_server
from .store import Store


async def run_codex_agent(store: Store, sid: str, system: str, prompt: str, run_id: str, provider: str) -> str:
    codex = find_codex()
    if not codex:
        raise RuntimeError("Codex not found. Install the Codex app/CLI or set CODEX_BIN in .env")
    if provider == "codex_account" and not await asyncio.to_thread(codex_status):
        raise RuntimeError(f'Codex is not signed in. Use Settings → Connect ChatGPT, or run: "{codex}" login')
    api_key = (get_key("openai") or os.getenv("OPENAI_API_KEY")) if provider == "codex_api" else None
    if provider == "codex_api" and not api_key:
        raise RuntimeError("Add an OpenAI API key in Settings first")

    with tempfile.TemporaryDirectory(prefix="clause-codex-") as temp:
        folder = Path(temp)
        env = os.environ.copy()
        env.pop("ANTHROPIC_API_KEY", None)
        if api_key:
            env["CODEX_HOME"] = str(folder / "codex-home")
            (folder / "codex-home").mkdir()
            code, _, err = await proc.run([codex, "login", "--with-api-key"], api_key.encode(), 15, env=env)
            if code:
                raise RuntimeError("Codex rejected the OpenAI API key: " + err.decode(errors="replace")[:300])
        else:
            env.pop("OPENAI_API_KEY", None)

        server = tool_server(store, sid, run_id)
        config = [
            f"mcp_servers.{TOOL_SERVER}.command=" + json.dumps(server["command"]),
            f"mcp_servers.{TOOL_SERVER}.args=" + json.dumps(server["args"]),
            f"mcp_servers.{TOOL_SERVER}.default_tools_approval_mode=\"approve\"",
        ]
        answer = folder / "answer.json"
        work = workspace.path(sid)
        full_prompt = (system + "\n\nYou are in a read-only workspace; read README.md first. Never read files outside "
                       "this working directory.\n\nTASK INPUT (JSON):\n" + prompt)
        args = [codex, "exec", "--skip-git-repo-check",
                "--sandbox", "read-only", "--ephemeral", "--output-last-message", str(answer),
                "--cd", str(work if work.is_dir() else folder)]
        for setting in config:
            args += ["--config", setting]
        args += ["-"]
        try:
            code, _, err = await proc.run(args, full_prompt.encode("utf-8"), int(os.getenv("CODEX_TIMEOUT", "600")), env=env)
        except TimeoutError:
            raise RuntimeError("Codex took longer than the time limit")
        if code or not answer.exists():
            raise RuntimeError("Codex run failed: " + err.decode(errors="replace")[-1200:])
        return answer.read_text(encoding="utf-8").strip()
