import time
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.agent.genie import run_turn
from app.ratelimit import limit_chat
from app.routes.deps import Credentials, DbSession, UserId
from app.schemas import ChatRequest
from app.services import chat
from app.sse import sse_response, stream_work

router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.post("", dependencies=[Depends(limit_chat)])
def send(
    body: ChatRequest, user_id: UserId, credentials: Credentials, session: DbSession
) -> StreamingResponse:
    """Stream Genie's answer as token, tool_start, tool_end, cart, preview, order,
    error and done events."""
    started = time.monotonic()
    turn = chat.begin_turn(session, user_id, body.message)
    token = credentials.credentials
    return sse_response(stream_work(lambda emit: run_turn(turn, token, emit, started)))


@router.get("/history")
def history(user_id: UserId, session: DbSession) -> dict[str, Any]:
    return chat.get_history(session, user_id)
