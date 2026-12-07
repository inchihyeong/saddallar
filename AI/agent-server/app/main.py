"""FastAPI 애플리케이션 엔트리포인트.

실행: uv run uvicorn app.main:app --reload
"""

from fastapi import FastAPI

from app.api.routes import router

app = FastAPI(title="4dollars agent-server")
app.include_router(router)

#test