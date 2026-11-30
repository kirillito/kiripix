"""The cost ledger (spec §10 "Spend", tickets 0379 and 0378): `.kiripix/cost.jsonl`, append-only, one line per Provider
call sent, with what it cost. The month's spend, the day's calls and `kiripix cost` are all read from it.

A line's `usd` is the Provider's reported usage priced from its table, or, when it reported none (or the call was cancelled
after it was sent), the estimate, with `estimated` true. A call the Provider refused is recorded only when it says it
billed it. Months and days are UTC.

Version 2 (ticket 0388) adds `generations` (what a Provider that charges in generations charged, as charged) and `operation`
(the endpoint of a job of an operation: a sprite's character, state or motion; one line per job sent). A version-1 line reads
with both null, in memory; nothing rewrites the file.

PixelLab's plan (ticket 0411; the Owner, 2026-11-28): with `[providers] pixellab_generations_month` set, a PixelLab line from
`pixellab_plan_since` on that has `generations` is on the plan: it counts against the month's generations and not in the USD
spend that `budget_usd_month` caps. Every other line (OpenAI's, PixelLab's before the plan, one PixelLab charged in USD) counts
in USD, as before.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from kiripix.core import atomic
from kiripix.core.errors import fail
from kiripix.core.project import Project
from kiripix.core.settings import Providers

LEDGER_FILE = "cost.jsonl"
PLAN_PROVIDER = "pixellab"  # the Provider `[providers] pixellab_generations_month` is the plan of
SCHEMA_VERSION = 2
CENTS = 6  # decimal places a sum is rounded to before it is compared with the cap: a call that fits exactly is sent


class LedgerLine(BaseModel):
    """One Provider call that was sent."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = SCHEMA_VERSION
    time: str = Field(description="When the call ended, UTC, ISO 8601.")
    call: str = Field(description="The call's ID (a pending call's, when it was approved).")
    asset: str
    provider: str
    model: str
    size: str = Field(description="WIDTHxHEIGHT.")
    quality: str
    count: int = Field(description="The images asked for.")
    images: int = Field(description="The images that came back.")
    usd: float
    estimated: bool = Field(description="True: `usd` is the pre-call estimate, the Provider reported no usage.")
    prices_date: str = Field(description="The day the Provider's price table was read.")
    mask: str | None = Field(None, description="The SHA-256 of the mask sent with an edit (an `extend` canvas's).")
    input_fidelity: str | None = Field(None, description="The input_fidelity sent; None: left out.")
    usage: dict[str, int] = Field(default_factory=dict, description="The token counts the Provider reported, such as "
                                  "input_tokens and output_tokens; empty when it reported none.")
    generations: float | None = Field(None, description="What a Provider that charges in generations (PixelLab) charged, "
                                                        "as charged; null when it charged in USD.")
    operation: str | None = Field(None, description="The endpoint of the job this line is, for an operation (a sprite's "
                                                    "character, state or motion); null for a plain image call.")
    outcome: Literal["done", "failed", "cancelled"] = Field(
        description="done, failed (billed all the same) or cancelled (during the Provider's call).")


def path(project: Project) -> Path:
    return project.state_dir / LEDGER_FILE


def now() -> datetime:
    return datetime.now(UTC)


def _migrate_line(document: dict[str, Any]) -> dict[str, Any]:
    """Version 1 had no `generations` and no `operation`: both are null."""
    if document.get("schema_version") == 1:
        return {**document, "schema_version": 2, "generations": None, "operation": None}
    return document


def read(project: Project) -> list[LedgerLine]:
    found = path(project)
    if not found.is_file():
        return []
    lines: list[LedgerLine] = []
    for number, text in enumerate(found.read_text(encoding="utf-8").splitlines(), 1):
        if not text.strip():
            continue
        try:
            document = json.loads(text)
            line = LedgerLine.model_validate(_migrate_line(document) if isinstance(document, dict) else document)
        except (ValidationError, ValueError) as error:
            message = error.errors()[0]["msg"] if isinstance(error, ValidationError) else str(error)
            raise fail("cost.ledger_invalid", f".kiripix/{LEDGER_FILE} line {number} is not valid: "
                       f"{message}",
                       owner_action=f"Fix or remove line {number} of .kiripix/{LEDGER_FILE}.") from None
        if line.schema_version != SCHEMA_VERSION:
            raise fail("cost.ledger_invalid", f".kiripix/{LEDGER_FILE} line {number} has schema_version "
                       f"{line.schema_version}; this Kiripix reads {SCHEMA_VERSION}", owner_action="Update Kiripix.")
        lines.append(line)
    return lines


def append(project: Project, line: LedgerLine) -> None:
    atomic.append_jsonl(path(project), line.model_dump(mode="json"))


def month_of(time: str) -> str:
    return time[:7]


def plan_covers(settings: Providers, provider: str, time: str) -> bool:
    """Whether a call of `provider` at `time` (ISO 8601, UTC) is paid by PixelLab's plan, not in USD."""
    if provider != PLAN_PROVIDER or settings.pixellab_generations_month is None:
        return False
    return settings.pixellab_plan_since is None or time[:10] >= settings.pixellab_plan_since


def on_plan(settings: Providers, line: LedgerLine) -> bool:
    """A line counted in the plan's generations: a plan call that was charged (or estimated) in generations."""
    return line.generations is not None and plan_covers(settings, line.provider, line.time)


def spent_in_month(project: Project, month: str) -> float:
    """The month's USD spend that `budget_usd_month` caps: every line but the plan's."""
    settings = project.settings.providers
    return round(sum(line.usd for line in read(project) if month_of(line.time) == month and not on_plan(settings, line)),
                 CENTS)


def plan_generations_in_month(project: Project, month: str) -> float:
    """The plan's generations used in the month (UTC)."""
    settings = project.settings.providers
    return round(sum(line.generations or 0.0 for line in read(project)
                     if month_of(line.time) == month and on_plan(settings, line)), CENTS)


class MonthSpend(BaseModel):
    month: str = Field(description="YYYY-MM, UTC.")
    usd: float
    calls: int
    images: int
    providers: dict[str, float] = Field(description="Spend by Provider.")
    generations: dict[str, float] = Field({}, description="The generations charged, by Provider (those that charge in "
                                                          "them); the USD above prices them at the Provider's dated rate.")


class Spend(BaseModel):
    """What the calls sent since a time cost (`kiripix cost --since`, such as the start of an agent's session)."""

    since: str = Field(description="The time it starts, UTC, ISO 8601.")
    usd: float
    calls: int
    images: int
    tokens: dict[str, int] = Field(description="The reported token counts, summed.")


def since(lines: list[LedgerLine], start: datetime) -> Spend:
    chosen = [line for line in lines if datetime.fromisoformat(line.time) >= start]
    tokens: dict[str, int] = {}
    for line in chosen:
        for name, value in line.usage.items():
            tokens[name] = tokens.get(name, 0) + value
    return Spend(since=start.isoformat(timespec="seconds"), usd=round(sum(line.usd for line in chosen), CENTS),
                 calls=len({line.call for line in chosen}), images=sum(line.images for line in chosen), tokens=dict(sorted(tokens.items())))


def by_month(lines: list[LedgerLine]) -> list[MonthSpend]:
    """The ledger summed by month (oldest first) and, within a month, by Provider."""
    months: dict[str, MonthSpend] = {}
    counted: set[tuple[str, str]] = set()  # an operation's jobs are lines of one call
    for line in lines:
        key = month_of(line.time)
        spend = months.setdefault(key, MonthSpend(month=key, usd=0.0, calls=0, images=0, providers={}, generations={}))
        spend.usd = round(spend.usd + line.usd, CENTS)
        if (key, line.call) not in counted:
            counted.add((key, line.call))
            spend.calls += 1
        spend.images += line.images
        spend.providers[line.provider] = round(spend.providers.get(line.provider, 0.0) + line.usd, CENTS)
        if line.generations is not None:
            spend.generations[line.provider] = round(spend.generations.get(line.provider, 0.0) + line.generations, CENTS)
    return [months[m] for m in sorted(months)]


def calls_on_day(project: Project, day: str) -> int:
    """The calls sent on a UTC day: an operation's jobs, one ledger line each, are one call (they share the call's ID)."""
    return len({line.call for line in read(project) if line.time[:10] == day})
