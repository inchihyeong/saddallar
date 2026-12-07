"""종목 검색 tool."""

from typing import Any

from mcp.server.mcpserver import Context

from app.auth import extract_context
from app.clients import master
from app.envelope import tool_envelope
from app.server import mcp


@mcp.tool()
@tool_envelope
async def search_stock(query: str, ctx: Context, limit: int = 5) -> dict[str, Any]:
    """종목명으로 종목코드를 찾는다. 종목코드를 추측하지 말고 반드시 이 tool로 조회한다.

    시세·주문 tool은 6자리 종목코드를 받으므로, 사용자가 종목명을 말하면
    먼저 이 tool로 코드를 얻는다. 시세 정보는 포함하지 않는다.

    "삼성전자 얼마야" → search_stock("삼성전자") → get_stock_quote("005930")

    결과가 없으면 빈 목록을 반환한다. 오류가 아니다.
    """
    extract_context(ctx)
    return {"results": master.search(query, max(1, min(limit, 20)))}
