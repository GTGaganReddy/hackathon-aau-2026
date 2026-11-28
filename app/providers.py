"""Local provider settings. Secrets live in the operating system keychain."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

import keyring
from keyring.errors import KeyringError

SERVICE = "Clause Studio local demo"
KEY_NAMES = {"anthropic": "anthropic-api-key", "openai": "openai-api-key"}
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
PROVIDERS = {"claude_account", "codex_account", "claude_api", "codex_api"}


def find_codex() -> str | None:
    """Codex CLI on PATH, CODEX_BIN, or the copy shipped inside the Codex desktop app."""
    explicit = os.getenv("CODEX_BIN")
    if explicit and Path(explicit).is_file():
        return explicit
    found = shutil.which("codex")
    if found:
        return found
    local = os.getenv("LOCALAPPDATA")
    if local:
        candidates = sorted(Path(local, "OpenAI", "Codex", "bin").glob("*/codex.exe"),
                            key=lambda p: p.stat().st_mtime, reverse=True)
        if candidates:
            return str(candidates[0])
    for extra in (Path.home() / ".codex" / "bin" / "codex", Path("/Applications/Codex.app/Contents/Resources/codex"),
                  Path("/usr/local/bin/codex"), Path("/opt/homebrew/bin/codex")):
        if extra.is_file():
            return str(extra)
    return None


def find_claude() -> str | None:
    """Claude Code CLI on PATH, CLAUDE_BIN, or the copy bundled with claude-agent-sdk."""
    explicit = os.getenv("CLAUDE_BIN")
    if explicit and Path(explicit).is_file():
        return explicit
    found = shutil.which("claude")
    if found:
        return found
    try:
        import claude_agent_sdk
        bundled = Path(claude_agent_sdk.__file__).parent / "_bundled"
        for name in ("claude.exe", "claude"):
            if (bundled / name).is_file():
                return str(bundled / name)
    except ImportError:
        pass
    return None


def claude_env() -> dict[str, str]:
    """Environment for the Claude Code CLI that forces the user's own claude.ai login."""
    env = os.environ.copy()
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX"):
        env.pop(name, None)
    # page windows of +-20 pages exceed Claude Code's default 25k-token MCP output cap
    env.setdefault("MAX_MCP_OUTPUT_TOKENS", "60000")
    return env


def claude_status() -> dict:
    """Parse `claude auth status` (JSON). Never returns tokens."""
    exe = find_claude()
    if not exe:
        return {"installed": False, "logged_in": False}
    try:
        result = subprocess.run([exe, "auth", "status", "--json"], capture_output=True, text=True,
                                timeout=20, env=claude_env(), encoding="utf-8", errors="replace")
        data = json.loads(result.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {"installed": True, "logged_in": False}
    return {"installed": True, "logged_in": bool(data.get("loggedIn")),
            "auth_method": data.get("authMethod"), "plan": data.get("subscriptionType")}


def get_key(provider: str) -> str | None:
    if provider not in KEY_NAMES:
        raise ValueError("Unknown API provider")
    try:
        return keyring.get_password(SERVICE, KEY_NAMES[provider])
    except KeyringError:
        return None


def save_key(provider: str, value: str) -> None:
    if provider not in KEY_NAMES:
        raise ValueError("Unknown API provider")
    value = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{20,500}", value):
        raise ValueError("Enter a valid-looking API key (20–500 characters)")
    try:
        keyring.set_password(SERVICE, KEY_NAMES[provider], value)
    except KeyringError as exc:
        raise RuntimeError("Operating system credential vault unavailable; use a local environment variable") from exc


def delete_key(provider: str) -> None:
    if provider not in KEY_NAMES:
        raise ValueError("Unknown API provider")
    if get_key(provider):
        try:
            keyring.delete_password(SERVICE, KEY_NAMES[provider])
        except KeyringError as exc:
            raise RuntimeError("Operating system credential vault unavailable") from exc


def selected_provider(data: Path) -> str:
    try:
        value = json.loads((data / "provider.json").read_text(encoding="utf-8"))["provider"]
        return value if value in PROVIDERS else "claude_account"
    except (OSError, ValueError, KeyError, TypeError):
        if claude_status()["logged_in"]:
            return "claude_account"
        return "codex_account" if codex_status() else "claude_account"


def select_provider(data: Path, provider: str) -> None:
    if provider not in PROVIDERS:
        raise ValueError("Unknown provider")
    data.mkdir(parents=True, exist_ok=True)
    (data / "provider.json").write_text(json.dumps({"provider": provider}), encoding="utf-8")


def codex_status() -> bool:
    exe = find_codex()
    if not exe:
        return False
    try:
        result = subprocess.run([exe, "login", "status"], capture_output=True, text=True, timeout=10,
                                encoding="utf-8", errors="replace")
        output = (result.stdout + result.stderr).lower()
        return result.returncode == 0 and "logged in" in output and "not logged in" not in output
    except (OSError, subprocess.TimeoutExpired):
        return False


def status(data: Path) -> dict:
    anthropic_key = get_key("anthropic")
    openai_key = get_key("openai")
    claude = claude_status()
    return {
        "selected": selected_provider(data),
        "anthropic_api_key": bool(anthropic_key or os.getenv("ANTHROPIC_API_KEY")),
        "openai_api_key": bool(openai_key or os.getenv("OPENAI_API_KEY")),
        "anthropic_stored_key": bool(anthropic_key),
        "openai_stored_key": bool(openai_key),
        "codex_installed": bool(find_codex()),
        "codex_logged_in": codex_status(),
        "claude_installed": claude["installed"],
        "claude_logged_in": claude["logged_in"],
        "claude_plan": claude.get("plan"),
    }


class DeviceLogin:
    """Codex's native device sign-in, never handling the account password or token."""

    def __init__(self) -> None:
        self.process: subprocess.Popen[str] | None = None
        self.output = ""
        self.lock = threading.Lock()

    def start(self) -> dict:
        exe = find_codex()
        if not exe:
            raise RuntimeError("Codex not found. Install the Codex app/CLI or set CODEX_BIN in .env")
        self.cancel()
        self.output = ""
        self.process = subprocess.Popen(
            [exe, "login", "--device-auth"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env={**os.environ, "NO_COLOR": "1", "TERM": "dumb"},
            text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        threading.Thread(target=self._read, daemon=True).start()
        return self.state()

    def _read(self) -> None:
        assert self.process and self.process.stdout
        for line in self.process.stdout:
            with self.lock:
                self.output = (self.output + line)[-4000:]

    def state(self) -> dict:
        with self.lock:
            output = self.output
        running = self.process is not None and self.process.poll() is None
        output = ANSI.sub("", output)  # the CLI colours its output; escape codes broke the URL and code match
        match_url = re.search(r"https://[^\s<>\"']+", output)
        match_code = re.search(r"(?<![A-Za-z0-9])[A-Z0-9]{4}-[A-Z0-9]{4,8}(?![A-Za-z0-9])", output)
        return {
            "running": running,
            "url": match_url.group(0).rstrip(".,)") if match_url else None,
            "code": match_code.group(0) if match_code else None,
            "logged_in": (self.process is None or self.process.returncode == 0) and not running and codex_status(),
            "error": "Sign-in ended before completion" if self.process and self.process.poll() not in (None, 0) else None,
        }

    def cancel(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
        self.process = None


device_login = DeviceLogin()
