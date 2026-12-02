"""Prints the eval pass-rate tables at the end of an eval run."""

import pytest

from app.config import get_settings
from tests.evals.results import RESULTS, render_tables


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    if not RESULTS:
        return
    settings = get_settings()
    terminalreporter.section("agent evals")
    # One write per line: some Windows terminals escape newlines inside a single write.
    for line in render_tables(RESULTS, settings.gemini_model, settings.eval_repeats).splitlines():
        terminalreporter.write_line(line)
