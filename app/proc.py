"""Start a child process from async code on any event loop.

uvicorn --reload on Windows runs a selector event loop, which cannot start subprocesses
(asyncio.create_subprocess_exec raises NotImplementedError with an empty message, seen as a bare 502).
A blocking subprocess.run in a worker thread works everywhere.
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path


async def run(args: list[str], input: bytes = b"", timeout: float = 300, env: dict[str, str] | None = None,
              cwd: str | Path | None = None) -> tuple[int, bytes, bytes]:
    """Returns (returncode, stdout, stderr). Raises TimeoutError after `timeout` seconds (the child is killed)."""
    def go() -> tuple[int, bytes, bytes]:
        try:
            p = subprocess.run(args, input=input, capture_output=True, timeout=timeout, env=env,
                               cwd=str(cwd) if cwd else None, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(f"{Path(args[0]).name} took longer than {int(timeout)} s") from exc
        return p.returncode, p.stdout, p.stderr
    return await asyncio.to_thread(go)
