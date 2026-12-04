"""The Commands that change an Asset's decisions: set, decide, undo, redo, override, mask-import, plate-import and accept."""

from pathlib import Path
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kiripix.commands.contract import Context, Outcome
from kiripix.commands.registry import CliMeta, LockNeeds, command
from kiripix.core import editing, journal, notes, sounds
from kiripix.core.errors import ExitCode, KiripixError, fail
from kiripix.checks import Finding
from kiripix.core.assets import Asset, is_asset_id, load_asset
from kiripix.core.emotions import emotion_edit_findings
from kiripix.core.held import attach_edit_findings
from kiripix.core.lookmarkers import marker_look_findings
from kiripix.export import (emotion_freeze_findings, frozen_layer_findings, frozen_marker_findings, loop_edit_findings,
                            state_edit_findings)
from kiripix.core.graph import AssetGraph, StageState
from kiripix.core.hashing import HashCache
from kiripix.core.project import Project, find_project
from kiripix.recipes.base import CurrentDecision, Scalar


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _asset_lock(arguments: "_StageInput") -> str | None:
    return arguments.asset if is_asset_id(arguments.asset) else None


class _StageInput(_Input):
    asset: str = Field(description="The Asset ID, such as room.queen_west_alley.")
    stage: str = Field(description="The Stage's name; `kiripix describe <kind>` lists them.")


class DecisionOut(BaseModel):
    id: str
    name: str
    data: dict[str, object]
    image_hash: str | None = None
    from_base: bool = Field(False, description="In `show`: the Decision is the base's, which the Asset was made from; it is "
                                               "in the base's journal, and `undo` on this Asset never takes it back.")


def current_decisions(decisions: tuple[CurrentDecision, ...], from_base: bool = False) -> list[DecisionOut]:
    return [DecisionOut(id=d.id, name=d.name, data=d.data, image_hash=d.image_hash, from_base=from_base) for d in decisions]


# set


class SetInput(_StageInput):
    asset: str = Field(description="The Asset ID, such as room.queen_west_alley; or several, comma-separated "
                                   "(character.a,character.b): all are set, or none is.")
    assignments: list[str] = Field(description="key=value pairs: the Stage's parameters and their new values. For a sprite with the Stage "
                                           "`pixellab`: `faces=true` or `faces=false`, its `[sprite.pixellab]` mark.")


class SetAssetData(BaseModel):
    asset: str
    params: dict[str, Scalar]
    stages: list[StageState]


class SetData(BaseModel):
    asset: str = Field(description="The Asset ID as given; with several Assets, the IDs joined by commas.")
    stage: str
    params: dict[str, Scalar] = Field(description="The Stage's parameters as set (for a sprite's `pixellab`: `faces`); empty "
                                                  "with several Assets: see `assets`.")
    stages: list[StageState] = Field(description="The Asset's Stage states; empty with several Assets: see `assets`.")
    assets: list[SetAssetData] = Field(default_factory=list, description="With several Assets: each one's new "
                                                                          "parameters and Stage states, in order.")

    def text(self) -> str:
        if self.assets:
            lines = []
            for each in self.assets:
                lines.append(f"{each.asset} {self.stage}: " + ", ".join(f"{k}={v}" for k, v in each.params.items()))
                lines += [f"  {s.stage:<10} {s.status}" for s in each.stages]
            return "\n".join(lines)
        lines = [f"{self.asset} {self.stage}: " + ", ".join(f"{k}={v}" for k, v in self.params.items())]
        lines += [f"  {s.stage:<10} {s.status}" for s in self.stages]
        return "\n".join(lines)


def _listed_assets(arguments: SetInput) -> list[str]:
    return [a for a in dict.fromkeys(part.strip() for part in arguments.asset.split(",")) if is_asset_id(a)]


@command(
    "set",
    summary="Set a Stage's parameters (key=value ...), checked against the Stage's declared parameters. Several "
            "Assets, comma-separated, are set all or none. For a sprite, the Stage name `pixellab` sets its `[sprite.pixellab]` "
            "table instead: `faces=false` marks it faceless, which `gen --motion keyframes` needs (the Owner's choice).",
    input=SetInput,
    output=SetData,
    kind="writing",
    mcp="exposed",
    cli=CliMeta(positional=("asset", "stage", "assignments")),
    locks=LockNeeds(assets=_listed_assets),
)
def set_params(arguments: SetInput, context: Context) -> Outcome[SetData]:
    project = find_project(context.cwd)
    ids = list(dict.fromkeys(part.strip() for part in arguments.asset.split(",")))
    if not all(ids):
        raise fail("input.invalid", "asset: name each Asset; there is an empty one in the list",
                   fix="kiripix set character.a,character.b <stage> key=value")
    assets = [load_asset(project, asset_id) for asset_id in ids]
    done = editing.set_params_many(project, assets, arguments.stage, arguments.assignments)
    cache = HashCache(project.state_dir)
    each = [SetAssetData(asset=a.id, params=done[a.id],
                         stages=AssetGraph(project, load_asset(project, a.id), cache).states()) for a in assets]
    if len(each) == 1:
        return Outcome(SetData(asset=each[0].asset, stage=arguments.stage, params=each[0].params, stages=each[0].stages))
    return Outcome(SetData(asset=",".join(ids), stage=arguments.stage, params={}, stages=[], assets=each))


# decide


class DecideInput(_StageInput):
    decision: str | None = Field(
        None, description='The Decision as JSON: {"decision": name, "data": {...}, "image_hash": optional}.')
    file: Path | None = Field(None, description="A file holding that JSON, instead of --decision. It may hold a JSON "
                              "array of Decisions for this Stage: all are recorded in order, or none.")
    takes: str | None = Field(None, description="For a sound's `keep`: the Take numbers to keep, in order, such as 3,5,8,11 "
                              "(`kiripix sound-takes` shows them). Recorded by each Take's span, so a re-slice can find it again. "
                              "Instead of --decision and --file.")
    brief: bool = Field(False, description="Leave `current` out of the result: give the count of current Decisions.")

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if sum(value is not None for value in (self.decision, self.file, self.takes)) != 1:
            raise ValueError("give the Decision with --decision, --file or --takes, one of them")
        return self


class DecideData(BaseModel):
    asset: str
    stage: str
    id: str = Field(description="The recorded entry's ID; the last one for an array.")
    parent: str | None
    decision: str
    current: list[DecisionOut] | None = Field(None, description="Every current Decision; null with --brief.")
    count: int = Field(0, description="How many Decisions are current now.")
    ids: list[str] = Field(default_factory=list, description="The IDs recorded, in order.")

    def text(self) -> str:
        recorded = f"{len(self.ids)} Decisions, the last {self.decision}" if len(self.ids) > 1 else self.decision
        return f"{self.asset} {self.stage}: recorded {recorded} ({self.id}); {self.count} current"


@command(
    "decide",
    summary="Record a Decision in a Stage's journal, validated against the Stage's Decision schema.",
    input=DecideInput,
    output=DecideData,
    kind="writing",
    mcp="exposed",
    cli=CliMeta(positional=("asset", "stage")),
    locks=LockNeeds(asset=_asset_lock),
)
def decide(arguments: DecideInput, context: Context) -> Outcome[DecideData]:
    project = find_project(context.cwd)
    asset = load_asset(project, arguments.asset)
    if arguments.takes is not None:
        if arguments.stage != "keep":
            raise fail("decide.takes_need_keep", f"--takes is for a sound's `keep`; the Stage is {arguments.stage}",
                       fix=f"kiripix decide {asset.id} keep --takes {arguments.takes}")
        documents, is_array = [sounds.keep_document(project, asset, arguments.takes)], False
    else:
        if arguments.file is not None:
            path = context.cwd / arguments.file
            try:
                text, source = path.read_text(encoding="utf-8"), str(arguments.file)
            except (OSError, UnicodeDecodeError) as error:
                raise fail("decide.unreadable", f"can't read {arguments.file}: {error}",
                                   fix=f"kiripix decide {asset.id} {arguments.stage} --help") from None
        else:
            assert arguments.decision is not None
            text, source = arguments.decision, "--decision"
        documents, is_array = editing.parse_decisions(text, source, asset, arguments.stage)
    removed = [str(d.data["layer"]) for d in documents
               if arguments.stage == "layers" and d.decision == "remove" and isinstance(d.data.get("layer"), str)]
    if removed and (frozen := frozen_layer_findings(project, asset, removed)):
        raise KiripixError(frozen, ExitCode.CHECK_FAILED)  # an exported Layer's ID is frozen (spec §9)
    unplaced = [str(d.data["id"]) for d in documents
                if arguments.stage == "place" and d.decision == "remove" and isinstance(d.data.get("id"), str)]
    if unplaced and (frozen := frozen_marker_findings(project, asset, unplaced)):
        raise KiripixError(frozen, ExitCode.CHECK_FAILED)  # an exported Marker's ID is frozen (spec §9)
    if refused := _edit_findings(project, asset, arguments.stage, [(d.decision, d.data) for d in documents]):
        raise KiripixError(refused)
    if is_array:
        entries, after = editing.record_decisions(project, asset, arguments.stage, documents)
    else:
        entry, after = editing.record_decision(project, asset, arguments.stage, documents[0])
        entries = [entry]
    last = entries[-1]
    return Outcome(DecideData(asset=asset.id, stage=arguments.stage, id=last.id, parent=last.parent,
                              decision=documents[-1].decision,
                              current=None if arguments.brief else current_decisions(after.current),
                              count=len(after.current), ids=[e.id for e in entries]))


def _edit_findings(project: Project, asset: Asset, stage: str, edits: list[tuple[str, dict[str, Any]]]) -> list[Finding]:
    """What refuses recording these Decisions on the Stage, from the first check that does: a Loop's `remove` or `rename`
    (unknown, an ID taken, or its ID is frozen), a Prop's state (a duplicate ID, an unknown state, or an exported ID), a
    portrait's emotion (a duplicate ID, an unknown emotion, or an exported emotion's remove or rename), spec §9. Each reads
    the Stage's journal itself and keeps to its own Stage."""
    for check in (loop_edit_findings, state_edit_findings, emotion_edit_findings, emotion_freeze_findings,
                  attach_edit_findings, marker_look_findings):
        if found := check(project, asset, stage, edits):
            return found
    return []


# undo and redo


class StepInput(_StageInput):
    brief: bool = Field(False, description="Leave `current` out of the result: give the count of current Decisions.")


class StepData(BaseModel):
    asset: str
    stage: str
    id: str
    target: str
    current: list[DecisionOut] | None = Field(None, description="Every current Decision; null with --brief.")
    count: int = Field(0, description="How many Decisions are current now.")

    def text(self) -> str:
        return f"{self.asset} {self.stage}: {self.count} current Decisions (entry {self.id} on {self.target})"


def _step(entry: journal.JournalEntry, after: journal.Replay, asset_id: str, stage: str, brief: bool) -> StepData:
    target = entry.undo or entry.redo
    assert target is not None
    return StepData(asset=asset_id, stage=stage, id=entry.id, target=target,
                    current=None if brief else current_decisions(after.current), count=len(after.current))


@command(
    "undo",
    summary="Undo a Stage's latest current Decision by appending an undo entry; nothing is removed from the journal.",
    input=StepInput,
    output=StepData,
    kind="writing",
    mcp="exposed",
    cli=CliMeta(positional=("asset", "stage")),
    locks=LockNeeds(asset=_asset_lock),
)
def undo(arguments: StepInput, context: Context) -> Outcome[StepData]:
    project = find_project(context.cwd)
    asset = load_asset(project, arguments.asset)
    entry, after = editing.undo(project, asset, arguments.stage)
    return Outcome(_step(entry, after, asset.id, arguments.stage, arguments.brief))


@command(
    "redo",
    summary="Redo a Stage's latest undone Decision by appending a redo entry.",
    input=StepInput,
    output=StepData,
    kind="writing",
    mcp="exposed",
    cli=CliMeta(positional=("asset", "stage")),
    locks=LockNeeds(asset=_asset_lock),
)
def redo(arguments: StepInput, context: Context) -> Outcome[StepData]:
    project = find_project(context.cwd)
    asset = load_asset(project, arguments.asset)
    if arguments.stage == "layers" and (target := editing.next_redo(project, asset, arguments.stage)) is not None:
        layer = (target.data or {}).get("layer")
        if target.decision == "remove" and isinstance(layer, str) and (
                frozen := frozen_layer_findings(project, asset, [layer])):
            raise KiripixError(frozen, ExitCode.CHECK_FAILED)  # redoing a remove is a remove: the freeze holds
    if arguments.stage == "place" and (target := editing.next_redo(project, asset, arguments.stage)) is not None:
        marker_id = (target.data or {}).get("id")
        if target.decision == "remove" and isinstance(marker_id, str) and (
                frozen := frozen_marker_findings(project, asset, [marker_id])):
            raise KiripixError(frozen, ExitCode.CHECK_FAILED)
    if arguments.stage in ("loops", "source") and (target := editing.next_redo(project, asset, arguments.stage)) is not None:
        # redoing a Decision is recording it: the same checks as `decide`
        if refused := _edit_findings(project, asset, arguments.stage, [(str(target.decision), dict(target.data or {}))]):
            raise KiripixError(refused)
    entry, after = editing.redo(project, asset, arguments.stage)
    return Outcome(_step(entry, after, asset.id, arguments.stage, arguments.brief))


# override


class OverrideInput(_StageInput):
    stage: str = Field(description="The Stage whose image output was painted over.")
    png: Path = Field(description="The painted PNG, the same size as the Stage's image.")


class OverrideData(BaseModel):
    asset: str
    stage: str
    id: str
    file: str
    image_hash: str
    stages: list[StageState]

    def text(self) -> str:
        return f"{self.asset} {self.stage}: recorded an Override ({self.file}); run to apply it"


@command(
    "override",
    summary="Record an Override: a PNG painted over a Stage's image output, applied each time the Stage runs.",
    input=OverrideInput,
    output=OverrideData,
    kind="writing",
    mcp="hidden",
    cli=CliMeta(positional=("asset", "stage", "png")),
    locks=LockNeeds(asset=_asset_lock),
    files=("png",),
)
def override(arguments: OverrideInput, context: Context) -> Outcome[OverrideData]:
    project = find_project(context.cwd)
    asset = load_asset(project, arguments.asset)
    entry, stored = editing.record_override(project, asset, arguments.stage, context.cwd / arguments.png,
                                            str(arguments.png))
    assert entry.image_hash is not None
    states = AssetGraph(project, asset, HashCache(project.state_dir)).states()
    return Outcome(OverrideData(asset=asset.id, stage=arguments.stage, id=entry.id, file=project.relative(stored),
                                image_hash=entry.image_hash, stages=states))


# mask-import


class MaskImportInput(_Input):
    asset: str = Field(description="The Asset ID, such as room.queen_west_alley.")
    png: Path = Field(description="The painted PNG, the Plate's size, in the Masks' colours from `describe`.")


class MaskImportData(BaseModel):
    asset: str
    stage: str
    id: str
    file: str
    stages: list[StageState]

    def text(self) -> str:
        return f"{self.asset} {self.stage}: recorded an import of {self.file}; run to split it into Masks"


@command(
    "mask-import",
    summary="Import a painted mask image: store it by its hash and record the masks Stage's import Decision.",
    input=MaskImportInput,
    output=MaskImportData,
    kind="writing",
    mcp="hidden",
    cli=CliMeta(positional=("asset", "png")),
    locks=LockNeeds(asset=_asset_lock),
    files=("png",),
)
def mask_import(arguments: MaskImportInput, context: Context) -> Outcome[MaskImportData]:
    project = find_project(context.cwd)
    asset = load_asset(project, arguments.asset)
    entry, stored = editing.record_mask_import(project, asset, context.cwd / arguments.png, str(arguments.png))
    states = AssetGraph(project, asset, HashCache(project.state_dir)).states()
    return Outcome(MaskImportData(asset=asset.id, stage=editing.MASKS_STAGE, id=entry.id,
                                  file=project.relative(stored), stages=states))


# plate-import


class PlateImportInput(_Input):
    asset: str = Field(description="The Asset ID, such as room.queen_west_alley.")
    png: Path = Field(description="The Plate image, a PNG or JPEG, the Asset's size.")


class PlateImportData(BaseModel):
    asset: str
    stage: str
    id: str
    file: str
    stages: list[StageState]

    def text(self) -> str:
        return f"{self.asset} {self.stage}: recorded a Plate image {self.file}; run to apply it"


@command(
    "plate-import",
    summary="Import a Plate image: store it by its hash and record the layers Stage's plate Decision.",
    input=PlateImportInput,
    output=PlateImportData,
    kind="writing",
    mcp="hidden",
    cli=CliMeta(positional=("asset", "png")),
    locks=LockNeeds(asset=_asset_lock),
    files=("png",),
)
def plate_import(arguments: PlateImportInput, context: Context) -> Outcome[PlateImportData]:
    project = find_project(context.cwd)
    asset = load_asset(project, arguments.asset)
    entry, stored = editing.record_plate_import(project, asset, context.cwd / arguments.png, str(arguments.png))
    states = AssetGraph(project, asset, HashCache(project.state_dir)).states()
    return Outcome(PlateImportData(asset=asset.id, stage=editing.LAYERS_STAGE, id=entry.id,
                                   file=project.relative(stored), stages=states))


# accept


class AcceptData(BaseModel):
    asset: str
    stage: str
    recorded: list[str]
    stages: list[StageState]

    def text(self) -> str:
        return f"{self.asset} {self.stage}: accepted ({len(self.recorded)} journal entries)"


@command(
    "accept",
    summary="Accept a needs-review Stage: re-record its Decisions against the current image (owner-only).",
    input=_StageInput,
    output=AcceptData,
    kind="owner-only",
    mcp="owner-only",
    cli=CliMeta(positional=("asset", "stage")),
    locks=LockNeeds(asset=_asset_lock),
)
def accept(arguments: _StageInput, context: Context) -> Outcome[AcceptData]:
    project = find_project(context.cwd)
    asset = load_asset(project, arguments.asset)
    appended = editing.accept(project, asset, arguments.stage)
    states = AssetGraph(project, asset, HashCache(project.state_dir)).states()
    return Outcome(AcceptData(asset=asset.id, stage=arguments.stage, recorded=[e.id for e in appended],
                              stages=states))


# note


class NoteInput(_StageInput):
    text: str = Field(description='The hand-over note: why a pass stopped and what is left, at most 2,000 characters.')


class NoteOut(BaseModel):
    id: str = Field(description="The note's ID (a ULID).")
    stage: str
    text: str
    input_hash: str = Field(description="The Stage's input hash when the note was written.")
    live: bool = Field(description="True while its Stage has no Decision, undo, redo or `accept` newer than the note; "
                                   "derived on each read, never stored.")


class NoteData(BaseModel):
    asset: str
    stage: str
    note: NoteOut

    def text(self) -> str:
        return f"{self.asset} {self.stage}: noted ({self.note.id})"


@command(
    "note",
    summary="Write a hand-over note on a Stage: why a pass stopped and what is left. Not a Decision; live until the "
            "Stage has a newer Decision or an accept.",
    input=NoteInput,
    output=NoteData,
    kind="writing",
    mcp="exposed",
    cli=CliMeta(positional=("asset", "stage", "text")),
    locks=LockNeeds(asset=_asset_lock),
)
def note(arguments: NoteInput, context: Context) -> Outcome[NoteData]:
    project = find_project(context.cwd)
    asset = load_asset(project, arguments.asset)
    graph = AssetGraph(project, asset, HashCache(project.state_dir))
    graph.spec(arguments.stage)  # an unknown Stage is refused
    written = notes.add_note(asset, arguments.stage, arguments.text, graph.input_hash(arguments.stage))
    return Outcome(NoteData(asset=asset.id, stage=written.stage, note=NoteOut(
        id=written.id, stage=written.stage, text=written.text, input_hash=written.input_hash, live=True)))
