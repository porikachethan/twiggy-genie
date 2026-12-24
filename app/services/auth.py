"""Token check for the MCP server, whose middleware has no database session."""

from app.services.errors import Unauthorized
from app.services.users import read_token


def verify_token(token: str) -> int | None:
    """Return the user id in a valid token, or None. Does not query the database."""
    try:
        return read_token(token)
    except Unauthorized:
        return None
