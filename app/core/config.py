from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_NAME: str = "KITT"
    VERSION: str = "0.1.0"
    ENVIRONMENT: str = "development"
    TRADING_MODE: str = "paper"
    DEBUG: bool = True
    RESEARCH_WORKERS_ENABLED: bool = True
    RESEARCH_WORKER_COUNT: int = 1
    RESEARCH_WORKER_POLL_SECONDS: float = 2.0
    RESEARCH_WORKER_SHUTDOWN_SECONDS: float = 30.0

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore"
    )


settings = Settings()
