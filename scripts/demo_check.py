"""Live pre-demo check: runs the 3-turn demo (question -> cited review -> date correction)
through a real provider and prints what the engine verified.

Usage:
  .venv\\Scripts\\python.exe scripts\\demo_check.py                 # Claude account
  .venv\\Scripts\\python.exe scripts\\demo_check.py codex_account   # ChatGPT account (Codex)
"""

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from app.main import run_turn, store  # noqa: E402

TURNS = [
    "Bitte prüfe diese Klausel aus meinem Fitnessstudio-Vertrag: „Das Studio ist berechtigt, "
    "den Monatsbeitrag jederzeit nach eigenem Ermessen zu erhöhen.“",
    "Ich habe den Vertrag als Privatperson mit dem Studio abgeschlossen, am 2024-03-01.",
    "Korrektur: Der Vertrag wurde am 2026-02-01 abgeschlossen.",
]


async def main(provider: str) -> int:
    sid = store.create_session()
    ok = True
    for n, msg in enumerate(TURNS, 1):
        started = time.time()
        try:
            r = await run_turn(sid, msg, "review", "consumer_contract", provider, lang="de")
        except Exception as exc:
            print(f"\nTurn {n} FAILED: {exc}")
            return 1
        store.add_message(sid, "user", msg)
        store.add_message(sid, "assistant", r.get("reply", ""))
        print(f"\n=== Turn {n} ({time.time() - started:.0f}s): {msg[:70]}")
        print("  reply:", r.get("reply", "")[:300])
        for key in ("missing", "changed_parameters", "updated_sections", "kept_sections", "dropped_claims",
                    "rejected_citations", "mapping_checks", "warnings"):
            if r.get(key):
                print(f"  {key}: {json.dumps(r[key], ensure_ascii=False)[:300]}")
        for c in r.get("citations", []):
            print(f"  source: {c['label']} | quote ok: {c.get('quote_verified')} | Abs./Z. ok: {c.get('pinpoint_verified')} | {c.get('url', '')}")
        expected = {1: bool(r.get("question")), 2: bool(r.get("blocks")), 3: "contract_date" in r.get("changed_parameters", [])}[n]
        ok &= expected
        print("  CHECK:", "ok" if expected else "UNEXPECTED")
    print("\nRESULT:", "demo flow works" if ok else "demo flow had unexpected results")
    return 0 if ok else 2


sys.exit(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "claude_account")))
