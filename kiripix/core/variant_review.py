"""The Owner's review of a Variant (ticket 0420): a verdict or a note, and what an agent attached to it.

Two append-only files in the Asset's folder, `verdicts.jsonl` and `attachments.jsonl` (one object per line, LF,
`merge=union`). Each line names the Variant and the place it is in (the Source, one Look, one state, one emotion, one
Loop frame, or the extend pieces: the same image in two places is two Variants), so they outlive the Variant's file:
deleting a rejected Variant leaves its verdict. Neither is a Stage input or a journal entry, so nothing here changes an
input hash or a Stage's status (ADR 0005); a pick is still the `pick` Decision, and `undo` doesn't reach these.

A Variant is *unreviewed* (the `variant` stop of `queue`) when it came in after its place's latest current pick (or the
place has none), isn't picked or joined now, and has no `reject` verdict. "Came in" is a recorded time, never a file's
mtime: the first `at` of its `imported.jsonl` line, or the `time` of the `history.jsonl` entry of the call that made it
(a candidate `gen --side` kept has only that one). A Variant with neither recorded is not new: it is no stop. A note alone
doesn't review it. Attached images are stored as PNGs in `attachments/<variant>/<hash>.png`, which the file route serves.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, ValidationError

from kiripix.checks import Finding, Position
from kiripix.core import atomic, emotions, extend, journal, loopedits, sources
from kiripix.core.assets import HISTORY_FILE, Asset
from kiripix.core.errors import KiripixError, fail
from kiripix.core.graph import AssetGraph
from kiripix.core.hashing import HashCache, hash_bytes
from kiripix.core.images import read_as_png
from kiripix.core.project import Project
from kiripix.core.settings import (
    ATTACHMENT_SCHEMA_VERSION, VERDICT_SCHEMA_VERSION, migrate_attachment_line, migrate_verdict_line)
from kiripix.recipes import portrait, prop_states
from kiripix.recipes.base import PICK
from kiripix.recipes.kit_record import KIT_DIR
from kiripix.recipes.loops import LOOPS_STAGE, former_ids
from kiripix.recipes.looks import LOOKS_STAGE

VERDICTS_FILE = "verdicts.jsonl"
ATTACHMENTS_FILE = "attachments.jsonl"
ATTACHMENTS_DIR = "attachments"
MAX_NOTE_LENGTH = 2000
Verdict = Literal["reject", "note"]
_L = TypeVar("_L", bound="_Line")


class Scope(BaseModel):
    """Where a Variant is kept, as `pick` names it; none of these is the Source (or a sprite's candidates). `piece`: an extend
    piece, a candidate `gen --side` kept (`extend/candidates/`) or one joined (`extend/pieces/`)."""

    model_config = ConfigDict(extra="forbid")

    look: str | None = None
    loop: str | None = None
    frame: int | None = None
    state: str | None = None
    emotion: str | None = None
    piece: bool | None = None

    def given(self) -> dict[str, Any]:
        return {k: v for k, v in self.model_dump().items() if v is not None}

    def flags(self) -> str:
        """The command-line flags that name this place; empty for the Source."""
        return " ".join(f"--{k}" if k == "piece" else f"--{k} {v}" for k, v in self.given().items())

    def key(self) -> str:
        """The place as one string: what a verdict is kept under with the Variant's name."""
        if self.emotion is not None:
            return f"emotion:{self.emotion}"
        if self.state is not None:
            return f"state:{self.state}"
        if self.look is not None:
            return f"look:{self.look}"
        if self.loop is not None:
            return f"loop:{self.loop}:{self.frame}"
        return "piece" if self.piece else "source"


class _Line(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int
    id: str


class VerdictLine(_Line):
    """One line of `verdicts.jsonl`."""

    variant: str
    verdict: Verdict
    note: str
    scope: Scope = Scope()


class AttachmentLine(_Line):
    """One line of `attachments.jsonl`: findings and images attached to a Variant by one `attach`."""

    variant: str
    findings: list[Finding]
    images: list[str]  # relative to the Asset folder, forward slashes
    scope: Scope = Scope()


class AttachedFinding(BaseModel):
    """A finding with the `attach` that stored it."""

    attachment: str
    finding: Finding


@dataclass(frozen=True)
class Review:
    """What is recorded about one Variant in one place."""

    scope: Scope
    verdicts: list[VerdictLine]  # reject verdicts, oldest first
    notes: list[VerdictLine]
    findings: list[AttachedFinding]  # every attach's, oldest first
    images: list[str]  # every attached image, relative to the Asset folder, oldest first

    def errors(self) -> int:
        return sum(1 for f in self.findings if f.finding.severity == "error")


class Reviews:
    """Every review of an Asset, read once: by place and Variant name."""

    def __init__(self, found: dict[tuple[str, str], Review]) -> None:
        self._found = found

    def of(self, scope: Scope, name: str) -> Review | None:
        return self._found.get((scope.key(), name))

    def items(self) -> list[tuple[str, Review]]:
        return [(name, review) for (_, name), review in self._found.items()]


def _read(asset: Asset, file: str, model: type[_L], migrate: Any, version: int, code: str) -> list[_L]:
    path = asset.dir / file
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return []
    found: list[_L] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            document = json.loads(line)
            if not isinstance(document, dict) or "schema_version" not in document:
                raise ValueError("a line is an object with a schema_version")
            entry = model.model_validate(migrate(document, f"{file}:{number}"))
            if entry.schema_version != version:
                raise ValueError(f"schema_version {entry.schema_version} isn't one this Kiripix reads")
            found.append(entry)
        except KiripixError as error:
            raise KiripixError([f.model_copy(update={"code": code}) for f in error.findings]) from None
        except (ValueError, ValidationError) as error:
            raise KiripixError([Finding(
                code=code, message=f"{file}:{number} of {asset.id}: {error}",
                position=Position(asset=asset.id, file=f"{asset.dir.name}/{file}"),
                owner_action=f"Fix line {number} of {path}, or remove it if a bad merge left it behind.")]) from None
    return sorted(found, key=lambda e: e.id)


def read_verdicts(asset: Asset) -> list[VerdictLine]:
    return _read(asset, VERDICTS_FILE, VerdictLine, migrate_verdict_line, VERDICT_SCHEMA_VERSION, "verdict.invalid")


def read_attachments(asset: Asset) -> list[AttachmentLine]:
    return _read(asset, ATTACHMENTS_FILE, AttachmentLine, migrate_attachment_line, ATTACHMENT_SCHEMA_VERSION,
                 "attachment.invalid")


def reviews(asset: Asset) -> Reviews:
    """Every recorded review, a Variant whose file is gone included. Reads the two files once."""
    verdicts: dict[tuple[str, str], list[VerdictLine]] = {}
    scopes: dict[tuple[str, str], Scope] = {}
    for line in read_verdicts(asset):
        key = (line.scope.key(), line.variant)
        verdicts.setdefault(key, []).append(line)
        scopes[key] = line.scope
    attached: dict[tuple[str, str], list[AttachmentLine]] = {}
    for entry in read_attachments(asset):
        key = (entry.scope.key(), entry.variant)
        attached.setdefault(key, []).append(entry)
        scopes[key] = entry.scope
    found: dict[tuple[str, str], Review] = {}
    for key in sorted(scopes):
        mine = verdicts.get(key, [])
        theirs = attached.get(key, [])
        found[key] = Review(
            scope=scopes[key], verdicts=[v for v in mine if v.verdict == "reject"], notes=[v for v in mine if v.verdict == "note"],
            findings=[AttachedFinding(attachment=a.id, finding=f) for a in theirs for f in a.findings],
            images=list(dict.fromkeys(i for a in theirs for i in a.images)))
    return Reviews(found)


def _last_id(asset: Asset) -> str | None:
    return max((e.id for e in [*read_verdicts(asset), *read_attachments(asset)]), default=None)


# finding a Variant, the way `pick` addresses it


def _scope_error(asset: Asset, scope: Scope) -> None:
    position = Position(asset=asset.id)
    if (scope.loop is None) != (scope.frame is None):
        raise fail("variant.loop_needs_frame", "--loop and --frame go together: a Loop's edit is for a frame",
                   fix=f"kiripix show {asset.id}", position=position)
    if scope.frame is not None and scope.frame < 1:
        raise fail("variant.frame_zero", f"frame {scope.frame} of a Loop is the room's own: edit frames count from 1, as "
                   "`pick --loop --frame` counts them", fix=f"kiripix show {asset.id}", position=position)
    if len([k for k in ("look", "loop", "state", "emotion", "piece") if getattr(scope, k) is not None]) > 1:
        raise fail("variant.scope_conflict", f"{scope.flags()} are several places for a Variant: use one of --look, --loop and "
                   "--frame, --state, --emotion, --piece", fix=f"kiripix show {asset.id}", position=position)


def variants_in(project: Project, asset: Asset, scope: Scope, graph: AssetGraph | None = None) -> dict[str, Path]:
    """The Variants (name -> file) in the place `scope` names: the Source's (a sprite's candidates) with none of it."""
    _scope_error(asset, scope)
    position = Position(asset=asset.id)
    if scope.piece:
        found: dict[str, Path] = {}
        for folder in (extend.CANDIDATES, "pieces"):
            found.update({p.stem: p for p in sorted((extend.folder(asset) / folder).glob("*.png"))})
        return found
    graph = graph or AssetGraph(project, asset, HashCache(project.state_dir))
    if scope.emotion is not None:
        declared = emotions.declared_emotions(graph).get(scope.emotion)
        if declared is None:
            raise fail("variant.unknown", f"{asset.id} has no emotion {scope.emotion}", fix=f"kiripix show {asset.id}",
                       position=position)
        return emotions.emotion_variants(asset, declared)
    if scope.state is not None:
        state = sources.declared_states(graph).get(scope.state)
        if state is None:
            raise fail("variant.unknown", f"{asset.id} has no state {scope.state}", fix=f"kiripix show {asset.id}",
                       position=position)
        return sources.state_variants(asset, state)
    if scope.look is not None:
        return sources.look_variants(asset, scope.look)
    if scope.loop is not None and scope.frame is not None:
        if all(spec.name != LOOPS_STAGE for spec in graph.kind.stages):
            return {}
        folders = former_ids(graph.replay(LOOPS_STAGE).current, scope.loop)
        return {name: asset.dir / KIT_DIR / folder / "edits" / str(scope.frame) / f"{name}.png"
                for name, folder in loopedits.frame_variants(asset, folders, scope.frame).items()}
    return sources.variants(asset)


def check_variant(project: Project, asset: Asset, variant: str, scope: Scope, graph: AssetGraph | None = None) -> None:
    """Refuse a Variant the Asset doesn't have in that place, with `variant.unknown`."""
    known = variants_in(project, asset, scope, graph)
    if variant in known:
        return
    where = scope.flags()
    listed = f"; its Variants are {', '.join(known)}" if known else ""
    raise fail("variant.unknown", f"{asset.id} has no Variant '{variant}'" + (f" ({where})" if where else "") + listed,
               fix=f"kiripix show {asset.id}", position=Position(asset=asset.id))


# writing


def add_verdict(project: Project, asset: Asset, variant: str, scope: Scope, verdict: Verdict, note: str) -> VerdictLine:
    """Append a verdict or a note. The caller holds the Asset's lock."""
    text = note.strip()
    command = " ".join(["kiripix verdict", asset.id, variant, verdict, scope.flags(), '--note "<why>"']).replace("  ", " ")
    if len(text) > MAX_NOTE_LENGTH:
        raise fail("verdict.note_too_long", f"--note is at most {MAX_NOTE_LENGTH} characters, this one has {len(text)}",
                   fix=command, position=Position(asset=asset.id))
    if not text:
        raise fail("verdict.note_empty", f"--note is empty: a {verdict} needs the reason, in words", fix=command,
                   position=Position(asset=asset.id))
    check_variant(project, asset, variant, scope)
    line = VerdictLine(schema_version=VERDICT_SCHEMA_VERSION, id=journal.new_ulid(_last_id(asset)), variant=variant,
                       verdict=verdict, note=text, scope=scope)
    atomic.append_jsonl(asset.dir / VERDICTS_FILE, line.model_dump(mode="json"))
    return line


def parse_findings(document: object, shown: str) -> list[Finding]:
    """Findings from a findings.json: a list of them, or an object with a `findings` list."""
    items = document.get("findings") if isinstance(document, dict) else document
    if not isinstance(items, list):
        raise fail("attach.findings_invalid", f"{shown} isn't a list of findings, or an object with a `findings` list",
                   fix="kiripix schema check", position=Position(file=shown))
    found: list[Finding] = []
    for number, item in enumerate(items):
        try:
            found.append(Finding.model_validate(item))
        except ValidationError as error:
            raise fail("attach.findings_invalid", f"{shown}: finding {number}: {error.errors()[0]['msg']}",
                       fix="kiripix schema check", position=Position(file=shown)) from None
    return found


def add_attachment(project: Project, asset: Asset, variant: str, scope: Scope, findings: list[Finding],
                   images: list[bytes]) -> tuple[AttachmentLine, list[str]]:
    """Store images (PNG bytes, already checked with `read_as_png`) under `attachments/<variant>/` and append the line.
    Returns it and the images' paths relative to the Project. The caller holds the Asset's lock."""
    check_variant(project, asset, variant, scope)
    stored: list[str] = []
    for data in images:
        path = asset.dir / ATTACHMENTS_DIR / variant / f"{hash_bytes(data)[:sources.VARIANT_NAME_LENGTH]}.png"
        if not path.is_file():
            atomic.write_bytes(path, data)
        stored.append(path.relative_to(asset.dir).as_posix())
    line = AttachmentLine(schema_version=ATTACHMENT_SCHEMA_VERSION, id=journal.new_ulid(_last_id(asset)), variant=variant,
                          findings=findings, images=stored, scope=scope)
    atomic.append_jsonl(asset.dir / ATTACHMENTS_FILE, line.model_dump(mode="json"))
    return line, [project.relative(asset.dir / s) for s in stored]


def load_images(files: list[Path], shown: list[str]) -> list[bytes]:
    return [read_as_png(f, s)[0] for f, s in zip(files, shown, strict=True)]


# when a Variant came in, and with which call


class CallInputRecord(BaseModel):
    path: str
    sha256: str
    role: str


class VariantCall(BaseModel):
    """The Provider call that made a Variant, from `history.jsonl`: its id, Provider, prompt and the images it sent (the
    layout reference among them, by `role`)."""

    call: str
    provider: str
    model: str
    prompt: str
    inputs: list[CallInputRecord]


def _seconds(text: str) -> float:
    return datetime.fromisoformat(text).timestamp()


def _history(asset: Asset) -> list[dict[str, Any]]:
    path = asset.dir / HISTORY_FILE
    if not path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line) if line.strip() else None
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("outcome") == "done" and isinstance(entry.get("variants"), list):
            entries.append(entry)
    return entries


def calls(asset: Asset) -> dict[str, VariantCall]:
    """The call that made each Variant, by Variant name (the newest, when two made the same image)."""
    found: dict[str, VariantCall] = {}
    for entry in _history(asset):
        try:
            record = VariantCall(call=entry["call"], provider=entry["provider"], model=entry["provider_model"],
                                 prompt=entry["prompt"], inputs=[CallInputRecord.model_validate(i) for i in entry["inputs"]])
        except (KeyError, ValidationError):
            continue
        for name in entry["variants"]:
            found[str(name)] = record
    return found


def arrivals(asset: Asset) -> dict[str, float]:
    """When each Variant came in (seconds since the epoch), the earliest record of it: the `at` of an `imported.jsonl` line
    (by file stem) or the `time` of the `history.jsonl` entry of the call that made it. A Variant with neither isn't listed."""
    found: dict[str, float] = {}

    def note(name: str, text: object) -> None:
        if isinstance(text, str):
            try:
                found[name] = min(found.get(name, float("inf")), _seconds(text))
            except ValueError:
                pass

    path = asset.dir / sources.IMPORTED_FILE
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line) if line.strip() else None
            except ValueError:
                continue
            if isinstance(entry, dict) and isinstance(entry.get("file"), str):
                note(Path(entry["file"]).stem, entry.get("at"))
    for entry in _history(asset):
        for name in entry["variants"]:
            note(str(name), entry.get("time"))
    return found


# the `variant` stop of `queue`


@dataclass(frozen=True)
class Unreviewed:
    stage: str
    variant: str
    file: Path
    scope: Scope
    error_findings: int


def _current_picks(graph: AssetGraph) -> dict[str, list[tuple[str, str]]]:
    """The current `pick`, `state_pick` and `emotion_pick` Decisions by place key: (Variant, entry ID). An undone pick isn't
    current, so it counts neither as a pick nor for the cutoff."""
    found: dict[str, list[tuple[str, str]]] = {}
    names = {PICK.name, prop_states.STATE_PICK.name, portrait.EMOTION_PICK.name}
    for spec in graph.kind.stages:
        if not any(d.name in names for d in spec.decisions):
            continue
        for decision in graph.replay(spec.name).current:
            data = decision.data
            if decision.name in names and "loop" not in data:
                place = Scope(look=data.get("look"), state=data.get("state"), emotion=data.get("emotion")).key()
                found.setdefault(place, []).append((str(data.get("variant")), decision.id))
    return found


def _joined(asset: Asset) -> tuple[set[str], list[str]]:
    """The extend pieces joined: their names, and the IDs of the journal entries that joined them. `undo` takes the newest
    back; a `done` keeps the pieces it closed."""
    live: list[extend.ExtendEntry] = []
    settled: list[extend.ExtendEntry] = []
    for entry in extend.read_journal(asset):
        if entry.action == "add":
            live.append(entry)
        elif entry.action == "undo" and live:
            live.pop()
        elif entry.action == "done":
            settled.extend(live)
            live.clear()
    both = [*settled, *live]
    return {e.piece for e in both if e.piece}, [e.id for e in both]


def _places(graph: AssetGraph, asset: Asset) -> list[tuple[str, Scope, dict[str, Path]]]:
    """The places that hold image Variants, with the Stage that takes their pick: the Source, each Look with an edit, each
    declared state, each declared emotion, and the extend candidates. Not a character's Models, a sound's recordings, a
    sprite's candidates or a Loop's frame edits."""
    found: list[tuple[str, Scope, dict[str, Path]]] = []
    stages = {s.name for s in graph.kind.stages}
    pick_stage = next((s.name for s in graph.kind.stages if any(d.name == PICK.name for d in s.decisions)), None)
    if (pick_stage is not None and not sources.takes_models(asset) and not sources.takes_sheets(asset)
            and asset.kind != sources.SOUND):
        found.append((pick_stage, Scope(), sources.variants(asset)))
        candidates = extend.folder(asset) / extend.CANDIDATES
        if candidates.is_dir():
            found.append((pick_stage, Scope(piece=True), {p.stem: p for p in sorted(candidates.glob("*.png"))}))
    if LOOKS_STAGE in stages:
        found += [(LOOKS_STAGE, Scope(look=look), sources.look_variants(asset, look)) for look in sources.looks_with_edits(asset)]
    for state in sources.declared_states(graph).values():
        found.append((prop_states.SOURCE_STAGE, Scope(state=state.id), sources.state_variants(asset, state)))
    for emotion in emotions.declared_emotions(graph).values():
        found.append((portrait.SOURCE_STAGE, Scope(emotion=emotion.id), emotions.emotion_variants(asset, emotion)))
    return found


def unreviewed(graph: AssetGraph) -> list[Unreviewed]:
    """The Asset's Variants waiting for a verdict, in Stage order, place order, then the order they came in."""
    asset = graph.asset
    places = _places(graph, asset)
    if not places:
        return []
    picks = _current_picks(graph)
    known = reviews(asset)
    came = arrivals(asset)
    joined, joined_ids = _joined(asset) if any(s.piece for _, s, _ in places) else (set(), [])
    found: list[Unreviewed] = []
    for stage, scope, files in places:
        if scope.piece:
            settled, ids = joined, joined_ids
        else:
            settled = {v for v, _ in picks.get(scope.key(), [])}
            ids = [i for _, i in picks.get(scope.key(), [])]
        cut = max((int(journal.ulid_time(i) * 1000) for i in ids), default=None)
        waiting: list[tuple[float, str, Path]] = []
        for name, path in files.items():
            review = known.of(scope, name)
            at = came.get(name)
            if name in settled or (review is not None and review.verdicts) or at is None:
                continue
            if cut is not None and int(at * 1000) <= cut:
                continue
            waiting.append((at, name, path))
        for _, name, path in sorted(waiting):
            review = known.of(scope, name)
            found.append(Unreviewed(stage, name, path, scope, review.errors() if review else 0))
    return found
