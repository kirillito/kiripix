"""Variants and the Pick: `import` copies an outside image into `src/` as a Variant, `pick` chooses the Source.

A Variant is `src/<hash>.png`, named by the start of its content hash, so importing the same image twice is a no-op
and a Variant never changes once picked. A character's Variants are Models instead: `src/<hash>.glb`, `.fbx` or
`.blend`. A character also has clip sources (`src/clips/<name>.<hash>.<ext>`, named by the file stem, which a `clip`
Decision's `source` names) and one rigged file (`src/rigged/<hash>.<ext>`, the Mixamo round trip's result). A generated
character has, in place of Models, one parameter file (`src/parameters/<name>`, ticket 0224), which the Project's generator
builds its Model from. The caller holds the Asset lock.
"""

import re
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

from kiripix.checks import Position
from kiripix.core import atomic, changes, editing, journal, sheets
from kiripix.core.assets import Asset
from kiripix.core.errors import ExitCode, fail
from kiripix.core.graph import AssetGraph
from kiripix.core.hashing import HashCache, hash_bytes
from kiripix.core.images import read_as_png
from kiripix.core.kinds import get_kind
from kiripix.core.project import Project
from kiripix.recipes import prop_states
from kiripix.recipes.base import PICK, StageSpec
from kiripix.recipes.prop_states import DeclaredState
from kiripix.recipes.looks import LOOK_ID, LOOKS_DIR, LOOKS_STAGE

VARIANT_NAME_LENGTH = 16  # hex digits of the SHA-256: 64 bits, plenty for one Asset's Variants
MODEL_SUFFIXES = (".glb", ".fbx", ".blend")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")
_IMAGE_SIGNATURES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")
CHARACTER = "character"
ROOM = "room"
SOUND = "sound"
SOUND_SUFFIXES = (".wav", ".flac", ".mp3", ".ogg")  # a sound's recordings (`kiripix.recipes.ffmpeg.SUFFIXES`)


def takes_sheets(asset: Asset) -> bool:
    """A sprite Asset (a Kind that declares it) takes sheets, not Variants."""
    return get_kind(asset.kind).takes_sheets


def takes_models(asset: Asset) -> bool:
    """A character, and a Wearable (a Kind with a body), take 3D Models."""
    return asset.kind == CHARACTER or bool(get_kind(asset.kind).takes_body)


def variants(asset: Asset) -> dict[str, Path]:
    """The Asset's Variants by name, sorted: images, or for a character its Models."""
    suffixes = MODEL_SUFFIXES if takes_models(asset) else SOUND_SUFFIXES if asset.kind == SOUND else (".png",)
    return {path.stem: path for path in sorted((asset.dir / "src").glob("*")) if path.is_file()
            and path.suffix in suffixes}


def clip_sources(asset: Asset) -> dict[str, Path]:
    """A character's animation files by name (the file stem they were imported with), sorted."""
    found = {}
    for path in sorted((asset.dir / "src" / "clips").glob("*")):
        if path.is_file() and path.suffix in MODEL_SUFFIXES:
            found[Path(path.stem).stem] = path
    return dict(sorted(found.items()))


PARAMETERS_DIR = "parameters"  # under `src/`: a generated character's parameter file (ticket 0224), kept under its own name
PARAMETER_SUFFIXES = (".toml", ".json")
_PARAMETER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def parameters(asset: Asset) -> Path | None:
    """A generated character's parameter file, from which the Project's generator builds its Model; None without one."""
    found = [p for p in sorted((asset.dir / "src" / PARAMETERS_DIR).glob("*")) if p.is_file()]
    return found[-1] if found else None


def check_parameters(file: Path, shown: str, asset_id: str | None = None) -> None:
    """Refuse a file that can't be a parameter file, by its name alone."""
    if file.suffix.lower() not in PARAMETER_SUFFIXES or not _PARAMETER_NAME.match(file.name):
        raise fail("import.not_parameters", f"{shown} is not a parameter file: a .toml or .json file, named in letters, "
                   "digits, dots, dashes and underscores",
                   owner_action="Give the generator's parameter file as a .toml or .json file.",
                   position=Position(asset=asset_id, file=shown))


def _import_parameters(asset: Asset, file: Path, shown: str, data: bytes) -> tuple[str, Path, bool]:
    """Store a parameter file as `src/parameters/<its name>`, in place of any other: it is the character's Source, so it
    needs no Pick, and it may be edited where it is. Refused for a character that has an imported Model."""
    position = Position(asset=asset.id, file=shown)
    check_parameters(file, shown, asset.id)
    if variants(asset):
        raise fail("import.model_or_parameters", f"{asset.id} has an imported Model ({', '.join(variants(asset))}), and a "
                   "character's Model is either imported or built from a parameter file",
                   owner_action=f"Make another character for the generated Model (kiripix new character <name> "
                                f"--from-parameters {shown}), or remove the Models from {asset.id}'s src/ folder first.",
                   position=position)
    folder = asset.dir / "src" / PARAMETERS_DIR
    path = folder / file.name
    created = not path.is_file() or path.read_bytes() != data
    if created:
        atomic.write_bytes(path, data)
    for old in folder.glob("*"):
        if old != path and old.is_file():
            changes.remove(old)
    return file.name, path, created


def rigged(asset: Asset) -> Path | None:
    """The character's rigged file, if one was imported."""
    found = [p for p in sorted((asset.dir / "src" / "rigged").glob("*")) if p.is_file() and p.suffix in MODEL_SUFFIXES]
    return max(found, key=lambda p: p.stat().st_mtime_ns) if found else None  # the newest, if a replace was cut short


def _slug(asset: Asset) -> str:
    return asset.id.split(".", 1)[-1]


def _read_for_import(file: Path, shown: str) -> bytes:
    try:
        return file.read_bytes()
    except (FileNotFoundError, IsADirectoryError, PermissionError):
        raise fail("import.not_found", f"no file at {shown}", owner_action=f"Check the path {shown}.") from None


def _is_image(file: Path, data: bytes) -> bool:
    return file.suffix.lower() in IMAGE_SUFFIXES or data.startswith(_IMAGE_SIGNATURES)


def _model_suffix(asset: Asset, file: Path, shown: str) -> str:
    suffix = file.suffix.lower()
    if suffix not in MODEL_SUFFIXES:
        raise fail("import.not_a_model", f"{shown} is not a .glb, .fbx or .blend file",
                   owner_action=f"Export {shown} from your 3D tool as a .glb, .fbx or .blend.",
                   position=Position(asset=asset.id, file=shown))
    return suffix


IMPORTED_FILE = "imported.jsonl"  # in the Asset folder, not `src/`: a Stage hashes `src/*`, and a name isn't an input
IMPORTED_SCHEMA_VERSION = 4  # 2 (ticket 0388) adds `provider` and `call`; 3 (ticket 0395) a recording's `url`, `author`, `licence` and `at`; 4 (ticket 0412) a generated image's `opaque` and `empty`; an older line reads with them null, in memory

class ImportedName(BaseModel):
    """One line of `imported.jsonl`: the file name a stored file was imported with. The newest line for a file wins."""
    model_config = ConfigDict(extra="forbid")

    schema_version: int
    file: str  # the stored file, relative to the Asset folder, with forward slashes
    imported_as: str
    provider: str | None = None  # a sheet `gen` made: the Provider and the call that made it
    call: str | None = None
    url: str | None = None  # a sound's Provenance (ADR 0016, decision 8): where the recording came from, who made it, its licence
    author: str | None = None
    licence: str | None = None
    at: str | None = None  # when the line was written (UTC): the newest line of a file wins, and the file is `merge=union`
    opaque: float | None = None  # an image a Provider made (ticket 0412): the share of its pixels with alpha > 0
    empty: bool | None = None  # True: under `[providers] empty_below` when stored; `pick` refuses it without --allow-empty


def arrived() -> str:
    """When a Variant came in, UTC to the millisecond: the `at` of its first `imported.jsonl` line, which `queue` compares with
    the Pick's time (ticket 0420). A file's mtime isn't one: a clone or a checkout resets it."""
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _relative(asset: Asset, path: Path) -> str:
    return path.relative_to(asset.dir).as_posix()


def imported_names(asset: Asset) -> dict[str, str]:
    """The original file name of each stored file (key: its path relative to the Asset folder), from `imported.jsonl`.
    A file imported before the record existed isn't listed."""
    path = asset.dir / IMPORTED_FILE
    if not path.is_file():
        return {}
    names: dict[str, str] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            entry = ImportedName.model_validate_json(line)
        except ValidationError as error:
            raise fail("import.record_invalid", f"{asset.id}/{IMPORTED_FILE} line {number} is not valid: {error.errors()[0]['msg']}",
                       owner_action=f"Fix or remove line {number} of {IMPORTED_FILE} in {asset.id}.") from None
        if entry.schema_version not in (1, 2, 3, IMPORTED_SCHEMA_VERSION):
            raise fail("import.record_invalid", f"{asset.id}/{IMPORTED_FILE} line {number} has schema_version "
                       f"{entry.schema_version}; this Kiripix reads {IMPORTED_SCHEMA_VERSION}",
                       owner_action="Update Kiripix.")
        names[entry.file] = entry.imported_as
    return names


def imported_as(asset: Asset, path: Path) -> str | None:
    return imported_names(asset).get(_relative(asset, path))


def import_file(asset: Asset, file: Path, shown: str, role: str) -> tuple[str, Path, bool]:
    """Add a file to the Asset in a role. Returns its name, its path, and whether anything new was stored.
    Records the name the file was imported with (the newer name, if the same content comes again)."""
    name, path, created = _import(asset, file, shown, role)
    if imported_as(asset, path) != file.name:
        atomic.append_jsonl_many(asset.dir / IMPORTED_FILE, [
            {"schema_version": IMPORTED_SCHEMA_VERSION, "file": _relative(asset, path), "imported_as": file.name,
             "at": arrived()}])
    return name, path, created


def imported_record(asset: Asset, path: Path) -> ImportedName | None:
    """The newest `imported.jsonl` line of a stored file (who made it and with which call, for a generated one); None when
    it has none."""
    record = asset.dir / IMPORTED_FILE
    if not record.is_file():
        return None
    found: ImportedName | None = None
    for line in record.read_text(encoding="utf-8").splitlines():
        try:
            entry = ImportedName.model_validate_json(line) if line.strip() else None
        except ValidationError:
            continue
        if entry is not None and entry.file == _relative(asset, path):
            found = entry
    return found


def import_generated_variant(asset: Asset, file: Path, shown: str, provider: str, call: str) -> tuple[str, Path, bool]:
    """An image a Provider's call made (ticket 0390), stored in `src/` as a Variant is, and recorded in `imported.jsonl` with
    the Provider and the call. A sprite keeps these as candidates: `pick` turns the one chosen into a sheet."""
    name, path, created = import_variant(asset, file, shown)
    atomic.append_jsonl_many(asset.dir / IMPORTED_FILE, [
        {"schema_version": IMPORTED_SCHEMA_VERSION, "file": _relative(asset, path), "imported_as": shown,
         "provider": provider, "call": call, "at": arrived()}])
    return name, path, created


def record_generated(asset: Asset, path: Path, shown: str, provider: str, call: str, opaque: float, empty: bool) -> None:
    """The `imported.jsonl` line of an image a Provider's call made (ticket 0412): the Provider, the call, its opaque share
    and whether it is empty. It is the file's newest line, so it wins over the one its import wrote."""
    atomic.append_jsonl_many(asset.dir / IMPORTED_FILE, [
        {"schema_version": IMPORTED_SCHEMA_VERSION, "file": _relative(asset, path), "imported_as": shown,
         "provider": provider, "call": call, "opaque": round(opaque, 6), "empty": empty}])


def empty_variants(asset: Asset) -> dict[str, float]:
    """The Variants (any folder: a Source's, a Look's, a state's, an emotion's) whose newest `imported.jsonl` line marks
    them empty (ticket 0412): their name -> their opaque share."""
    record = asset.dir / IMPORTED_FILE
    if not record.is_file():
        return {}
    newest: dict[str, ImportedName] = {}
    for line in record.read_text(encoding="utf-8").splitlines():
        try:
            entry = ImportedName.model_validate_json(line) if line.strip() else None
        except ValidationError:
            continue
        if entry is not None:
            newest[entry.file] = entry
    return {Path(file).stem: entry.opaque or 0.0 for file, entry in newest.items() if entry.empty}


def refuse_empty(asset: Asset, variant: str, again: str) -> None:
    """`pick.variant_empty` for a Variant marked empty (ticket 0412), unless the Owner said `--allow-empty`."""
    share = empty_variants(asset).get(variant)
    if share is not None:
        raise fail("pick.variant_empty", f"{asset.id}'s Variant {variant} is empty: {share:.1%} of its pixels are opaque "
                   "(the Provider's call gave next to nothing)",
                   owner_action=f"Look at it first; to pick it all the same: {again} --allow-empty",
                   position=Position(asset=asset.id), exit_code=ExitCode.NEEDS_OWNER)


def import_generated_sheet(asset: Asset, data: bytes, shown: str, provider: str | None, call: str | None) -> tuple[str, Path, bool]:
    """A sheet a Provider's call made (ticket 0388), stored as `import --role sheet` stores one, with the same ZIP checks,
    and recorded in `imported.jsonl` with the Provider and the call. Returns its name, its path and whether it is new."""
    suffix = sheets.check(data, shown, Position(asset=asset.id, file=shown))
    name, path, created = _store(asset.dir / "src" / sheets.SHEETS_DIR, hash_bytes(data)[:VARIANT_NAME_LENGTH], suffix, data)
    atomic.append_jsonl_many(asset.dir / IMPORTED_FILE, [
        {"schema_version": IMPORTED_SCHEMA_VERSION, "file": _relative(asset, path), "imported_as": shown,
         "provider": provider, "call": call}])
    return name, path, created


def _import(asset: Asset, file: Path, shown: str, role: str) -> tuple[str, Path, bool]:
    """A character takes Models (`.glb`, `.fbx`, `.blend`) and a room or Prop images; the wrong one is refused with
    the Kind that takes it."""
    data = _read_for_import(file, shown)
    position = Position(asset=asset.id, file=shown)
    if takes_sheets(asset):
        if role in ("clip-source", "rigged", "parameters"):
            raise fail("import.role_needs_character", f"--role {role} is for a character; {asset.id} is a {asset.kind}",
                       fix=f"kiripix import {asset.id} {shown} --role sheet", position=position)
        if role != "sheet":
            raise fail("import.sprite_takes_sheets", f"{asset.id} is a {asset.kind}, which takes sheets, not Variants",
                       fix=f"kiripix import {asset.id} {shown} --role sheet", position=position)
        suffix = sheets.check(data, shown, position)
        return _store(asset.dir / "src" / sheets.SHEETS_DIR, hash_bytes(data)[:VARIANT_NAME_LENGTH], suffix, data)
    if role == "sheet":
        raise fail("import.role_needs_sprite", f"--role sheet is for a sprite; {asset.id} is a {asset.kind}",
                   owner_action="Import a sheet into a sprite Asset, or make one with kiripix new sprite <name>.",
                   position=position)
    if not takes_models(asset):
        if role != "variant":
            raise fail("import.role_needs_character", f"--role {role} is for a character; {asset.id} is a {asset.kind}",
                       fix=f"kiripix new character {_slug(asset)}", position=position)
        if file.suffix.lower() in MODEL_SUFFIXES and not _is_image(file, data):
            raise fail("import.model_needs_character",
                       f"{shown} is a 3D Model, and a {asset.kind} takes an image (a PNG or JPEG)",
                       fix=f"kiripix new character {_slug(asset)}", position=position)
        return import_variant(asset, file, shown)
    if role == "clip-source" and get_kind(asset.kind).takes_body:
        raise fail("import.wearable_uses_body_clips", f"{asset.id} is a {asset.kind}, which uses its body's clips, not its own",
                   owner_action=f"Import the animation file into the body: kiripix import <body> {shown} --role clip-source.",
                   position=position)
    if role == "parameters":
        return _import_parameters(asset, file, shown, data)
    if _is_image(file, data):
        raise fail("import.image_needs_room_or_prop",
                   f"{shown} is an image, and a character takes a Model (.glb, .fbx or .blend)",
                   fix=f"kiripix new prop {_slug(asset)}", position=position)
    suffix = _model_suffix(asset, file, shown)
    digest = hash_bytes(data)[:VARIANT_NAME_LENGTH]
    if role == "variant":
        if (generated_from := parameters(asset)) is not None:
            raise fail("import.model_or_parameters", f"{asset.id} has a parameter file ({generated_from.name}), and a "
                       "character's Model is either built from one or imported",
                       owner_action=f"Make another character for the imported Model (kiripix new character <name>), or "
                                    f"remove {generated_from.name} from {asset.id}'s src/{PARAMETERS_DIR}/ folder first.",
                       position=position)
        return _store(asset.dir / "src", digest, suffix, data)
    if role == "rigged":
        name, path, created = _store(asset.dir / "src" / "rigged", digest, suffix, data)
        if created:
            for old in (asset.dir / "src" / "rigged").glob("*"):
                if old != path and old.suffix in MODEL_SUFFIXES:
                    changes.remove(old)
        return name, path, created
    name = file.stem
    folder = asset.dir / "src" / "clips"
    path = folder / f"{name}.{digest}{suffix}"
    if path.exists():
        return name, path, False
    atomic.write_bytes(path, data)
    for old in folder.glob("*"):  # the same name with other content replaces the earlier file
        if old != path and old.suffix in MODEL_SUFFIXES and Path(old.stem).stem == name:
            changes.remove(old)
    return name, path, True


def _store(folder: Path, digest: str, suffix: str, data: bytes) -> tuple[str, Path, bool]:
    path = folder / f"{digest}{suffix}"
    if path.exists():
        return digest, path, False
    atomic.write_bytes(path, data)
    return digest, path, True


def look_variants(asset: Asset, look: str) -> dict[str, Path]:
    """A room's Look's edit Variants by name, sorted: `src/looks/<look>/<hash>.png`."""
    return {path.stem: path for path in sorted((asset.dir / LOOKS_DIR / look).glob("*.png")) if path.is_file()}


def looks_with_edits(asset: Asset) -> list[str]:
    """The Looks that have a stored edit, sorted."""
    return sorted(path.name for path in (asset.dir / LOOKS_DIR).glob("*") if path.is_dir() and look_variants(asset, path.name))


def picked_look_edits(graph: AssetGraph) -> dict[str, str]:
    """Each Look's picked edit Variant, from the `looks` Stage's current Decisions; the latest Pick of a Look counts."""
    if all(spec.name != LOOKS_STAGE for spec in graph.kind.stages):
        return {}
    found: dict[str, str] = {}
    for decision in graph.replay(LOOKS_STAGE).current:
        if decision.name == PICK.name:
            found[str(decision.data["look"])] = str(decision.data["variant"])
    return found


def check_look_id(asset: Asset, look: str) -> None:
    """Refuse a Look ID that isn't one (`look.invalid_id`)."""
    _check_look_id(asset, look)


def _check_look_id(asset: Asset, look: str) -> None:
    if re.fullmatch(LOOK_ID, look) is None:
        raise fail("look.invalid_id", f"'{look}' is not a Look ID: lower-case letters, digits and underscores, in "
                   "parts joined by dots", owner_action="Choose an ID such as door_cell_3 or circuit.hall.",
                   position=Position(asset=asset.id))


def import_look(project: Project, asset: Asset, file: Path, shown: str, role: str, look: str) -> tuple[str, Path, bool]:
    """Add an image as an edit Variant of a room's Look, in `src/looks/<look>/` (a JPEG is stored as a PNG), so the room's
    `source` Stage is untouched. Refused for a non-room Asset, and for a room with no picked Source (an edit is of a
    Source). Records the name the file was imported with."""
    position = Position(asset=asset.id, file=shown)
    if asset.kind != ROOM:
        raise fail("import.look_needs_room", f"--look is for a room; {asset.id} is a {asset.kind}",
                   owner_action="Import a Look's edit into a room Asset.", position=position)
    if role != "variant":
        raise fail("import.look_takes_images", f"--role {role} doesn't apply to a Look's edit, which is an image",
                   fix=f"kiripix import {asset.id} {shown} --look {look}", position=position)
    _check_look_id(asset, look)
    graph = AssetGraph(project, asset, HashCache(project.state_dir))
    if picked(graph) is None:
        found = variants(asset)
        if len(found) == 1:
            raise fail("import.look_needs_source", f"{asset.id} has no picked Source for the edit to be made on",
                       fix=f"kiripix pick {asset.id} {next(iter(found))}", position=position)
        raise fail("import.look_needs_source", f"{asset.id} has no picked Source for the edit to be made on",
                   owner_action=f"Pick the room's Source first: kiripix pick {asset.id} <variant>.", position=position)
    name, path, created = _store_image(asset.dir / LOOKS_DIR / look, file, shown)
    if imported_as(asset, path) != file.name:
        atomic.append_jsonl_many(asset.dir / IMPORTED_FILE, [
            {"schema_version": IMPORTED_SCHEMA_VERSION, "file": _relative(asset, path), "imported_as": file.name,
             "at": arrived()}])
    return name, path, created


PROP = "prop"


def declared_states(graph: AssetGraph) -> dict[str, DeclaredState]:
    """A Prop's declared states (the `state` Decisions of `source`, edits replayed); none for another Kind."""
    if graph.asset.kind != PROP:
        return {}
    return prop_states.declared_states(graph.decisions(graph.spec(prop_states.SOURCE_STAGE)))


def default_state(graph: AssetGraph) -> str:
    """The ID of a Prop's default state: the brief's `state`."""
    return str(graph.params(graph.spec(prop_states.BRIEF_STAGE))["state"])


def state_variants(asset: Asset, state: DeclaredState) -> dict[str, Path]:
    """A state's Variants by name, sorted: `src/states/<folder>/<hash>.png`."""
    return {path.stem: path for path in sorted((asset.dir / prop_states.STATES_DIR / state.folder).glob("*.png"))
            if path.is_file()}


def picked_states(graph: AssetGraph) -> dict[str, str]:
    """Each declared state's picked Variant; the latest Pick of a state counts."""
    return prop_states.state_picks(graph.decisions(graph.spec(prop_states.SOURCE_STAGE))) if graph.asset.kind == PROP else {}


def _declared_state(graph: AssetGraph, state: str, command: str, position: Position) -> DeclaredState:
    """The declared state, or the refusal: the default's ID is no other state, and an undeclared one has a fix that
    declares it (at the brief's size)."""
    asset = graph.asset
    if graph.asset.kind != PROP:
        raise fail(f"{command}.state_needs_prop", f"--state is for a Prop; {asset.id} is a {asset.kind}",
                   owner_action="Use --state on a Prop's states.", position=position)
    if state == default_state(graph):
        raise fail("prop.state_duplicate", f"{state} is the default state's ID (the brief's `state`), so it isn't another "
                   f"state: the default state's image is the Source", fix=f"kiripix {command} {asset.id} <file>"
                   if command == "import" else f"kiripix pick {asset.id} <variant>", position=position)
    declared = declared_states(graph)
    if state not in declared:
        brief = graph.params(graph.spec(prop_states.BRIEF_STAGE))
        if re.fullmatch(prop_states.STATE_ID, state) is None:
            raise fail("prop.state_unknown", f"'{state}' is not a state ID: lower-case snake_case, such as toppled",
                       owner_action="Choose an ID such as toppled or cracked_2.", position=position)
        raise fail("prop.state_unknown", f"{asset.id} has no state {state}"
                   + (f"; its states are {', '.join(declared)}" if declared else ""), position=position,
                   fix=prop_states.declare_command(asset.id, state, int(str(brief["width"])), int(str(brief["height"]))))
    return declared[state]


def declared_state(graph: AssetGraph, state: str, command: str) -> DeclaredState:
    """A Prop's declared state, or the refusal `import` and `pick` give (for `gen`, ticket 0379, before a call is paid)."""
    return _declared_state(graph, state, command, Position(asset=graph.asset.id))


def import_state(project: Project, asset: Asset, file: Path, shown: str, role: str, state: str) -> tuple[
        DeclaredState, str, Path, bool]:
    """Add an image as a Variant of a Prop's declared state, in `src/states/<state>/` (a JPEG is stored as a PNG); the
    default state's Source is untouched. Returns the state, the Variant's name and path, and whether it is new. Records
    the name the file was imported with."""
    position = Position(asset=asset.id, file=shown)
    if role != "variant":
        raise fail("import.state_takes_images", f"--role {role} doesn't apply to a state's image",
                   fix=f"kiripix import {asset.id} {shown} --state {state}", position=position)
    declared = _declared_state(AssetGraph(project, asset, HashCache(project.state_dir)), state, "import", position)
    name, path, created = _store_image(asset.dir / prop_states.STATES_DIR / declared.folder, file, shown)
    if imported_as(asset, path) != file.name:
        atomic.append_jsonl_many(asset.dir / IMPORTED_FILE, [
            {"schema_version": IMPORTED_SCHEMA_VERSION, "file": _relative(asset, path), "imported_as": file.name,
             "at": arrived()}])
    return declared, name, path, created


def pick_state(project: Project, asset: Asset, state: str, variant: str) -> tuple[StageSpec, journal.JournalEntry]:
    """Record a `state_pick` Decision on the `source` Stage: the Variant of a Prop's declared state. The same entry
    `decide` would write."""
    position = Position(asset=asset.id, stage=prop_states.SOURCE_STAGE)
    graph = AssetGraph(project, asset, HashCache(project.state_dir))
    declared = _declared_state(graph, state, "pick", position)
    known = state_variants(asset, declared)
    if variant not in known:
        if not known:
            raise fail("pick.unknown_variant", f"the state {state} of {asset.id} has no Variants yet", position=position,
                       fix=f"kiripix import {asset.id} <file> --state {state}")
        raise fail("pick.unknown_variant", f"the state {state} of {asset.id} has no Variant '{variant}'; its Variants are "
                   f"{', '.join(known)}", position=position,
                   owner_action=f"Pick one of them: kiripix pick {asset.id} <variant> --state {state}")
    spec = graph.spec(prop_states.SOURCE_STAGE)
    document = editing.DecisionDocument(decision=prop_states.STATE_PICK.name, data={"state": state, "variant": variant})
    entry, _ = editing.record_decision(project, asset, spec.name, document)
    return spec, entry


def import_variant(asset: Asset, file: Path, shown: str) -> tuple[str, Path, bool]:
    """Copy a PNG (or a JPEG, stored as a PNG) into `src/` as a Variant. Returns its name, its path, and whether it
    is new."""
    return _store_image(asset.dir / "src", file, shown)


def _store_image(folder: Path, file: Path, shown: str) -> tuple[str, Path, bool]:
    data, _ = read_as_png(file, shown)
    name = hash_bytes(data)[:VARIANT_NAME_LENGTH]
    path = folder / f"{name}.png"
    if path.exists():
        return name, path, False
    atomic.write_bytes(path, data)
    return name, path, True


def _pick_stage(graph: AssetGraph) -> StageSpec:
    spec = next((s for s in graph.kind.stages if any(d.name == PICK.name for d in s.decisions)), None)
    if spec is None:
        raise fail("pick.no_stage", f"a {graph.kind.name} has no Stage that takes a Pick",
                   fix=f"kiripix describe {graph.kind.name}")
    return spec


def takes_pick(graph: AssetGraph) -> bool:
    return any(d.name == PICK.name for s in graph.kind.stages for d in s.decisions)


def picked(graph: AssetGraph) -> str | None:
    """The Variant the Asset's current Pick names; None without a Pick."""
    picks = [d for d in graph.replay(_pick_stage(graph).name).current if d.name == PICK.name]
    return str(picks[-1].data["variant"]) if picks else None


def pick(project: Project, asset: Asset, variant: str) -> tuple[StageSpec, journal.JournalEntry]:
    """Record the Pick Decision on the Stage that takes it, the same entry `decide` would write."""
    spec = _pick_stage(AssetGraph(project, asset, HashCache(project.state_dir)))
    known = variants(asset)
    if variant not in known:
        position = Position(asset=asset.id, stage=spec.name)
        if not known:
            raise fail("pick.unknown_variant", f"{asset.id} has no Variants yet", position=position,
                       fix=f"kiripix import {asset.id} <file>")
        raise fail("pick.unknown_variant", f"{asset.id} has no Variant '{variant}'; its Variants are "
                   f"{', '.join(known)}", position=position,
                   owner_action=f"Pick one of them: kiripix pick {asset.id} <variant>")
    document = editing.DecisionDocument(decision=PICK.name, data={"variant": variant})
    entry, _ = editing.record_decision(project, asset, spec.name, document)
    return spec, entry


def pick_look(project: Project, asset: Asset, look: str, variant: str) -> tuple[StageSpec, journal.JournalEntry]:
    """Record a `pick` Decision on the `looks` Stage: the edit Variant of a Look, with the hash (Variant name) of the
    room's Source at this moment. The same entry `decide` would write."""
    position = Position(asset=asset.id, stage=LOOKS_STAGE)
    if asset.kind != ROOM:
        raise fail("pick.look_needs_room", f"--look is for a room; {asset.id} is a {asset.kind}",
                   owner_action="Pick a Look's edit on a room Asset.", position=position)
    _check_look_id(asset, look)
    graph = AssetGraph(project, asset, HashCache(project.state_dir))
    source = picked(graph)
    if source is None:
        raise fail("pick.look_needs_source", f"{asset.id} has no picked Source for the edit to be made on",
                   owner_action=f"Pick the room's Source first: kiripix pick {asset.id} <variant>.", position=position)
    known = look_variants(asset, look)
    if variant not in known:
        if not known:
            raise fail("pick.unknown_variant", f"Look {look} of {asset.id} has no edits yet", position=position,
                       fix=f"kiripix import {asset.id} <file> --look {look}")
        raise fail("pick.unknown_variant", f"Look {look} of {asset.id} has no edit '{variant}'; its edits are "
                   f"{', '.join(known)}", position=position,
                   owner_action=f"Pick one of them: kiripix pick {asset.id} <variant> --look {look}")
    spec = graph.spec(LOOKS_STAGE)
    document = editing.DecisionDocument(decision=PICK.name, data={"look": look, "variant": variant, "source": source})
    entry, _ = editing.record_decision(project, asset, spec.name, document)
    return spec, entry
