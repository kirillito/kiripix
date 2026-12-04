"""The Exporter (spec §9, ADR 0003): writes engine files from an Asset's final outputs, under the Manifest's rules.

A room's, prop's or character's `export` Stage leaves engine-free outputs in `out/export/`: a room's mapped Plate and
`room.json` with its shapes and Markers, a prop's sprite and `prop.json` with its origin and collision shapes, a
character's two atlases and `character.json` with its clips, an icon's `icon.png` and `icon.json`, a portrait's images and `portrait.json`, a sound's OGG files and `sound.json`. Only this package knows Godot. It sits above core and below the Commands; recipes know nothing of it.

The game's work is never overwritten (ADR 0003). A file is written only if the Manifest lists it and it still has the
listed hash. `force` backs up and overwrites an owned file the game changed; `adopt` backs up and takes over a file the
Manifest doesn't list. Every backup goes to `.kiripix/backups/<timestamp>/`, and an export plans every Asset and refuses
before it writes anything.
"""

import hashlib
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from kiripix.checks import Finding, Position
from kiripix.core import atomic, cancel
from kiripix.core.assets import Asset, list_assets
from kiripix.core.errors import ExitCode, KiripixError, fail
from kiripix.core.cliptable import clip_timing_findings
from kiripix.core.graph import AssetGraph, StageState
from kiripix.core.lightangle import light_angle_findings
from kiripix.core.hashing import HashCache, hash_bytes
from kiripix.core.match import matches, only_named
from kiripix.core.project import Project
from kiripix.core.project_checks import check_asset
from kiripix.export.checks import (
    EXPORTERS,
    ExitPairing,
    exit_pairings,
    exits_naming,
    frozen_findings,
    frozen_layer_findings,
    frozen_marker_findings,
    frozen_loop_findings,
    emotion_freeze_findings,
    loop_edit_findings,
    state_edit_findings,
    pairing_findings,
)
from kiripix.export.character import COLOR_FILE, NORMAL_FILE, RAMPS_FILE, ramp_rows, ramps_png, read_character
from kiripix.export.godot import (
    character_frames, character_ids, character_scene, character_texture, prop_ids, prop_scene, prop_state_files,
    canvas_file, normal_pairs, room_canvas_texture, room_ids, room_scene,
)
from kiripix.export.manifest import ExportedIds, Manifest, SoundEntry, kiripix_version, read_manifest, write_manifest
from kiripix.export.merge import apply_repairs, driver_finding, install_driver, merge_files, plan_repairs
from kiripix.export.prune import PrunePlan, PruneResult, apply_prune, exported_manifest, plan_prune, preview
from kiripix.export.icon import ICON_FILE, ICON_RECORD, read_icon
from kiripix.export.npc import exported_files as npc_file, read_npc
from kiripix.recipes.npc import NPC_FILE
from kiripix.export.portrait import PORTRAIT_FILE, emotion_ids, read_portrait
from kiripix.export.prop import SPRITE_FILE, read_prop
from kiripix.export.sound import sound_files
from kiripix.export.room import EXPORT_STAGE, PLATE_FILE, ROOM_FILE, built_dir, read_room
from kiripix.export.wearable import COLOR_FILE as WEARABLE_COLOR, DEPTH_FILE, NORMAL_FILE as WEARABLE_NORMAL, body_exported, read_wearable
from kiripix.export.target import GodotTarget, resolve_target
from kiripix.recipes.character_export import CHARACTER_FILE
from kiripix.recipes.wearable_export import WEARABLE_FILE


@dataclass(frozen=True)
class ExportOptions:
    force: bool = False  # back up and overwrite a file of the Manifest's that the game changed
    adopt: bool = False  # back up and take over a file the Manifest doesn't list
    dry_run: bool = False  # write nothing


@dataclass
class ExportResult:
    asset: str
    manifest: str
    counter: int
    written: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    would_write: list[str] = field(default_factory=list)  # a dry run's `written`
    backed_up: list[str] = field(default_factory=list)  # (would be, in a dry run)
    changed: list[str] = field(default_factory=list)  # refused: the game changed it; `--force` takes it
    unmanaged: list[str] = field(default_factory=list)  # refused: not the Manifest's; `--adopt` takes it
    findings: list[Finding] = field(default_factory=list)


@dataclass
class _Plan:
    asset: Asset
    files: dict[str, bytes]
    hashes: dict[str, str]
    record: Manifest
    manifest_res: str
    manifest_path: Path
    settled: bool
    on_disk: dict[str, str | None]
    backups: list[str]
    refusals: list[Finding]
    result: ExportResult


# The files, by `res://` path, that the same export call is about to write: the one thing a Kind's function can read beyond the
# Asset itself (a Wearable's body exported in the same `--all`). Most Kinds ignore it.
_Planned = dict[str, bytes] | None


def _room_files(graph: AssetGraph, target: GodotTarget, planned: _Planned = None) -> tuple[dict[str, bytes], ExportedIds]:
    """The files of a room's export, by `res://` path, and the IDs they carry."""
    room = read_room(graph)
    name = graph.asset.id.split(".", 1)[1]
    folder = f"{target.root}/{graph.kind.name}/{name}"
    plate = f"{folder}/{PLATE_FILE}"
    description = f"{folder}/{ROOM_FILE}"
    files = {
        f"{folder}/{name}.tscn": room_scene(room, name, plate, description).encode("utf-8"),
        plate: (built_dir(graph) / PLATE_FILE).read_bytes(),
        description: (built_dir(graph) / ROOM_FILE).read_bytes(),
    }
    for mask in room["masks"]:  # every painted Mask beside the scene (ticket 0345)
        files[f"{folder}/{mask['file']}"] = (built_dir(graph) / str(mask["file"])).read_bytes()
    for look in room["looks"]:  # each Look's own `solid`, and what it adds and clears (tickets 0131, 0316)
        for file in [look["solid"]] + [look[key]["file"] for key in ("added", "cleared") if look[key]]:
            if file:
                files[f"{folder}/{file}"] = (built_dir(graph) / str(file)).read_bytes()
    for look in room["looks"]:  # a Look's pieces, hidden in the scene
        for file in ([look["file"]] if look["file"] else []) + [piece["file"] for piece in look["pieces"]]:
            files[f"{folder}/{file}"] = (built_dir(graph) / str(file)).read_bytes()
    for loop in room["loops"]:  # a Loop's strips and its cycle's index image
        for file in ([loop["file"]] if loop["file"] else []) + [piece["file"] for piece in loop["pieces"]] + (
                [loop["index"]] if loop["index"] else []):
            files[f"{folder}/{file}"] = (built_dir(graph) / str(file)).read_bytes()
    for layer in room["layers"]:
        files[f"{folder}/{layer['file']}"] = (built_dir(graph) / str(layer["file"])).read_bytes()
        if layer.get("remainder"):  # what the Layer's Sprite2D shows when a frame Loop moves part of it
            files[f"{folder}/{layer['remainder']}"] = (built_dir(graph) / str(layer["remainder"])).read_bytes()
    for diffuse, normal in normal_pairs(room).items():  # a normal map (ticket 0342) and the CanvasTexture over it and its picture
        files[f"{folder}/{normal}"] = (built_dir(graph) / normal).read_bytes()
        files[f"{folder}/{canvas_file(normal)}"] = room_canvas_texture(
            f"{folder}/{diffuse}", f"{folder}/{normal}").encode("utf-8")
    return files, room_ids(room)


def _prop_files(graph: AssetGraph, target: GodotTarget, planned: _Planned = None) -> tuple[dict[str, bytes], ExportedIds]:
    """The files of a prop's export, by `res://` path, and the IDs they carry."""
    prop = read_prop(graph)
    name = graph.asset.id.split(".", 1)[1]
    folder = f"{target.root}/{graph.kind.name}/{name}"
    sprite = f"{folder}/{SPRITE_FILE}"
    states = {state: f"{folder}/{file}" for state, file in prop_state_files(prop).items()}
    files = {
        f"{folder}/{name}.tscn": prop_scene(prop, name, sprite, states).encode("utf-8"),
        sprite: (built_dir(graph) / SPRITE_FILE).read_bytes(),
    }
    for state, file in prop_state_files(prop).items():
        files[f"{folder}/{file}"] = (built_dir(graph) / file).read_bytes()
    return files, prop_ids(prop)


def _character_files(graph: AssetGraph, target: GodotTarget, planned: _Planned = None) -> tuple[dict[str, bytes], ExportedIds]:
    """The files of a character's export, by `res://` path, and the IDs they carry: both atlases, the CanvasTexture over
    them, the SpriteFrames over that, the scene, and `character.json` byte for byte (ticket 0289: the game reads its foot
    events and points; its `files` are names relative to it, and the atlases sit beside it in the game too)."""
    character = read_character(graph)
    name = graph.asset.id.split(".", 1)[1]
    folder = f"{target.root}/{graph.kind.name}/{name}"
    colour, normal = f"{folder}/{COLOR_FILE}", f"{folder}/{NORMAL_FILE}"
    flat = "normal" not in character["files"]  # a sprite's effect (ticket 0362) is flat: no normal atlas
    texture, frames = f"{folder}/texture.tres", f"{folder}/frames.tres"
    rows = ramp_rows(character)
    ramps = f"{folder}/{RAMPS_FILE}"
    files = {
        f"{folder}/{name}.tscn": character_scene(character, name, frames, ramps if rows else None, rows).encode("utf-8"),
        frames: character_frames(character, texture).encode("utf-8"),
        texture: character_texture(colour, None if flat else normal).encode("utf-8"),
        colour: (built_dir(graph) / COLOR_FILE).read_bytes(),
        f"{folder}/{CHARACTER_FILE}": (built_dir(graph) / CHARACTER_FILE).read_bytes(),
    }
    if not flat:
        files[normal] = (built_dir(graph) / NORMAL_FILE).read_bytes()
    if rows:
        files[ramps] = ramps_png(character, rows)
    return files, character_ids(character)


def _wearable_files(graph: AssetGraph, target: GodotTarget, planned: _Planned = None) -> tuple[dict[str, bytes], ExportedIds]:
    """The files of a Wearable's export, by `res://` path, and the IDs they carry: its three atlases, the CanvasTexture over
    colour and normal, the SpriteFrames with the body's animation names, a scene, and `wearable.json` byte for byte. Refused
    until its body is in the game with the same cell (`wearable.body_not_exported`)."""
    wearable = read_wearable(graph)
    body_exported(wearable, target, planned)
    name = graph.asset.id.split(".", 1)[1]
    folder = f"{target.root}/{graph.kind.name}/{name}"
    colour, normal, depth = f"{folder}/{WEARABLE_COLOR}", f"{folder}/{WEARABLE_NORMAL}", f"{folder}/{DEPTH_FILE}"
    texture, frames = f"{folder}/texture.tres", f"{folder}/frames.tres"
    files = {
        f"{folder}/{name}.tscn": character_scene(wearable, name, frames).encode("utf-8"),
        frames: character_frames(wearable, texture).encode("utf-8"),
        texture: character_texture(colour, normal).encode("utf-8"),
        colour: (built_dir(graph) / WEARABLE_COLOR).read_bytes(),
        normal: (built_dir(graph) / WEARABLE_NORMAL).read_bytes(),
        depth: (built_dir(graph) / DEPTH_FILE).read_bytes(),
        f"{folder}/{WEARABLE_FILE}": (built_dir(graph) / WEARABLE_FILE).read_bytes(),
    }
    return files, character_ids(wearable)


def _icon_files(graph: AssetGraph, target: GodotTarget, planned: _Planned = None) -> tuple[dict[str, bytes], ExportedIds]:
    """The files of an icon's export, by `res://` path: the texture and its record, under `icons/`, and no scene. The
    icon's ID is its Asset ID, which the Manifest's name already freezes, so no other ID is exported."""
    read_icon(graph)
    name = graph.asset.id.split(".", 1)[1]
    folder = f"{target.root}/icons"
    files = {
        f"{folder}/{name}.png": (built_dir(graph) / ICON_FILE).read_bytes(),
        f"{folder}/{name}.json": (built_dir(graph) / ICON_RECORD).read_bytes(),
    }
    return files, ExportedIds(markers=[], layers=[], masks=[])


def _portrait_files(graph: AssetGraph, target: GodotTarget, planned: _Planned = None) -> tuple[dict[str, bytes], ExportedIds]:
    """The files of a portrait set's export, by `res://` path: `<id>.png` for the neutral and each emotion, and
    `portrait.json`, under `portraits/<name>/` and with no scene. The emotion IDs are the exported IDs."""
    portrait = read_portrait(graph)
    name = graph.asset.id.split(".", 1)[1]
    folder = f"{target.root}/portraits/{name}"
    files = {f"{folder}/{PORTRAIT_FILE}": (built_dir(graph) / PORTRAIT_FILE).read_bytes()}
    for emotion in portrait["emotions"]:
        files[f"{folder}/{emotion['file']}"] = (built_dir(graph) / str(emotion["file"])).read_bytes()
    return files, ExportedIds(markers=[], layers=[], masks=[], emotions=emotion_ids(portrait))


def _npc_files(graph: AssetGraph, target: GodotTarget, planned: _Planned = None) -> tuple[dict[str, bytes], ExportedIds]:
    """The one file of an NPC's export, by `res://` path: `npc/<name>/npc.json`, with no image and no scene. Refused until its
    base and each Wearable are in the game (`npc.base_not_exported`, `npc.wearable_not_exported`). The NPC's ID is its Asset ID,
    which the Manifest's name already freezes, so no other ID is exported."""
    npc = read_npc(graph)
    name = graph.asset.id.split(".", 1)[1]
    files = {f"{target.root}/npc/{name}/{NPC_FILE}": npc_file(npc, target, graph.asset.id, planned)}
    return files, ExportedIds(markers=[], layers=[], masks=[])


def _sound_files(graph: AssetGraph, target: GodotTarget, planned: _Planned = None) -> tuple[dict[str, bytes], ExportedIds]:
    """The files of a sound's export, by `res://` path: `<name>[_<n>].ogg` for each variation, under `<[sound] folder>/<use>/`
    (outside the export root, the one exception, ADR 0016), and no scene and no JSON. The sound's `id` and `use` are frozen by
    `frozen_findings`, so no ID of `ExportedIds` is exported."""
    return sound_files(graph, target)[0], ExportedIds(markers=[], layers=[], masks=[])


def _built(graph: AssetGraph, target: GodotTarget, planned: _Planned = None) -> tuple[dict[str, bytes], ExportedIds, SoundEntry | None]:
    """What an Asset's export is: its files, its IDs, and a sound's Manifest block (None for any other Kind)."""
    if graph.asset.kind == "sound":
        files, entry = sound_files(graph, target)
        return files, ExportedIds(markers=[], layers=[], masks=[]), entry
    files, ids = _FILES_BY_KIND[graph.asset.kind](graph, target, planned)
    return files, ids, None


_FILES_BY_KIND: dict[str, Callable[[AssetGraph, GodotTarget, _Planned], tuple[dict[str, bytes], ExportedIds]]] = {
    "room": _room_files, "prop": _prop_files, "character": _character_files, "sprite": _character_files,
    "icon": _icon_files, "wearable": _wearable_files,
    "portrait": _portrait_files, "npc": _npc_files, "sound": _sound_files}  # a sprite is exported as a character, under sprite/


# A Kind that is exported after the others of the same call, because it reads what they plan (a Wearable after its body).
_EXPORT_RANK = {"wearable": 1, "npc": 2}  # an NPC last: it reads its base's and its Wearables' too


_NOT_YET = frozenset({"wearable.body_not_exported", "npc.base_not_exported", "npc.wearable_not_exported"})
_NOT_AVAILABLE ="a {} can't be exported yet; only rooms, props, characters, sprites, icons, Wearables, portraits, NPCs and sounds can"


def _hashes(files: dict[str, bytes]) -> dict[str, str]:
    return {res: hash_bytes(content) for res, content in files.items()}


def _refuse_unless_ready(project: Project, asset: Asset, cache: HashCache) -> AssetGraph:
    """The Asset's graph, once it is known to be fully built and to pass its Checks (spec, principle 7)."""
    graph = AssetGraph(project, asset, cache)
    for state in graph.states():
        if state.status != "done":
            why = f" ({state.reason})" if state.reason else ""
            raise fail("export.not_ready", f"{asset.id} {state.stage} is {state.status}{why}", fix=f"kiripix next {asset.id}",
                       position=Position(asset=asset.id, stage=state.stage),
                       exit_code=ExitCode.NEEDS_OWNER if state.status in ("needs-input", "needs-review") else ExitCode.ERROR)
    errors = [finding for finding in check_asset(project, asset, cache)[1] if finding.severity == "error"]
    if errors:
        raise KiripixError(errors, ExitCode.CHECK_FAILED)
    return graph


def _file_hash(path: Path) -> str | None:
    try:
        return hash_bytes(path.read_bytes())
    except FileNotFoundError:
        return None


def _conflict(res: str, current: str | None, wanted: str, manifest: Manifest | None, asset: str) -> Finding | None:
    """Why a file already there can't be overwritten, or None. The Manifest must list it (ADR 0003), with its hash, or as
    what a stopped export was writing or replacing. Overwriting the game's edits is the Owner's call, so each finding is
    an `owner_action` naming the flag."""
    if current is None:
        return None
    recorded = manifest.files.get(res) if manifest is not None else None
    if recorded is None:
        return Finding(code="export.file_unmanaged", message=f"{res} is already there, and the Manifest doesn't list it",
                       position=Position(asset=asset, file=res),
                       owner_action=f"To take it over, run: kiripix export {asset} --adopt. The file is backed up to "
                                    f".kiripix/backups/ first. Otherwise move it out of the way.")
    replacing = manifest.replacing if manifest is not None and manifest.replacing else {}
    if current in (recorded, wanted, replacing.get(res)):
        return None
    return Finding(code="export.file_changed", message=f"{res} was changed since Kiripix exported it",
                   position=Position(asset=asset, file=res),
                   owner_action=f"To overwrite your changes, run: kiripix export {asset} --force. The file is backed up "
                                f"to .kiripix/backups/ first. Otherwise move what you need into a scene of the game that "
                                f"instances {res}.")


def _plan(project: Project, asset: Asset, cache: HashCache, target: GodotTarget, options: ExportOptions,
          planned: dict[str, bytes] | None = None) -> _Plan:
    """What exporting the Asset would do, or the refusal why not. Writes nothing. `planned` is every file the other Assets of
    the same call will write, which a Wearable's body can be among."""
    if asset.kind not in _FILES_BY_KIND:
        raise fail("export.not_available", _NOT_AVAILABLE.format(asset.kind), fix="kiripix describe project")
    frozen = frozen_findings(project, asset, cache)
    if frozen:
        raise KiripixError(frozen, ExitCode.CHECK_FAILED)
    graph = _refuse_unless_ready(project, asset, cache)
    files, ids, sound = _built(graph, target, planned)
    hashes = _hashes(files)
    manifest_res = target.manifest(asset.id)
    manifest_path = target.path(manifest_res)
    manifest = read_manifest(manifest_path, manifest_res)
    on_disk = {res: _file_hash(target.path(res)) for res in files}
    refusals: list[Finding] = []
    backups: list[str] = []
    changed: list[str] = []
    unmanaged: list[str] = []
    for res in files:
        found = _conflict(res, on_disk[res], hashes[res], manifest, asset.id)
        if found is None:
            continue
        taken = options.adopt if found.code == "export.file_unmanaged" else options.force
        if not taken:
            refusals.append(found)
            (unmanaged if found.code == "export.file_unmanaged" else changed).append(res)
        elif on_disk[res] != hashes[res]:
            backups.append(res)
    # a correction of a sound's Provenance changes only its block, which is a change the game's credits show: it counts
    same_files = manifest is not None and manifest.files == hashes and manifest.sound == sound
    counter = (manifest.counter if manifest is not None else 0) + (0 if same_files else 1)
    record = Manifest(kiripix_version=kiripix_version(), asset=asset.id, exported=True, counter=counter, ids=ids,
                      files=hashes, sound=sound)
    settled = (manifest is not None and same_files and manifest.ids == ids and not manifest.replacing
               and not manifest.migrated)
    result = ExportResult(asset.id, manifest_res, counter, changed=changed, unmanaged=unmanaged)
    result.unchanged = [res for res in files if on_disk[res] == hashes[res]]
    if options.dry_run:
        pending = [res for res in files if on_disk[res] != hashes[res] and res not in changed + unmanaged]
        result.would_write, result.backed_up = pending + ([] if settled else [manifest_res]), backups
    return _Plan(asset, files, hashes, record, manifest_res, manifest_path, settled, on_disk, backups, refusals, result)


def _backup_folder(project: Project) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    root = project.state_dir / "backups"
    folder = root / stamp
    number = 1
    while folder.exists():
        number += 1
        folder = root / f"{stamp}-{number}"
    return folder


def _apply(plan: _Plan, target: GodotTarget, backup: Path) -> None:
    """Back up what is taken over, then write. The Manifest goes first, listing the new hashes and what they replace, and
    again once the files are written; so a stop at any point leaves only files a second run accepts as its own."""
    for res in plan.backups:
        cancel.check()
        atomic.write_bytes(backup / (target.folder.resolve().name or "godot") / res.removeprefix("res://"),
                           target.path(res).read_bytes())
    written = [res for res in plan.files if plan.on_disk[res] != plan.hashes[res]]
    if not plan.settled and written:
        replaced = {res: before for res in written if (before := plan.on_disk[res]) is not None}
        write_manifest(plan.manifest_path, plan.record.model_copy(update={"replacing": replaced}))
    for res in written:
        cancel.check()
        atomic.write_bytes(target.path(res), plan.files[res])
    if not plan.settled:
        write_manifest(plan.manifest_path, plan.record)
    plan.result.written, plan.result.backed_up = written, plan.backups


@dataclass
class ExportRun:
    results: list[ExportResult]
    pruned: list[PruneResult]
    findings: list[Finding]


def prune_assets(project: Project, only: str | None, options: ExportOptions) -> ExportRun:
    """Prune every deleted Asset's files and Manifest, or just `only`'s (which must not exist). Exports nothing. The caller
    holds the project lock. Planned in full before anything is removed: one changed file refuses them all."""
    target = resolve_target(project)
    return _commit(project, target, [], plan_prune(project, target, only, options.force), options, [])


def _commit(project: Project, target: GodotTarget, plans: list[_Plan], prunes: list[PrunePlan], options: ExportOptions,
            warnings: list[Finding]) -> ExportRun:
    """Apply what was planned, or in a dry run only say what would be done. Exports first, then prunes."""
    findings = list(warnings)
    if prunes:
        every = list_assets(project)[0]
        findings.extend(exits_naming(project, every, {doomed.asset for doomed in prunes}))
    refusals = [finding for plan in plans for finding in plan.refusals]
    refusals += [finding for doomed in prunes for finding in doomed.refusals]
    if options.dry_run:
        # a refusal is only a warning in a dry run: it stops nothing, and says what the real export would need
        findings.extend(f.model_copy(update={"severity": "warning"}) for f in refusals)
        for doomed in prunes:
            preview(doomed)
    else:
        if refusals:
            raise KiripixError(refusals, ExitCode.NEEDS_OWNER)
        backup = _backup_folder(project)
        for plan in plans:
            _apply(plan, target, backup)
        for prune in prunes:
            apply_prune(prune, target, backup)
    return ExportRun([plan.result for plan in plans], [doomed.result for doomed in prunes], findings)


def export_assets(project: Project, assets: list[Asset] | None, cache: HashCache, options: ExportOptions,
                  prune: bool = False, match: str | None = None) -> ExportRun:
    """Export `assets`, or every Asset with an exporter when None (`--all`). The caller holds the project and Asset locks.

    Every Asset is planned before any file is written: one refusal (an Asset not built, a frozen ID, a file the game
    owns) stops them all with nothing changed. With `--all`, Exit pairing must hold or nothing is exported; for one
    Asset it is only a warning. With `prune` (only with `--all`) the deleted Assets' files are planned too, and removed
    after the exports are written. With `match` (a glob, with `assets` None; ticket 0327) the `--all` rules hold for the
    matching Assets: Exit pairing and the clip table are checked across the Project, and only what names a matched Asset
    refuses; `prune` removes only the deleted Assets that match. Returns the results and the findings of the call."""
    for asset in assets or []:
        if asset.kind not in _FILES_BY_KIND:
            raise fail("export.not_available", _NOT_AVAILABLE.format(asset.kind), fix="kiripix describe project")
    target = resolve_target(project)
    prunes = plan_prune(project, target, None, options.force, match) if prune else []
    every, broken = list_assets(project)
    if broken and assets is None:
        raise KiripixError(broken)
    warnings: list[Finding] = []
    if (missing := driver_finding(target)) is not None:
        warnings.append(missing)
    if assets is None:
        assets = [asset for asset in every if asset.kind in EXPORTERS]
        errors = pairing_findings(project, every)
        timing = clip_timing_findings(project, every, cache)  # the Project's clip table (ticket 0239)
        light = light_angle_findings(project, every, cache)  # one key light for every character (ticket 0361)
        if match is not None:
            named = {asset.id for asset in every if matches(asset.id, match)}
            assets = [asset for asset in assets if asset.id in named]
            errors, timing = only_named(errors, named), only_named(timing, named)
            light = only_named(light, named)
        errors += [f for f in timing if f.severity == "error"]
        warnings += [f for f in timing if f.severity != "error"] + light
        if errors:
            raise KiripixError(errors, ExitCode.CHECK_FAILED)
    else:
        warnings += pairing_findings(project, every, only=assets[0].id, severity="warning") if len(assets) == 1 else []
    plans: list[_Plan] = []
    refused: list[Finding] = []
    code = ExitCode.ERROR
    planned: dict[str, bytes] = {}
    for asset in sorted(assets, key=lambda a: _EXPORT_RANK.get(a.kind, 0)):  # a Wearable after its body, which may be in this call
        cancel.check()
        try:
            plans.append(_plan(project, asset, cache, target, options, planned))
            planned.update(plans[-1].files)
        except KiripixError as error:
            refused.extend(error.findings)
            code = max(code, error.exit_code)
    if refused:
        raise KiripixError(refused, code)
    return _commit(project, target, plans, prunes, options, warnings)


def export_pending(project: Project, asset: Asset, cache: HashCache) -> bool:
    """Whether a fully built Asset has something the game doesn't have yet. A target that can't be used counts as yes:
    `export` then says why."""
    if asset.kind not in _FILES_BY_KIND:
        return False
    try:
        target = resolve_target(project)
        manifest_res = target.manifest(asset.id)
        manifest = read_manifest(target.path(manifest_res), manifest_res)
    except KiripixError:
        return True
    if manifest is None:
        return True
    try:
        files, _, sound = _built(AssetGraph(project, asset, cache), target, None)
    except KiripixError as error:
        if all(f.code in _NOT_YET for f in error.findings):
            return True  # a Wearable whose body, or an NPC whose base or Wearable, is not in the game yet: `export` says why
        raise  # anything else (a broken built record) is an error, not "pending"
    return manifest.files != _hashes(files) or manifest.sound != sound or bool(manifest.replacing)


def export_stamp(project: Project) -> str:
    """What the game holds that `export_command` answers from, as one string: the files under the export root by name,
    time and size, or why the game can't be used. `core.changes` doesn't record writes outside the Project, so `serve` asks
    this on every call and works an Asset's `export_command` out again when it changed (ticket 0373)."""
    try:
        target = resolve_target(project)
    except KiripixError as error:
        return "target:" + ",".join(f.code for f in error.findings)
    digest = hashlib.blake2b(digest_size=16)
    pending = [str(target.path(target.root)), str(target.path(target.sound_folder))]  # the sounds' folder is outside the root
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in sorted(entries, key=lambda e: e.name):
                    if entry.is_dir():
                        pending.append(entry.path)
                    else:
                        found = entry.stat()
                        digest.update(f"{entry.path}|{found.st_mtime_ns}|{found.st_size};".encode())
        except OSError:
            continue
    return digest.hexdigest()


def export_command(project: Project, asset: Asset, cache: HashCache, states: list[StageState] | None = None) -> str | None:
    """The Command that brings the game up to date, once every Stage is done and it is behind; else None. A `done` export
    Stage only means its outputs are built: this is what tells that from being in the game. Derived, never stored. A caller
    that has just worked out the Asset's `states` passes them, since that is most of the cost of a refresh."""
    if asset.kind not in _FILES_BY_KIND:
        return None
    command = f"kiripix export {asset.id}"
    try:
        built = all(state.status == "done" for state in states or AssetGraph(project, asset, cache).states())
        return command if built and export_pending(project, asset, cache) else None
    except KiripixError:
        return command  # `export` says what's wrong


__all__ = ["EXPORT_STAGE", "EXPORTERS", "ExportOptions", "ExportResult", "ExportRun", "PruneResult", "export_assets",
           "export_command", "export_stamp", "ExitPairing", "exit_pairings", "export_pending", "frozen_findings", "frozen_layer_findings", "frozen_marker_findings", "frozen_loop_findings", "loop_edit_findings", "state_edit_findings", "emotion_freeze_findings", "install_driver", "merge_files", "pairing_findings",
           "apply_repairs", "exported_manifest", "plan_repairs", "prune_assets", "resolve_target"]
