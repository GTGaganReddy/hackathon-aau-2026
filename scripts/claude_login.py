"""Sign in to Claude Code with your own Claude account (no API key) and show the status.

Usage:  python scripts/claude_login.py            # sign in (opens the browser), then show status
        python scripts/claude_login.py --status   # only show whether you are signed in
Works on Windows, macOS and Linux; uses Claude Code from PATH or the copy bundled with claude-agent-sdk.
"""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.providers import claude_env, claude_status, find_claude  # noqa: E402

exe = find_claude()
if not exe:
    sys.exit("Claude Code not found. Run: pip install -r requirements.txt")
if "--status" not in sys.argv:
    print(f"Opening the Claude sign-in with {exe} ...")
    subprocess.run([exe, "auth", "login", "--claudeai"], env=claude_env())
s = claude_status()
print("Signed in:", s["logged_in"], "| method:", s.get("auth_method"), "| plan:", s.get("plan"))
sys.exit(0 if s["logged_in"] else 1)
