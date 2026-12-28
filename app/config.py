from typing import Literal

from pydantic import PositiveFloat, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict

ReasoningEffort = Literal["none", "low", "medium", "high", "xhigh"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PLANTRACE_")

    db_socket: str = "/var/run/postgresql"
    db_name: str = "plantrace"
    db_user: str = "plantrace_reader"
    pool_size: PositiveInt = 4
    ready_timeout: PositiveFloat = 2.0
    openai_model: str = "gpt-5.4-mini"
    openai_reasoning_effort: ReasoningEffort | None = None
    hosted_enabled: bool = False
    insights_concurrency: PositiveInt = 2
    max_tool_calls: PositiveInt = 4
    max_model_decisions: PositiveInt = 5
