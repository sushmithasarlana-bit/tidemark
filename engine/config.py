"""Configuration. Everything comes from the environment / .env; nothing is hardcoded elsewhere."""
from __future__ import annotations

from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    # Alpaca (paper only)
    alpaca_key_id: str = ""
    alpaca_secret_key: str = ""
    alpaca_base_url: str = "https://paper-api.alpaca.markets"
    alpaca_data_url: str = "https://data.alpaca.markets"
    alpaca_news_ws_url: str = "wss://stream.data.alpaca.markets/v1beta1/news"

    # Database
    database_url: str = "sqlite:///./tidemark.db"
    run_migrations_on_boot: bool = True

    # LLM
    # llm_provider: "auto" picks Anthropic if ANTHROPIC_API_KEY is set, else Gemini if GEMINI_API_KEY is set.
    llm_provider: str = "auto"  # auto | anthropic | gemini
    anthropic_api_key: str = ""
    gemini_api_key: str = ""
    model_analyst: str = "claude-sonnet-5-5"
    model_classifier: str = "claude-haiku-5-5"
    # Used instead of the two above when the provider is Gemini (override with GEMINI_MODEL_*).
    gemini_model_analyst: str = "gemini-3.8-flash"
    gemini_model_classifier: str = "gemini-3.5-flash-lite"
    # USD per 1M tokens (input, output). ESTIMATES: confirm against the provider price page.
    llm_prices: dict[str, tuple[float, float]] = Field(
        default_factory=lambda: {
            "claude-sonnet-5-5": (3.0, 15.0),
            "claude-haiku-5-5": (1.0, 5.0),
            # Google price page, checked 16 Dec 2026. gemini-3.8-flash rises to (1.50, 7.50) on 1 Jan 2027.
            "gemini-3.8-flash": (0.75, 3.75),
            "gemini-3.5-flash-lite": (0.30, 2.50),
        }
    )
    llm_daily_budget_usd: float = 5.0  # internal hard stop in addition to the provider-side cap

    # Mail
    # Railway Trial/Hobby plans block outbound SMTP. If MAIL_RELAY_URL is set, outgoing mail goes over HTTPS to the
    # Apps Script relay in scripts/gmail_relay.gs (sent from the same Gmail account); inbound still uses IMAP (port 993).
    mail_relay_url: str = ""
    mail_relay_secret: str = ""
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_pass: str = ""
    imap_host: str = "imap.gmail.com"
    operator_email: str = "operator@example.com"
    report_to: str = "operator@example.com"

    # Display / ops
    tz_display: str = "Asia/Kolkata"
    dry_run: bool = True
    admin_token: str = ""
    dashboard_url: str = ""
    sec_contact_email: str = "operator@example.com"

    # Infra cost proration (USD per month) for the cost meter
    railway_monthly_usd: float = 5.0
    neon_monthly_usd: float = 0.0

    inception_equity: float = 100_000.0
    # true (default): IMAP only ever opens unread mail FROM the operator address; all other mail stays unread and untouched.
    # false: read the whole inbox (use only for a mailbox dedicated to this engine) so strangers' directives get logged.
    inbox_operator_only: bool = True
    ack_non_operator_mail: bool = True  # set false if the mailbox is shared with other mail: then strangers get no auto-reply at all
    allow_unauthenticated_operator_mail: bool = True  # reject only on explicit dkim/spf FAIL; see DECISIONS

    # Pilot window (informational; the rules table is authoritative for behaviour)
    pilot_start: str = "2026-12-14"
    pilot_end: str = "2026-12-18"

    @property
    def provider(self) -> str:
        if self.llm_provider in ("anthropic", "gemini"):
            return self.llm_provider
        if self.anthropic_api_key:
            return "anthropic"
        return "gemini" if self.gemini_api_key else "anthropic"

    @property
    def llm_configured(self) -> bool:
        return bool(self.gemini_api_key if self.provider == "gemini" else self.anthropic_api_key)

    @model_validator(mode="after")
    def _provider_models(self):
        if self.provider == "gemini":
            if self.model_analyst.startswith("claude"):
                self.model_analyst = self.gemini_model_analyst
            if self.model_classifier.startswith("claude"):
                self.model_classifier = self.gemini_model_classifier
        return self

    @property
    def sqlalchemy_url(self) -> str:
        """Neon/Supabase hand out postgresql:// URLs; route them to the psycopg3 driver."""
        url = self.database_url.strip().strip("'\"")
        if url.upper().startswith("DATABASE_URL="):  # pasted with the variable name
            url = url.split("=", 1)[1].strip().strip("'\"")
        if not url.startswith(("sqlite", "postgres")):
            raise ValueError(f"DATABASE_URL must start with postgresql:// (it starts with {url.split(':', 1)[0]!r}). Paste the Neon connection string.")
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://"):]
        if url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
