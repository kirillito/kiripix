"""Deleting an Asset (ticket 0414, spec §9 "Deleting an asset"): its folder goes, with its pending calls. What it exported
stays in the game until `export --prune`; the Command says so, since core can't read the game's Manifests.

Refused, with nothing changed, while another Asset names it (a base, a body, a chosen Wearable: whatever its parameters
name, as `serve`'s memory reads them) or while it is a style reference. The cost ledger keeps its lines: it is the record
of what was spent, never rewritten.

The folder leaves in one rename, into `.kiripix/`, and is removed from there: a crash or a file another program holds
open leaves a leftover under `.kiripix/`, never half an Asset under `assets/`.
"""

import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from kiripix.checks import Finding, Position
from kiripix.core import cancel, changes, gen
from kiripix.core.assets import ASSET_FILE, Asset, asset_dir, list_assets, parse_asset_id
from kiripix.core.errors import fail
from kiripix.core.memory import named_assets
from kiripix.core.project import Project


@dataclass
class Deleted:
    asset: str
    folder: str
    files: int
    rejected_calls: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)


def referrers(project: Project, asset_id: str, assets: list[Asset] | None = None) -> list[str]:
    """The IDs of the other Assets whose parameters name `asset_id`, sorted."""
    every = list_assets(project)[0] if assets is None else assets
    return sorted(a.id for a in every if a.id != asset_id and asset_id in named_assets(a))


def delete_asset(project: Project, asset_id: str) -> Deleted:
    """Delete the Asset's folder and its pending calls. The caller holds the project lock and the Asset's lock."""
    kind, name = parse_asset_id(asset_id)
    folder = asset_dir(project, kind, name)
    if not (folder / ASSET_FILE).is_file():
        raise fail("asset.not_found", f"no Asset '{asset_id}' in this Project", fix="kiripix status")
    naming = referrers(project, asset_id)
    if naming:
        raise fail("asset.referenced", f"{asset_id} can't be deleted: {', '.join(naming)} "
                   f"{'names' if len(naming) == 1 else 'name'} it (a base, a body or a Wearable)",
                   owner_action=f"Delete {', '.join(naming)} first, or set the parameter that names {asset_id} to another "
                                "Asset, then delete it.",
                   position=Position(asset=asset_id))
    if asset_id in project.settings.style.references:
        raise fail("asset.style_reference", f"{asset_id} is a style reference, so `check` measures other Assets against it",
                   owner_action=f"Run kiripix style-remove {asset_id}, then delete it.", position=Position(asset=asset_id))
    files = sum(1 for p in folder.rglob("*") if p.is_file())
    leaving = project.state_dir / f".old-{kind}-{name}-{uuid.uuid4().hex[:8]}"
    _move(folder, leaving, asset_id)
    changes.record(folder)
    rejected = []
    for call in gen.list_pending(project):
        if call.asset == asset_id:
            gen.remove_pending(project, call.id)
            rejected.append(call.id)
    shutil.rmtree(leaving, ignore_errors=True)
    findings = []
    if leaving.exists():
        findings.append(Finding(
            code="asset.delete_leftover", severity="warning",
            message=f"{asset_id} is gone from assets/, but some of its files were held open, so they are left in "
                    f"{project.relative(leaving)}",
            owner_action=f"Close the program holding them, then delete the folder {project.relative(leaving)}."))
    return Deleted(asset_id, project.relative(folder), files, rejected, findings)


def _move(folder: Path, target: Path, asset_id: str) -> None:
    project_state = target.parent
    project_state.mkdir(parents=True, exist_ok=True)
    for attempt in range(20):
        try:
            folder.rename(target)
            return
        except PermissionError:
            if attempt == 19:
                raise fail("asset.delete_failed", f"{asset_id} can't be deleted: another program holds a file in its folder "
                           "open (nothing was deleted)",
                           owner_action="Close the program that has the Asset's files open (an image viewer, an editor, "
                                        "`kiripix serve` running a Stage), then delete it again.",
                           position=Position(asset=asset_id)) from None
            cancel.sleep(0.05)
