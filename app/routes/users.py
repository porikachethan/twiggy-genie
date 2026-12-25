from typing import Any

from fastapi import APIRouter, Depends

from app.ratelimit import limit_eval_token, limit_login
from app.routes.deps import DbSession, UserId
from app.schemas import EvalTokenRequest, LoginRequest, ProfileUpdate, SignupRequest
from app.services import users

router = APIRouter(prefix="/api", tags=["users"])


@router.post("/auth/signup", status_code=201)
def signup(body: SignupRequest, session: DbSession) -> dict[str, str]:
    return {"token": users.signup(session, body)}


@router.post("/auth/login", dependencies=[Depends(limit_login)])
def login(body: LoginRequest, session: DbSession) -> dict[str, str]:
    return {"token": users.login(session, body)}


@router.post("/eval/token", dependencies=[Depends(limit_eval_token)])
def eval_token(body: EvalTokenRequest, session: DbSession) -> dict[str, str]:
    return {"token": users.create_eval_token(session, body)}


@router.get("/profile")
def get_profile(user_id: UserId, session: DbSession) -> dict[str, Any]:
    return users.get_profile(session, user_id)


@router.put("/profile")
def update_profile(body: ProfileUpdate, user_id: UserId, session: DbSession) -> dict[str, Any]:
    return users.update_profile(session, user_id, body)
