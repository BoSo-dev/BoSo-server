"""Settings for the separate policy worker; never start a worker in API processes."""

from datetime import time

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class SchedulerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    policy_scheduler_enabled: bool = False
    policy_scheduler_time: time = time(6, 0)
    policy_scheduler_poll_seconds: int = Field(default=30, ge=1, le=60)
    public_data_api_key: SecretStr | None = None
    policy_collection_keywords: list[str] = ["교통비", "대중교통", "K-패스"]
    policy_collection_max_pages: int = Field(default=20, ge=1, le=100)
    policy_collection_max_policies: int = Field(default=100, ge=1, le=100)
    policy_collection_max_attempts: int = Field(default=3, ge=1, le=3)

    @field_validator("policy_scheduler_time")
    @classmethod
    def local_time(cls, value):
        if value.tzinfo is not None or value.second or value.microsecond:
            raise ValueError("Use HH:MM in Korea time")
        return value

    @field_validator("policy_collection_keywords")
    @classmethod
    def keywords(cls, value):
        if not 1 <= len(value) <= 10 or any(not s.strip() or len(s) > 100 for s in value):
            raise ValueError("Use 1 to 10 nonempty keywords of at most 100 characters")
        return [s.strip() for s in value]
