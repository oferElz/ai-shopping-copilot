"""Settings rules: blank key, eval delay, search limit."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings


@pytest.fixture(autouse=True)
def _no_settings_from_the_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "GEMINI_API_KEY",
        "EVAL_DELAY_SECONDS",
        "SEARCH_RESULT_LIMIT",
        "EVAL_REPEATS",
        "AGENT_MAX_STEPS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_missing_key_is_none() -> None:
    assert Settings(_env_file=None).gemini_api_key is None


@pytest.mark.parametrize("raw", ["", "   ", "\t"])
def test_blank_key_from_the_environment_is_missing(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", raw)
    assert Settings(_env_file=None).gemini_api_key is None


def test_blank_key_in_env_file_is_missing(tmp_path: Path) -> None:
    """`.env.example` has `GEMINI_API_KEY=`; it must behave like no key at all."""
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=\n", encoding="utf-8")
    assert Settings(_env_file=env_file).gemini_api_key is None


def test_real_key_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")
    key = Settings(_env_file=None).gemini_api_key
    assert key is not None
    assert key.get_secret_value() == "test-key-123"


def test_round_2_defaults() -> None:
    settings = Settings(_env_file=None)
    assert settings.eval_delay_seconds == 20.0
    assert settings.search_result_limit == 30


def test_session_10_defaults() -> None:
    settings = Settings(_env_file=None)
    assert settings.agent_max_steps == 6
    assert settings.eval_repeats == 3


def test_eval_repeats_is_at_least_1(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_REPEATS", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize("value", ["0", "31"])
def test_search_result_limit_is_1_to_30(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("SEARCH_RESULT_LIMIT", value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
