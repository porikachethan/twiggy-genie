from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.db import get_session
from app.services import users
from app.services.errors import Unauthorized

# Closed before the response is sent, so a long stream does not hold a connection.
DbSession = Annotated[Session, Depends(get_session, scope="function")]
_bearer = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]


def current_user_id(
    session: DbSession,
    credentials: Credentials,
) -> int:
    if credentials is None:
        raise Unauthorized("not_authenticated", "Send an Authorization: Bearer token.")
    return users.authenticate(session, credentials.credentials)


UserId = Annotated[int, Depends(current_user_id)]
