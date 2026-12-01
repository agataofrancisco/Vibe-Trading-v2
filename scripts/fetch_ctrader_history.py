"""Download read-only cTrader history into a versioned CSV cache.

Usage:
    python scripts/fetch_ctrader_history.py --symbols EURUSD,GBPUSD,USDJPY \
        --out data/ctrader_history_v2 --m15 17000 --h1 4500 --h4 1400

Only trendbars are requested; no order is placed, modified or closed.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
# Must run before backend.ctrader_client is imported (it reads credentials).
load_dotenv(ROOT / "backend" / ".env", override=False)

from backend.research.ctrader_history import connect_readonly, download_history  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", default="EURUSD,GBPUSD,USDJPY,USDCAD,AUDUSD,USDCHF")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "ctrader_history_v2")
    parser.add_argument("--m15", type=int, default=17_000)
    parser.add_argument("--h1", type=int, default=4_500)
    parser.add_argument("--h4", type=int, default=1_400)
    args = parser.parse_args()

    symbols = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
    plan = {"M15": args.m15, "H1": args.h1, "H4": args.h4}
    try:
        connect_readonly()
    except Exception as exc:  # pragma: no cover - live environment
        print(f"Connection failed: {exc}", file=sys.stderr)
        return 1
    manifest = download_history(symbols, plan, args.out)
    print(f"Wrote {args.out / 'manifest.json'}")
    return 1 if manifest.get("errors") else 0


if __name__ == "__main__":
    raise SystemExit(main())
