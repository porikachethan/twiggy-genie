from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.db import get_session
from app.services import users
from app.services.errors import Unauthorized

DbSession = Annotated[Session, Depends(get_session)]
_bearer = HTTPBearer(auto_error=False)


def current_user_id(
    session: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> int:
    if credentials is None:
        raise Unauthorized("not_authenticated", "Send an Authorization: Bearer token.")
    return users.authenticate(session, credentials.credentials)


UserId = Annotated[int, Depends(current_user_id)]
