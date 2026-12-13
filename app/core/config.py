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
    # Configure the same high-entropy secret in KITT's deployment and trusted bridge agent.
    LIVE_BRIDGE_SHARED_SECRET: str = ""
    # Single-operator dashboard credentials; configure these in the server environment.
    DASHBOARD_USERNAME: str = ""
    DASHBOARD_PASSWORD: str = ""
    DASHBOARD_SESSION_SECRET: str = ""
    DASHBOARD_SESSION_TTL_SECONDS: int = 43200
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
