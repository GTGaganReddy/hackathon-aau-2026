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
from . import evidence, proc, workspace
from .store import Store

ROOT = Path(__file__).resolve().parent.parent
TOOL_SERVER = "contract_workspace"


def tool_server(store: Store, sid: str, run_id: str) -> dict[str, Any]:
    return {"command": sys.executable,
            "args": [str(ROOT / "app" / "codex_tools.py"), sid, str(store.root), run_id]}


def _read_stream(text: str, store: Store, sid: str, run_id: str) -> dict[str, Any] | None:
    """Parse Claude Code's stream-json: log each workspace read/grep as a step, return the final result object."""
    final = None
    for line in text.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "result":
            final = event
        elif event.get("type") == "assistant":
            for block in (event.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") in {"Read", "Grep", "Glob"}:
                    inp = block.get("input") or {}
                    target = str(inp.get("file_path") or inp.get("pattern") or inp.get("path") or "")
                    target = target.replace("\\", "/").split("clause-workspaces/", 1)[-1]
                    target = target[len(sid) + 1:] if target.startswith(sid + "/") else target
                    evidence.log(store.root, sid, run_id, {"type": "workspace", "tool": block["name"], "target": target[:200]})
    return final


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
        work = workspace.path(sid)
        cwd = work if work.is_dir() else folder
        args = [
            exe, "-p",
            "--output-format", "stream-json", "--verbose",
            "--mcp-config", str(config), "--strict-mcp-config",
            # The agent explores its read-only workspace (cwd) with Read/Grep/Glob and loops freely; no shell,
            # no writes, no web. Everything else goes through our bounded MCP tools, which log their evidence.
            "--tools", "Read,Grep,Glob",
            "--allowedTools", f"Read,Grep,Glob,mcp__{TOOL_SERVER}",
            "--disallowedTools", "Bash,Write,Edit,WebFetch,WebSearch,Task",
            "--setting-sources", "project",              # not the user's own hooks/permissions
            "--system-prompt", system,
        ]
        # Speed/quality knobs. Effort "low" was ~25% faster with identical verified output in our test run;
        # the engine's citation checks guard quality either way. CLAUDE_EFFORT= (empty) uses the CLI default.
        if os.getenv("CLAUDE_MODEL", "").strip():
            args += ["--model", os.environ["CLAUDE_MODEL"].strip()]
        effort = os.getenv("CLAUDE_EFFORT", "low").strip()
        if effort in {"low", "medium", "high", "xhigh", "max"}:
            args += ["--effort", effort]
        try:
            _, out, err = await proc.run(args, prompt.encode("utf-8"), int(os.getenv("CLAUDE_TIMEOUT", "600")),
                                         env=claude_env(), cwd=cwd)
        except TimeoutError:
            raise RuntimeError("Claude Code took longer than the time limit")
    result = _read_stream(out.decode("utf-8", errors="replace"), store, sid, run_id)
    if result is None:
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


async def run_plain(provider: str, system: str, prompt: str, timeout: int = 240) -> str:
    """One model call with NO tools, no MCP and no workspace: for checks that must judge only what they are given
    (e.g. "does this law quote support this claim?"). Uses the same login as the agent."""
    with tempfile.TemporaryDirectory(prefix="clause-check-") as temp:
        if provider == "claude_account":
            exe = find_claude()
            if not exe:
                raise RuntimeError("Claude Code not found")
            args = [exe, "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config",
                    "--setting-sources", "project", "--system-prompt", system, "--effort", "low"]
            if os.getenv("CLAUDE_MODEL", "").strip():
                args += ["--model", os.environ["CLAUDE_MODEL"].strip()]
            _, out, err = await proc.run(args, prompt.encode("utf-8"), timeout, env=claude_env(), cwd=temp)
            try:
                result = json.loads(out.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                raise RuntimeError("check failed: " + (err or out).decode("utf-8", errors="replace")[-400:])
            if result.get("is_error"):
                raise RuntimeError(f"check failed: {str(result.get('result'))[:300]}")
            return str(result.get("result") or "")
        if provider == "codex_account":
            from .providers import find_codex
            exe = find_codex()
            if not exe:
                raise RuntimeError("Codex not found")
            answer = Path(temp) / "answer.txt"
            env = os.environ.copy()
            env.pop("OPENAI_API_KEY", None)
            args = [exe, "exec", "--skip-git-repo-check", "--sandbox", "read-only", "--ephemeral",
                    "--output-last-message", str(answer), "--cd", temp, "-"]
            code, _, err = await proc.run(args, (system + "\n\nINPUT (JSON):\n" + prompt).encode("utf-8"), timeout, env=env)
            if code or not answer.exists():
                raise RuntimeError("check failed: " + err.decode(errors="replace")[-400:])
            return answer.read_text(encoding="utf-8").strip()
        raise RuntimeError(f"the support check is not available for {provider}")
