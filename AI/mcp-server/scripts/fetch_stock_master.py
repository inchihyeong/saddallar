"""KIS 종목마스터를 내려받아 app/data/stock_master.json 스냅샷을 갱신한다.

    uv run python scripts/fetch_stock_master.py            # 갱신
    uv run python scripts/fetch_stock_master.py --check    # 내려받아 비교만 (변경 있으면 exit 1)

서버는 live 기동 시 같은 소스(`app/clients/master_source.py`)에서 직접 받아 쓰고 7일마다 다시
받는다. 이 스냅샷은 **CDN 이 죽었을 때의 안전망**이라 커밋한다 — 몇 주에 한 번 돌려 두면
안전망도 오래 stale 하지 않다. 파싱 규칙은 `master_source` 한 곳에만 있다.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.clients import master_source  # noqa: E402

OUT = ROOT / "app" / "data" / "stock_master.json"
NOTE = "KIS 종목마스터 스냅샷. scripts/fetch_stock_master.py 가 만든다. 손으로 고치지 말 것."


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--check", action="store_true", help="파일을 쓰지 않고 현재 파일과 비교만")
    args = ap.parse_args()

    stocks = master_source.download()
    if args.check:
        if not OUT.exists():
            print("stock_master.json 이 없다", file=sys.stderr)
            return 1
        current = json.loads(OUT.read_text(encoding="utf-8")).get("stocks", [])
        if current == stocks:
            print(f"변경 없음 ({len(stocks)} 종목)")
            return 0
        print(f"변경 있음: {len(current)} → {len(stocks)}")
        return 1

    OUT.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "_note": NOTE,
        "generatedAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "stocks": stocks,
    }
    OUT.write_text(
        json.dumps(body, ensure_ascii=False, indent=0), encoding="utf-8", newline="\n"
    )
    print(f"→ {OUT.relative_to(ROOT)}  {len(stocks)} 종목")
    return 0


if __name__ == "__main__":
    sys.exit(main())
