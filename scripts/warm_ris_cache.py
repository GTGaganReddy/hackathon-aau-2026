"""Pre-fetch every RIS paragraph referenced by the domain configs into data/ris_cache,
so RIS lookups keep working if the venue wifi drops.

Usage: .venv\\Scripts\\python.exe scripts\\warm_ris_cache.py [YYYY-MM-DD ...]
(default dates: today and the demo dates 2024-03-01, 2026-02-01)
"""

import asyncio
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.domain import list_domains, load_domain  # noqa: E402
from app.services import fetch_ris  # noqa: E402


async def main() -> None:
    dates = sys.argv[1:] or [date.today().isoformat(), "2024-03-01", "2026-02-01"]
    targets = {("KSchG", "1"), ("KSchG", "6"), ("ABGB", "879"), ("MRG", "1")}
    for d in list_domains():
        targets |= {(r["law"], r["paragraph"]) for r in load_domain(d["id"]).get("clause_rules", [])}
    for law, paragraph in sorted(targets):
        for as_of in dates:
            try:
                r = await fetch_ris(law, paragraph, as_of)
                print(f"ok   {law} § {paragraph} @ {as_of}  {'(cache)' if r.get('from_cache') else ''} {r['citation_url']}")
            except Exception as exc:
                print(f"FAIL {law} § {paragraph} @ {as_of}: {exc}")


asyncio.run(main())
