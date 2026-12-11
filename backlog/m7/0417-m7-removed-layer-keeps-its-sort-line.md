---
status: done
milestone: M7
agent: none
type: ticket
depends_on: []
---

# M7: a removed Layer's y-sort Marker still exports

Filed by the Owner on 2026-12-04. Spec (`describe room`, `layers` `remove`): a removed Layer's "y-sort line and
always-above flag in `place` stop counting too". They do stop counting for the scene, but not for the Markers.

## Seen

A room's seven Layers were each `remove`d and lifted again, four of them under new IDs (`table_t2` → `table_2` and so
on), and new y-sort Markers were placed for the new IDs. On `export`:

- the scene was right: each Foreground Sprite2D sat at its new line;
- `room.json`'s `markers` still listed the four old `ysort.<old id>` Markers, naming Layers that no longer exist;
- `check` reported nothing about them.

Also worth a look: `counter` was removed and lifted again under the same ID, and its `ysort.counter` Marker (placed
before the remove) still applied to the new Layer. Either that is meant (a Marker names an ID, not a lift) and the spec
should say so, or it should stop counting as the text says.

## What to do

1. `place` drops (or marks stale) a y-sort Marker whose Layer isn't in the current `layers` result; `export` writes
   only y-sort Markers of existing Layers.
2. A `check` finding, `marker.ysort_no_layer` (warning), naming the Marker and the missing Layer, with the fix: place it
   for the Layer's new ID, or let it go.
3. Settle the same-ID case above and make the spec say which it is.

## Acceptance criteria

- [x] After `remove` of a Layer, `export` writes no y-sort Marker naming it; `check` warns until it's dealt with.
- [x] Lifting a Layer again under the same ID behaves as the spec states (one line in the spec either way).
- [x] Tests over `place` and `export`.

## Result (2026-12-04)

- **`place` drops it** (`kiripix/recipes/room.py`, `_placed_markers`): `markers.json` leaves out every y-sort line whose
  `layer` the built `layers` output doesn't list, so `export` (which reads `markers.json`) writes none of them into `room.json`.
  The Decisions stay as they are; nothing is rewritten. **`place` `version` 4 → 5**, since what it writes changed: every room's
  `place` (and what follows it) rebuilds once, with no Runner call.
- **`marker.ysort_no_layer`** (warning, in `place`'s Check): one per y-sort Marker naming a removed Layer, with the Marker and the
  Layer in the message and an `owner_action`: place it for the Layer's new ID (a marker Decision of the same ID, `layer-stats`
  gives a ready line), or let it go. It goes when the Marker is placed for a Layer the room has, or the Layer is lifted again.
  "Let it go" is the new `remove` Decision on `place` (below), and its command is in the `owner_action`.
- **A `remove` Decision on `place`** (`{"id": <marker id>}`, added after review: without it the Owner's case could only trade
  `marker.ysort_no_layer` for `ysort.extra_line`, since the new IDs already have lines). It takes away every Marker of that ID
  placed before it, of any type (`_current_markers`, which every reader of Markers goes through: `markers.json`, `show`, the
  Checks); a later `marker` of the ID places it afresh and undo brings it back. A remove of an ID nothing placed is
  needs-input. For an exported Marker (the Manifest's `ids.markers` or `ids.look_markers`) `decide` and `redo` refuse it before
  recording, `export.id_frozen` (`kiripix/export/checks.py`, `frozen_marker_findings`), as for a Layer; a y-sort line is never
  in the Manifest, so it can always go. It doesn't change what `place` writes for any earlier Decision list, so no further
  `version` bump. Links keep their own Decision and aren't touched by it.
- **The Place screen** (the Owner's ask, 2026-12-04): a **Remove** button on each Marker's row (not on a Link's), one `remove`
  Decision; the Marker leaves the list (the list is `show`'s, which replays it), Ctrl+Z brings it back, and an exported
  Marker's refusal shows as its finding. `web/src/roomScreens.tsx`, `web/src/App.tsx` (`removeMarker`), `web/src/styles.css`
  (`.marker-line`); Playwright `web/e2e/marker-remove.spec.ts`.
- **The same-ID case, settled as "a Marker names an ID, not a lift"**: lifted again under the same ID, the Layer is sorted by
  its old line and flag again, as before this ticket. That keeps `place` from comparing Decisions across two Stages' journals,
  and a moved object shows in `layer-stats`' suggested line. The `remove` description (`describe room`) and spec §6.1
  (`layers` and `place`) say so. If you'd rather a re-lift start without a line, say so: it needs the order of the two Stages'
  Decisions.
- **Tests** (`tests/cli/test_layer_remove.py`, 4): after `remove`, neither `markers.json` nor `room.json` has the line, and
  `check` warns; placing the same Marker ID for `lamp_2` exports it again with no warning. Lifting again under the old ID brings
  the line back. Then the Owner's case: a new line on `lamp_2` beside the old Marker, `remove` of the old one clears the
  warning with no `ysort.extra_line`, undo brings both back; a `remove` of the exported `spawn.main` is refused with nothing
  recorded, one of `ysort.lamp` is not, and one of an unknown ID is needs-input.
- **Changed test** (`tests/cli/test_place.py`, `test_each_marker_type_keeps_its_own_fields_in_the_markers_file`): its
  `ysort.rail` line names a Layer the room never had (`ysort.unknown_layer`), so it's no longer in `markers.json`.
