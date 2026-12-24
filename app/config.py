"""Settings from the environment / .env. Secret fields are kept out of repr()."""

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
# On import, because app.mcp_server reads ALLOWED_HOSTS while it is being imported.
load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    jwt_secret: str = field(repr=False)
    sim_step_seconds: float
    groq_api_key: str = field(repr=False)
    llm_model: str
    mcp_url: str


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is not set (see .env.example)")
    return value


@lru_cache
def get_settings() -> Settings:
    step = float(os.getenv("SIM_STEP_SECONDS", "20"))
    if step <= 0:
        raise RuntimeError("SIM_STEP_SECONDS must be greater than 0")
    return Settings(
        database_url=_required("DATABASE_URL"),
        jwt_secret=_required("JWT_SECRET"),
        sim_step_seconds=step,
        # Only the chat needs these two, so the rest of the app runs without them.
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
        llm_model=os.getenv("LLM_MODEL", "").strip(),
        mcp_url=os.getenv("MCP_URL") or f"http://127.0.0.1:{os.getenv('PORT') or 8000}/mcp",
    )
