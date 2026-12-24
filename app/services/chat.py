"""Chat sessions. Each user has one, holding their messages and any pending order.

Messages are stored in the form the model reads, grouped into turns: a turn is one
user message and everything that follows from it.
"""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import ChatMessage, ChatSession
from app.services.carts import view_cart
from app.services.users import get_profile

TURNS_KEPT = 6
HISTORY_LIMIT = 100
# Marks a message that is in the user's history but is not sent to the model.
DISPLAY_ONLY = "display_only"

Message = dict[str, Any]


@dataclass(frozen=True)
class Turn:
    user_id: int
    number: int
    text: str
    messages: list[Message]  # The last turns, ending with this user message.
    pending_confirmation_id: str | None
    profile: dict[str, Any]
    cart: dict[str, Any]

    def __repr__(self) -> str:  # Keeps the confirmation id out of logs.
        return f"Turn(user_id={self.user_id}, number={self.number})"


def _lock_session(session: Session, user_id: int) -> ChatSession:
    query = select(ChatSession).where(ChatSession.user_id == user_id).with_for_update()
    chat = session.scalar(query)
    if chat is None:
        session.execute(insert(ChatSession).values(user_id=user_id).on_conflict_do_nothing())
        chat = session.scalars(query).one()
    return chat


def begin_turn(session: Session, user_id: int, text: str) -> Turn:
    """Store the user's message and take the pending confirmation, if there is one.

    Any message uses up the pending confirmation, whether or not it is a yes. The
    row lock means that two simultaneous messages cannot both take it.
    """
    profile = get_profile(session, user_id)
    cart = view_cart(session, user_id)
    chat = _lock_session(session, user_id)
    pending = chat.pending_confirmation_id
    chat.pending_confirmation_id = None
    chat.turn += 1
    session.add(
        ChatMessage(
            session_id=chat.id,
            user_id=user_id,
            turn=chat.turn,
            message={"role": "user", "content": text},
        )
    )
    session.flush()
    messages = session.scalars(
        select(ChatMessage.message)
        .where(ChatMessage.user_id == user_id, ChatMessage.turn > chat.turn - TURNS_KEPT)
        .order_by(ChatMessage.turn, ChatMessage.id)
    ).all()
    for_model = [message for message in messages if DISPLAY_ONLY not in message]
    turn = Turn(user_id, chat.turn, text, for_model, pending, profile, cart)
    session.commit()
    return turn


def set_pending(session: Session, user_id: int, turn: int, confirmation_id: str) -> bool:
    """Save the id that the user's next yes will use.

    Returns False if they have already sent another message: that message was not an
    answer to this preview, so a later yes must not order it.
    """
    chat = _lock_session(session, user_id)
    if chat.turn != turn:
        return False
    chat.pending_confirmation_id = confirmation_id
    session.commit()
    return True


def save_messages(session: Session, user_id: int, turn: int, messages: list[Message]) -> None:
    chat_id = session.scalars(select(ChatSession.id).where(ChatSession.user_id == user_id)).one()
    session.add_all(
        ChatMessage(session_id=chat_id, user_id=user_id, turn=turn, message=message)
        for message in messages
    )
    session.commit()


def get_history(session: Session, user_id: int) -> dict[str, Any]:
    """What the user and Genie said, oldest first, without tool calls and results."""
    rows = session.scalars(
        select(ChatMessage)
        .where(
            ChatMessage.user_id == user_id,
            ChatMessage.message["role"].astext.in_(("user", "assistant")),
            ChatMessage.message["content"].astext != "",
        )
        .order_by(ChatMessage.turn.desc(), ChatMessage.id.desc())
        .limit(HISTORY_LIMIT)
    ).all()
    return {
        "messages": [
            {
                "role": row.message["role"],
                "content": row.message["content"],
                "created_at": row.created_at.isoformat(),
            }
            for row in reversed(rows)
        ]
    }
