"""Calling a Command: validate the input, take its declared locks, run it, and wrap the result in the envelope.

Every adapter calls Commands through `invoke`, so validation, locking and errors behave the same everywhere.
"""

import os
import time
import traceback
from contextlib import nullcontext
from typing import Any

from pydantic import BaseModel, ValidationError

from kiripix.checks import Finding, Position
from kiripix.commands.contract import Context, Envelope, Outcome
from kiripix.commands.registry import Command
from kiripix.core import cancel
from kiripix.core.errors import ExitCode, KiripixError
from kiripix.core.graph import gpu_wait_notice
from kiripix.core.locks import GPU_LOCK, PROJECT_LOCK, asset_lock, hold
from kiripix.core.project import find_project


def _input_findings(error: ValidationError, command: Command[Any, Any]) -> list[Finding]:
    findings = []
    for item in error.errors():
        field = ".".join(str(part) for part in item["loc"])
        message = item["msg"].removeprefix("Value error, ")
        findings.append(
            Finding(
                code="input.invalid",
                message=f"{field}: {message}" if field else message,
                position=Position(field=field or None),
                fix=f"kiripix {command.name} --help",
            )
        )
    return findings


def _locks(command: Command[Any, Any], arguments: BaseModel) -> list[str]:
    needs = command.locks
    names = [PROJECT_LOCK] if needs.project else []
    asset = needs.asset(arguments) if needs.asset else None
    if asset:
        names.append(asset_lock(asset))
    if needs.assets:
        names += [asset_lock(a) for a in needs.assets(arguments)]
    if needs.gpu:
        names.append(GPU_LOCK)
    return names


def _owner_refusal(command: Command[Any, Any], context: Context) -> Outcome[Any] | None:
    """The owner-only guard (spec §10.3): a guardrail against an agent accepting its own work, not security.

    `KIRIPIX_TEST_OWNER=1` stands in for the Owner in the test harness, and nowhere else.
    """
    if command.kind != "owner-only":
        return None
    return _refuse_unless_owner(command.name, context)


def _refuse_unless_owner(name: str, context: Context) -> Outcome[Any] | None:
    if context.interactive or os.environ.get("KIRIPIX_TEST_OWNER") == "1":
        return None
    if context.via == "rest":
        finding = Finding(
            code="owner.required",
            message=f"'{name}' is the Owner's own judgement, and this request has no valid session token",
            owner_action="Do it in the UI that `kiripix ui` opened, or run it yourself at an interactive terminal: "
                         f"{context.command_line}",
        )
        return Outcome(None, [finding], ExitCode.NEEDS_OWNER)
    finding = Finding(
        code="owner.required",
        message=f"'kiripix {name}' is the Owner's own judgement, and this isn't an interactive terminal",
        owner_action=f"Run it yourself at an interactive terminal, or in the UI: {context.command_line}",
    )
    return Outcome(None, [finding], ExitCode.NEEDS_OWNER)


def require_owner(name: str, context: Context, *, over_rest_only: bool = False) -> None:
    """The owner-only guard for part of a Command (ticket 0420): `verdict reject`, and `pick` over REST. Raises the same
    `owner.required` finding (exit 3) as an owner-only Command. `over_rest_only`: the CLI isn't guarded, as `pick` always
    was for an agent's terminal; only a request without the session token is refused."""
    if over_rest_only and context.via != "rest":
        return
    refusal = _refuse_unless_owner(name, context)
    if refusal is not None:
        raise KiripixError(refusal.findings, refusal.exit_code)


def _note_owner_time(command: Command[Any, Any], arguments: BaseModel, context: Context, started: float) -> None:
    """The CLI's share of the Owner's measured time (ticket 0182): an interactive writing or owner-only Command that
    names an Asset and a Stage counts the time since the Owner's previous one on that Asset. Never fails the Command."""
    if command.kind == "probe" or command.name == "track":
        return
    asset_id = getattr(arguments, "asset", None)
    stage = getattr(arguments, "stage", None) or ("extend" if command.name == "extend" else None)
    if not isinstance(asset_id, str) or not isinstance(stage, str):
        return
    try:
        from kiripix.core import timespans
        from kiripix.core.assets import load_asset

        project = find_project(context.cwd)
        timespans.note_cli(project, load_asset(project, asset_id), stage, started, time.time())
    except (KiripixError, OSError):
        pass


def invoke(command: Command[Any, Any], raw: dict[str, Any], context: Context) -> tuple[Envelope[Any], ExitCode]:
    try:
        arguments = command.input.model_validate(raw)
        refusal = _owner_refusal(command, context)
        if refusal is not None:
            raise KiripixError(refusal.findings, refusal.exit_code)
        locks = _locks(command, arguments)
        with cancel.scope(context.cancel):
            guard = hold(find_project(context.cwd).state_dir, locks, context.wait, context.command_line,
                         on_wait=gpu_wait_notice(context.progress)) if locks else nullcontext()
            with guard:
                started = time.time()
                outcome: Outcome[Any] = command.handler(arguments, context)
                if outcome.exit_code == ExitCode.OK and context.interactive and context.via == "cli":
                    _note_owner_time(command, arguments, context, started)
    except ValidationError as error:
        outcome = Outcome(None, _input_findings(error, command), ExitCode.ERROR)
    except KiripixError as error:
        outcome = Outcome(error.data, error.findings, error.exit_code)
    except (KeyboardInterrupt, cancel.Cancelled):
        cancelled = Finding(
            code="run.cancelled",
            message="cancelled; no output was left half-written",
            fix=context.command_line,
        )
        outcome = Outcome(None, [cancelled], ExitCode.ERROR)
    except Exception as error:  # noqa: BLE001 - the contract holds even for Kiripix's own bugs
        where = traceback.extract_tb(error.__traceback__)[-1]
        internal = Finding(
            code="internal.error",
            message=f"{type(error).__name__}: {error} (at {where.filename}:{where.lineno})",
            owner_action="Report this Kiripix bug, with the command and this message.",
        )
        outcome = Outcome(None, [internal], ExitCode.ERROR)
    generic: Any = Envelope
    envelope: Envelope[Any] = generic[command.output](
        ok=outcome.exit_code == ExitCode.OK,
        data=outcome.data,
        findings=outcome.findings,
    )
    return envelope, outcome.exit_code
