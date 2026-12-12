"""Core configuration settings for LifeIQ backend with Docker secrets support."""

from pathlib import Path
from urllib.parse import quote_plus

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _read_secret_file(path_str: str | None) -> str | None:
    if not path_str:
        return None
    path = Path(path_str)
    if path.is_file():
        return path.read_text(encoding="utf-8").strip()
    return None


class Settings(BaseSettings):
    """Application settings loaded from environment variables, .env, or Docker secrets."""

    app_name: str = "LifeIQ API"
    database_url: str | None = None
    postgres_user: str = "lifeiq"
    postgres_host: str | None = None
    postgres_port: int = 5432
    postgres_db: str = "lifeiq"
    postgres_password: str | None = None
    postgres_password_file: str | None = None

    lifeiq_api_key: str = "change-me-to-a-random-secret"
    lifeiq_master_key: str = "local-dev-master-key-change-me"
    lifeiq_master_key_file: str | None = None

    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
    ]

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @model_validator(mode="after")
    def resolve_secrets_and_database_url(self) -> "Settings":
        file_master_key = _read_secret_file(self.lifeiq_master_key_file)
        if file_master_key:
            self.lifeiq_master_key = file_master_key

        if not self.database_url:
            if self.postgres_host:
                db_pass = _read_secret_file(self.postgres_password_file) or self.postgres_password or ""
                encoded_pass = quote_plus(db_pass)
                self.database_url = (
                    f"postgresql+psycopg://{self.postgres_user}:{encoded_pass}"
                    f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
                )
            else:
                self.database_url = "sqlite:///./lifeiq_local.db"

        return self


settings = Settings()
