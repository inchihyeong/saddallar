"""진입점.

uv run python -m app
"""

from app import runtime

# 💰 루프가 만들어지기 전에 정책을 고정해야 한다. import 순서가 의미를 갖는
# 유일한 지점이라 맨 위에 둔다 — 아래로 내리면 조용히 효과가 사라진다.
runtime.configure()

from app import observability  # noqa: E402
from app.config import settings  # noqa: E402
from app.server import mcp  # noqa: E402

# tool 등록 — import 부수효과로 @mcp.tool() 이 실행된다.
import app.tools  # noqa: E402,F401  isort:skip


def main() -> None:
    # 💰 app.server import **뒤에** 불러야 한다. MCPServer 가 생성 시점에 root
    # 로거를 설정하므로, 먼저 부르면 우리 핸들러가 덮인다.
    observability.configure()
    mcp.run(
        transport="streamable-http",
        host=settings.host,
        port=settings.port,
        # 설계 v8 — 파이썬은 stateless. 세션 상태를 서버에 들고 있지 않는다.
        stateless_http=True,
    )


if __name__ == "__main__":
    main()
