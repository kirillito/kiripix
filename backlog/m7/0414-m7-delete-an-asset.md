---
status: done
milestone: M7
agent: none
type: ticket
depends_on: []
---

# M7: `kiripix delete <asset>`

Spec §9 ("Deleting an asset"), §5 (Wearables), §10.3. Filed by the Owner on 2026-11-29, after the scratch Prop
`bitforge_probe` (ticket 0413) had to be deleted by hand: no Command deleted an Asset.

## Why

Deleting an Asset meant removing its folder by hand, which leaves its pending calls behind, and checks nothing: a body's
Wearables, a character's NPCs and the style references would name an Asset that is gone.

## What to do

1. `kiripix delete <asset>`: delete the Asset's folder and its pending Provider calls. Owner-only (§10.3): it throws the
   Asset's work, and the spend on it, away.
2. Refuse, with nothing changed, while another Asset names it (a base, a body, a chosen Wearable) or it is a style
   reference.
3. When the game has the Asset's Manifest, warn that its files stay there until `export <asset> --prune`.
4. The cost ledger keeps its lines.

## Acceptance criteria

- [x] The folder and the Asset's own pending calls go; another Asset's calls and the ledger stay; `show` then answers
  `asset.not_found`.
- [x] Without the Owner, refused (exit 3), nothing deleted.
- [x] A body with Wearables is `asset.referenced`, naming them; deleted once they are.
- [x] A style reference is `asset.style_reference` with `style-remove` as the owner action.
- [x] An exported Asset is deleted with `asset.deleted_exported` (fix `kiripix export <asset> --prune`), and the prune then
  removes its Manifest.
- [x] Contract sample, REST body; README and spec.

## Result

- **Core** (`kiripix/core/deleting.py`): `delete_asset` and `referrers`. Referrers are the Assets whose parameters name it,
  read as `serve`'s memory reads them (`named_assets`): a base, a body, a chosen Wearable. The folder leaves in one rename
  into `.kiripix/.old-<kind>-<name>-<hex>` and is removed from there. A file another program holds open is
  `asset.delete_failed` (nothing changed) when the rename can't happen, or `asset.delete_leftover` (a warning naming the
  leftover folder) when only the removal fails. The change record names the folder, so `serve` drops the Asset.
- **Command** `delete` (`kiripix/commands/project.py`), owner-only, the project lock and the Asset's lock. `exported` and
  the warning come from `kiripix.export.exported_manifest` (none when no game is set).
- **Not done**: a room's Exits that lead to a deleted room are not checked here; `place` and `export --prune`
  (`export.exit_to_pruned`) already say so.
- **No Stage `version` bump**; no data format changed.
- **Tests**: `tests/cli/test_delete.py` (6); samples in `test_contract.py` and `test_serve.py`.
