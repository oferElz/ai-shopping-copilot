"""Pass rates per case and per check; `conftest.py` prints them as tables at the end.

A case passes when every HARD check passed in every run and every JUDGMENT check passed in at
least 2 of 3 runs (generally: ceil(2N/3) of the N runs where it applied).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from tests.evals.checks import CheckKind, CheckResult


def judgment_needed(runs: int) -> int:
    return math.ceil(2 * runs / 3)


@dataclass
class CheckRate:
    name: str
    kind: CheckKind
    passes: int = 0
    runs: int = 0
    last_failure: str = ""

    @property
    def ok(self) -> bool:
        needed = self.runs if self.kind == "hard" else judgment_needed(self.runs)
        return self.passes >= needed

    @property
    def rate(self) -> str:
        return f"{self.passes}/{self.runs}"


@dataclass
class CaseRuns:
    case: str
    user_text: str
    completed: int = 0
    errors: list[str] = field(default_factory=list)
    checks: dict[tuple[CheckKind, str], CheckRate] = field(default_factory=dict)

    def add_run(self, results: list[CheckResult]) -> None:
        self.completed += 1
        for result in results:
            rate = self.checks.setdefault(
                (result.kind, result.name), CheckRate(result.name, result.kind)
            )
            rate.runs += 1
            if result.passed:
                rate.passes += 1
            else:
                rate.last_failure = result.detail

    def add_error(self, error: str) -> None:
        self.errors.append(error)

    @property
    def verdict(self) -> str:
        if self.completed == 0:
            return "ERROR"
        return "PASS" if all(rate.ok for rate in self.checks.values()) else "FAIL"

    def of_kind(self, kind: CheckKind) -> list[CheckRate]:
        return [rate for rate in self.checks.values() if rate.kind == kind]

    def summary(self) -> str:
        failing = [
            f"{rate.kind} {rate.name!r} {rate.rate} ({rate.last_failure})"
            for rate in self.checks.values()
            if not rate.ok
        ]
        errors = f"; errors: {self.errors}" if self.errors else ""
        return f"{self.case}: {self.verdict}; " + ("; ".join(failing) or "all checks ok") + errors


RESULTS: list[CaseRuns] = []


def _cell(text: str) -> str:
    return text.replace("|", "/").replace("\n", " ")


def render_tables(rows: list[CaseRuns], model: str, repeats: int) -> str:
    lines = [
        f"Agent evals (model: {model}, runs per case: {repeats})",
        "",
        "| Case | Runs | Hard checks | Judgment checks | Verdict |",
        "|---|---|---|---|---|",
    ]
    for row in rows:
        hard = row.of_kind("hard")
        hard_ok = sum(rate.ok for rate in hard)
        judgment = "; ".join(
            f"{rate.name} {rate.rate}{'' if rate.ok else ' (below rule)'}"
            for rate in row.of_kind("judgment")
        )
        runs = f"{row.completed}" + (f" (+{len(row.errors)} errors)" if row.errors else "")
        lines.append(
            f"| {row.case} | {runs} | {hard_ok}/{len(hard)} at N/N | "
            f"{_cell(judgment) or '-'} | {row.verdict} |"
        )
    passed = sum(row.verdict == "PASS" for row in rows)
    lines.extend(["", f"{passed}/{len(rows)} cases passed", ""])

    failing = [
        (row, rate) for row in rows for rate in row.checks.values() if rate.passes < rate.runs
    ]
    if failing:
        lines.extend(
            [
                'Checks below N/N ("below rule" = fails the pass rule):',
                "",
                "| Case | Kind | Check | Passed | Last failure |",
                "|---|---|---|---|---|",
            ]
        )
        for row, rate in failing:
            mark = "" if rate.ok else " (below rule)"
            lines.append(
                f"| {row.case} | {rate.kind} | {_cell(rate.name)} | {rate.rate}{mark} | "
                f"{_cell(rate.last_failure)[:200]} |"
            )
    errored = [row for row in rows if row.errors]
    if errored:
        lines.extend(["", "Errors (runs that did not complete):"])
        lines.extend(f"- {row.case}: {row.errors}" for row in errored)
    return "\n".join(lines)
