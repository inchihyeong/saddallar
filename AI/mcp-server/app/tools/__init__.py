"""tool 등록.

import 만으로 `@mcp.tool()` 데코레이터가 실행되어 서버에 붙는다.
`app/__main__.py` 가 이 패키지를 import 한다.
"""

from app.tools import account, market, order, quote, search

__all__ = ["account", "market", "order", "quote", "search"]
