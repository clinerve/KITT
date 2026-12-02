from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_NAME: str = "KITT"
    VERSION: str = "0.1.0"
    ENVIRONMENT: str = "development"
    TRADING_MODE: str = "paper"
    DEBUG: bool = True

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore"
    )


settings = Settings()
