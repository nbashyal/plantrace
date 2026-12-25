from pydantic import PositiveFloat, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PLANTRACE_")

    db_socket: str = "/var/run/postgresql"
    db_name: str = "plantrace"
    db_user: str = "plantrace"
    pool_size: PositiveInt = 4
    ready_timeout: PositiveFloat = 2.0
