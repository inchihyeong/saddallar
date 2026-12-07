"""MCP 서버 인스턴스.

tool 등록은 `app/tools/` 의 `@mcp.tool()` 이 하고, `app/__main__.py` 가
`import app.tools` 로 그 부수효과를 일으킨다. 여기서 import 하면 순환이 된다.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from mcp.server.mcpserver import MCPServer
from starlette.requests import Request
from starlette.responses import JSONResponse

from app import __version__
from app.clients import db, kis, master, token_store
from app.config import settings

INSTRUCTIONS = """\
한국 주식 거래 도구. KIS Open API로 시세·계좌를 조회하고 주문 승인안을 만든다.

- 이 서버는 주문을 실행하지 않는다. `create_order_draft`는 검증된 승인안만 만들며,
  실제 주문은 사용자가 승인 카드를 누른 뒤 별도 경로로 나간다.
- 종목코드를 추측하지 말고 반드시 `search_stock`으로 조회한다.
- 응답의 숫자를 다시 계산하거나 반올림하지 않는다. 받은 값을 그대로 쓴다.
"""


@asynccontextmanager
async def lifespan(_: MCPServer) -> AsyncIterator[None]:
    """DB 커넥션 풀을 **서버 수명에 맞춰** 열고 닫는다.

    💰 이게 없으면 첫 조회가 `PoolClosed` 로 죽는다. 풀은 `open=False` 로 만들어지고
    `open()` 을 아무도 부르지 않으면 커넥션을 내주지 않는다. **Mock 모드는
    `load_credentials()` 를 타지 않아 이 경로가 드러나지 않는다** — 실연동으로
    바꾸는 순간 전부 `INTERNAL` 이 된다.

    `live` 일 때만 연다. Mock 개발은 도커 없이도 돌아가야 하는데, 여기서 무조건
    열면 DB 가 없을 때 서버가 기동조차 못 한다.

    💰 `wait=True` 로 **기동 시점에 실패하게** 둔다. 백그라운드 재시도로 넘기면
    풀이 깨진 채로 `/health` 가 200 을 반환해서, 모든 요청이 실패하는 파드가
    정상으로 보인다.
    """
    if settings.mcp_mode == "live":
        await db.open_pool()
    # 종목마스터 갱신은 기동을 막지 않는다. 커밋된 스냅샷으로 먼저 뜨고, 받아지면 바꿔 끼운다.
    refresh_task = master.start_refresh(settings)
    try:
        yield
    finally:
        if refresh_task is not None:
            refresh_task.cancel()
        # 셋 다 만들어지지 않았으면 아무 일도 하지 않는다. KIS HTTP 커넥션은
        # 재사용을 위해 모듈 수준에 살아 있으므로 여기서 닫아 준다.
        await kis.close_http()
        await db.close_pool()
        await token_store.close()


mcp: MCPServer = MCPServer(
    name="sadalla-mcp",
    title="사달라 주식 도구",
    version=__version__,
    instructions=INSTRUCTIONS,
    log_level=settings.log_level,
    lifespan=lifespan,
)


@mcp.custom_route("/health", methods=["GET"], include_in_schema=False)
async def health(request: Request) -> JSONResponse:
    """기동 확인용. 시크릿은 노출하지 않는다."""
    return JSONResponse(
        {
            "status": "ok",
            "version": __version__,
            "mode": settings.mcp_mode,
            "trading_enabled": settings.trading_enabled,
            "tools": len(await mcp.list_tools()),
            # snapshot(커밋 파일) · kis(CDN 갱신됨) · mock(파일 없음). mock 이면 검색이 거의 안 된다
            "stock_master": master.source(),
        }
    )
