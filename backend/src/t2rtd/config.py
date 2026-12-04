"""Server-side configuration. Every secret lives here (backend only), read from env / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env",), env_prefix="T2RTD_", extra="ignore"
    )

    # Privileged connection: schema setup, seeding and role management only.
    # The API process never opens this connection.
    admin_database_url: SecretStr = SecretStr(
        "postgresql://t2rtd_admin:t2rtd_admin_dev@localhost:55432/t2rtd"
    )
    # Least-privilege connection used by the API for every user query.
    reader_role: str = "t2rtd_reader"
    reader_password: SecretStr = SecretStr("t2rtd_reader_dev")
    database_host: str = "localhost"
    database_port: int = 55432
    database_name: str = "t2rtd"

    redis_url: str = "redis://localhost:56379/0"

    # Planner: "anthropic" (live model) or "replay" (hand-authored fixtures, always labelled).
    planner: Literal["anthropic", "replay"] = "anthropic"
    anthropic_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("ANTHROPIC_API_KEY", "T2RTD_ANTHROPIC_API_KEY")
    )
    model: str = "claude-opus-5-5"
    effort: Literal["low", "medium", "high"] = "medium"
    use_server_fallbacks: bool = True
    planner_timeout_s: float = 90.0

    # Execution policy
    statement_timeout_ms: int = 8000
    max_rows: int = 200
    max_cell_chars: int = 500
    max_response_bytes: int = 512_000

    # Conversation policy (documented v2 behaviour)
    history_turns: int = 6
    session_ttl_s: int = 2 * 60 * 60
    turn_lock_wait_s: float = 45.0

    # Demo only: allow the clearly labelled injected-fault repair fixture.
    enable_fault_injection: bool = True

    demo_actor: str = "local-demo-user"
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )

    context_path: Path = REPO_ROOT / "context" / "semantic_context.json"
    business_context_path: Path = REPO_ROOT / "context" / "business_context.yaml"
    replay_fixtures_path: Path = REPO_ROOT / "backend" / "fixtures" / "replay_plans.yaml"

    @property
    def reader_conninfo(self) -> str:
        from psycopg.conninfo import make_conninfo

        return make_conninfo(
            host=self.database_host,
            port=self.database_port,
            dbname=self.database_name,
            user=self.reader_role,
            password=self.reader_password.get_secret_value(),
            application_name="t2rtd-api",
        )

    def anthropic_key_present(self) -> bool:
        return bool(self.anthropic_api_key and self.anthropic_api_key.get_secret_value())


@lru_cache
def get_settings() -> Settings:
    return Settings()
