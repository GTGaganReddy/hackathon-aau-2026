"""Model runners. All of them use the same stdio tool server (app/codex_tools.py),
so evidence is logged identically and the engine can verify every citation.

- claude_account : the official Claude Code CLI (`claude -p`) with the user's own claude.ai login
- codex_account  : the official Codex CLI (`codex exec`) with the user's own ChatGPT login
- claude_api / codex_api : optional API-key paths (kept for completeness)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from .providers import claude_env, claude_status, find_claude
from .store import Store

ROOT = Path(__file__).resolve().parent.parent
TOOL_SERVER = "contract_workspace"


def tool_server(store: Store, sid: str, run_id: str) -> dict[str, Any]:
    return {"command": sys.executable,
            "args": [str(ROOT / "app" / "codex_tools.py"), sid, str(store.root), run_id]}


async def run_claude_account(store: Store, sid: str, system: str, prompt: str, run_id: str) -> str:
    exe = find_claude()
    if not exe:
        raise RuntimeError("Claude Code not found. Run: pip install -r requirements.txt (bundles it) or install Claude Code")
    if not await asyncio.to_thread(lambda: claude_status()["logged_in"]):
        raise RuntimeError(f'Claude Code is not signed in. Run once in a terminal: "{exe}" auth login')
    with tempfile.TemporaryDirectory(prefix="clause-claude-") as temp:
        folder = Path(temp)
        config = folder / "mcp.json"
        config.write_text(json.dumps({"mcpServers": {TOOL_SERVER: tool_server(store, sid, run_id)}}), encoding="utf-8")
        args = [
            exe, "-p",
            "--output-format", "json",
            "--mcp-config", str(config), "--strict-mcp-config",
            "--tools", "",                              # no built-in file/shell/web tools
            "--allowedTools", f"mcp__{TOOL_SERVER}",    # only our bounded evidence tools
            "--system-prompt", system,
        ]
        # Speed/quality knobs. Effort "low" was ~25% faster with identical verified output in our test run;
        # the engine's citation checks guard quality either way. CLAUDE_EFFORT= (empty) uses the CLI default.
        if os.getenv("CLAUDE_MODEL", "").strip():
            args += ["--model", os.environ["CLAUDE_MODEL"].strip()]
        effort = os.getenv("CLAUDE_EFFORT", "low").strip()
        if effort in {"low", "medium", "high", "xhigh", "max"}:
            args += ["--effort", effort]
        proc = await asyncio.create_subprocess_exec(
            *args, cwd=str(folder), env=claude_env(),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(prompt.encode("utf-8")), timeout=300)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise RuntimeError("Claude Code took longer than five minutes")
    try:
        result = json.loads(out.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        raise RuntimeError("Claude Code failed: " + (err or out).decode("utf-8", errors="replace")[-1200:])
    if result.get("is_error") or result.get("subtype") not in (None, "success"):
        raise RuntimeError(f"Claude Code stopped ({result.get('subtype')}): {str(result.get('result'))[:600]}")
    return str(result.get("result") or "")


async def run_model(provider: str, store: Store, sid: str, system: str, prompt: str, run_id: str) -> Any:
    if provider == "claude_account":
        return await run_claude_account(store, sid, system, prompt, run_id)
    if provider in {"codex_account", "codex_api"}:
        from .codex_agent import run_codex_agent
        return await run_codex_agent(store, sid, system, prompt, run_id, provider)
    if provider == "claude_api":
        from .agent import run_agent
        return await run_agent(store, sid, system, prompt, run_id)
    raise ValueError(f"Unknown provider {provider}")
