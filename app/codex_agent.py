"""Codex CLI runner using native ChatGPT sign-in or a separate OpenAI API key."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path

from . import workspace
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
            login = await asyncio.create_subprocess_exec(
                codex, "login", "--with-api-key", stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
            )
            _, err = await asyncio.wait_for(login.communicate(api_key.encode()), timeout=15)
            if login.returncode:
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
        proc = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, env=env,
        )
        try:
            _, err = await asyncio.wait_for(proc.communicate(full_prompt.encode("utf-8")), timeout=300)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise RuntimeError("Codex took longer than five minutes")
        if proc.returncode or not answer.exists():
            raise RuntimeError("Codex run failed: " + err.decode(errors="replace")[-1200:])
        return answer.read_text(encoding="utf-8").strip()
