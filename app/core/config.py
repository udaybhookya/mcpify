"""Application settings.

All configuration comes from environment variables (or a local .env file).
Nothing secret is ever hardcoded; see .env.example for the full list.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- LLM provider -------------------------------------------------------
    # Any provider supported by langchain's init_chat_model works:
    #   "anthropic"        -> needs ANTHROPIC_API_KEY
    #   "openai"           -> needs OPENAI_API_KEY
    #   "azure_openai"     -> needs AZURE_OPENAI_API_KEY + AZURE_OPENAI_ENDPOINT
    #   "google_genai"     -> needs GOOGLE_API_KEY
    llm_provider: str = "anthropic"
    llm_model: str = "claude-sonnet-4-20250514"
    llm_temperature: float = 0.0
    llm_max_tokens: int = 8000

    # --- API keys (optional — only the active provider's key is required) ---
    anthropic_api_key: str | None = None
    openai_api_key: str | None = None
    google_api_key: str | None = None

    # --- Pipeline behaviour --------------------------------------------------
    max_generation_retries: int = 2   # bounded — never retry forever
    request_timeout_seconds: int = 30
    max_spec_bytes: int = 5_000_000   # refuse to fetch absurdly large specs

    # --- Server --------------------------------------------------------------
    host: str = "0.0.0.0"
    port: int = 8000
    output_dir: str = "generated"
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
