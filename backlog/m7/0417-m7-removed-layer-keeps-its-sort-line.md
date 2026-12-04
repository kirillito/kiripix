---
status: todo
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

- [ ] After `remove` of a Layer, `export` writes no y-sort Marker naming it; `check` warns until it's dealt with.
- [ ] Lifting a Layer again under the same ID behaves as the spec states (one line in the spec either way).
- [ ] Tests over `place` and `export`.
