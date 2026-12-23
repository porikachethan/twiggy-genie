from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.routes.deps import DbSession, UserId
from app.schemas import SearchFilters
from app.services import catalog

router = APIRouter(prefix="/api/restaurants", tags=["restaurants"])


@router.get("")
def search(
    filters: Annotated[SearchFilters, Query()], user_id: UserId, session: DbSession
) -> list[dict[str, Any]]:
    return catalog.search_restaurants(session, user_id, filters)


@router.get("/{restaurant_id}/menu")
def menu(restaurant_id: str, user_id: UserId, session: DbSession) -> dict[str, Any]:
    return catalog.get_menu(session, user_id, restaurant_id)
