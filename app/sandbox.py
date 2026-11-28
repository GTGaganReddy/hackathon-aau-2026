"""Code interpreter: the agent runs Python or bash inside a Docker container, never on the host.

Each conversation has a work folder, data/<sid>/work/, mounted at /work in the container:
    /work/inputs/   copies of the uploaded originals (and the final contract once a lawyer approved it)
    /work/out/      results for the user: every file written here is offered for download in the chat
    /work/...       anything else the agent wants to keep between calls (scripts, intermediate files)

Inside the box the agent can do anything (LibreOffice for Word<->PDF, python-docx, PyMuPDF, pdf2docx, Pillow,
requests, pandas, curl, internet access). Outside it, nothing: the container sees only this folder, runs as an
unprivileged user without Linux capabilities, with memory/CPU/process limits and a time limit, and the user's
Claude/ChatGPT login never enters it. SANDBOX_NETWORK=none cuts internet access.

Build the image once:  docker build -t clause-sandbox sandbox
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

from . import proc

IMAGE = os.getenv("SANDBOX_IMAGE", "clause-sandbox")


def work_dir(root: Path, sid: str) -> Path:
    return root / re.sub(r"[^A-Za-z0-9_-]", "", sid) / "work"


def docker_exe() -> str | None:
    found = shutil.which("docker")
    if found:
        return found
    local = Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "DockerDesktop" / "resources" / "bin" / "docker.exe"
    return str(local) if local.is_file() else None


def status() -> dict[str, Any]:
    """Is the code interpreter usable? (docker installed, engine running, image built)"""
    exe = docker_exe()
    if not exe:
        return {"ready": False, "reason": "Docker is not installed"}
    try:
        info = subprocess.run([exe, "info", "--format", "{{.ServerVersion}}"], capture_output=True, text=True, timeout=10)
        if info.returncode or not info.stdout.strip():
            return {"ready": False, "reason": "Docker is installed but not running: start Docker Desktop"}
        img = subprocess.run([exe, "image", "inspect", IMAGE, "--format", "{{.Id}}"], capture_output=True, text=True, timeout=10)
        if img.returncode:
            return {"ready": False, "reason": f"Sandbox image missing: run  docker build -t {IMAGE} sandbox"}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ready": False, "reason": f"Docker did not answer: {exc}"}
    return {"ready": True, "image": IMAGE, "network": os.getenv("SANDBOX_NETWORK", "bridge")}


def _snapshot(folder: Path) -> dict[str, tuple[float, int]]:
    out = {}
    for p in folder.rglob("*"):
        if p.is_file():
            st = p.stat()
            out[p.relative_to(folder).as_posix()] = (st.st_mtime, st.st_size)
    return out


def prepare(root: Path, sid: str, originals: list[dict[str, Any]], extra: list[tuple[Path, str]] | None = None) -> Path:
    """Fill /work/inputs with the uploads (under their own names) and any extra files (e.g. the final contract)."""
    work = work_dir(root, sid)
    (work / "inputs").mkdir(parents=True, exist_ok=True)
    (work / "out").mkdir(parents=True, exist_ok=True)
    used: set[str] = set()
    for o in originals:
        src = Path(o["path"])
        name = re.sub(r"[^A-Za-z0-9._ -]", "_", o.get("filename") or src.name)
        if name in used:  # the same name uploaded twice: keep both
            name = f"{Path(name).stem}_{str(o.get('file_id', ''))[:6]}{Path(name).suffix}"
        used.add(name)
        dst = work / "inputs" / name
        if src.is_file() and (not dst.is_file() or dst.stat().st_size != src.stat().st_size):
            shutil.copyfile(src, dst)
    for src, name in extra or []:
        if src.is_file():
            (work / "inputs" / "final").mkdir(exist_ok=True)
            shutil.copyfile(src, work / "inputs" / "final" / name)
    return work


async def run_code(root: Path, sid: str, code: str, language: str = "python", timeout: int = 180) -> dict[str, Any]:
    exe = docker_exe()
    if not exe:
        return {"error": "The code interpreter needs Docker, which is not installed on this computer."}
    work = work_dir(root, sid)
    (work / "out").mkdir(parents=True, exist_ok=True)
    before = _snapshot(work)
    name = f"clause-run-{uuid.uuid4().hex[:12]}"
    network = "none" if os.getenv("SANDBOX_NETWORK", "bridge") == "none" else "bridge"
    command = ["python", "-"] if language.lower().startswith("py") else ["bash", "-s"]
    args = [exe, "run", "--rm", "-i", "--name", name, "--network", network,
            "--memory", "1g", "--cpus", "2", "--pids-limit", "256",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "-v", f"{work.resolve()}:/work", "-w", "/work", IMAGE, *command]
    try:
        code_rc, out, err = await proc.run(args, code.encode("utf-8"), timeout)
    except TimeoutError:
        await asyncio.to_thread(subprocess.run, [exe, "rm", "-f", name], capture_output=True, timeout=20)
        return {"error": f"The code ran longer than {timeout} s and was stopped."}
    after = _snapshot(work)
    changed = sorted(k for k, v in after.items() if before.get(k) != v)
    stderr = err.decode("utf-8", errors="replace")
    if code_rc == 125 or "Unable to find image" in stderr or "Cannot connect to the Docker daemon" in stderr \
            or "docker_engine" in stderr:
        return {"error": f"The code interpreter is not available: {stderr.strip()[-400:]}"}
    return {"exit_code": code_rc, "stdout": out.decode("utf-8", errors="replace")[-12000:],
            "stderr": stderr[-4000:], "files_changed": changed,
            "note": "Files in out/ are offered to the user for download."}


def outputs(root: Path, sid: str, since: float | None = None) -> list[dict[str, Any]]:
    """Files in /work/out (optionally only those written after `since`)."""
    out = work_dir(root, sid) / "out"
    files = []
    for p in sorted(out.rglob("*")) if out.is_dir() else []:
        if p.is_file() and (since is None or p.stat().st_mtime >= since):
            rel = p.relative_to(out).as_posix()
            files.append({"name": rel, "size": p.stat().st_size, "url": f"/api/sessions/{sid}/work/out/{rel}"})
    return files


def output_path(root: Path, sid: str, rel: str) -> Path:
    out = (work_dir(root, sid) / "out").resolve()
    path = (out / rel).resolve()
    if out not in path.parents or not path.is_file():
        raise KeyError("File not found")
    return path
