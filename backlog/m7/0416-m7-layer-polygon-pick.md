---
status: done
milestone: M7
agent: none
type: ticket
depends_on: []
---

# M7: lift a Layer by polygon

Filed by the Owner on 2026-12-04, after redoing a café room's seven Layers by hand: the click and box picks took too
much of the floor and wall round tables, chairs and a counter, and nothing in the `layers` Stage takes an exact shape.

## Why

A Layer's pixels come from the segmentation Runner (`click`, `box`) and then a brush (`trim`, `add`) one pixel at a
time. The Runner decides the edges itself; there is no threshold to tune, and `grow` only widens. For objects with
clean outlines (counters, tables, door frames, wall stubs), the Owner knows the shape and wants to draw it, not
negotiate it. The `masks` Stage already has `polygon`; `layers` doesn't.

## What to do

1. A `polygon` Decision on `layers`: `{"layer": <id>, "points": [[x, y], ...], "positive": true|false}` in target
   pixels, at least three points. Positive adds every pixel inside the polygon (edges included), taken from the fit
   image with full alpha, to the Layer; negative sends them back to the Plate. It replays in order with `click`, `box`,
   `trim` and `add`, needs no Runner call to lift, and may start a new Layer as a positive click does.
2. An optional `colour_tolerance` (OKLab distance): inside the polygon, keep only pixels farther than it from a
   `background` colour sampled at a given point. That lets a rough polygon round a table leave its floor behind.
3. The Plate's fill behind the new hole follows `add`'s rule (an unpinned fill: `run --rerun`, needs-review).
4. The UI: a polygon tool on the Layers screen beside the brush (click points, close, + or −), with the same preview
   `probe segment-preview` gives.
5. `probe polygon-preview <asset> <layer> x,y x,y ...` (records nothing).

## Acceptance criteria

- [x] A positive polygon on a new Layer ID lifts exactly the pixels inside it; a negative one on an existing Layer
  returns exactly those to the Plate; `layers.recompose_mismatch` stays clean.
- [x] With `colour_tolerance`, pixels within it of the sampled background stay in the Plate.
- [x] Replay order holds with clicks, boxes and brushes; undo and redo work; a frozen Layer can still be refined.
- [x] Contract sample, REST body; README and spec (§ layers).

## Result (2026-12-04)

- **The Decision** (`kiripix/recipes/layers.py`, `polygon_decision`): `{"layer", "points", "positive"}`, at least three
  points, with optional `colour_tolerance` (0 to 1) and `background` ([x, y]); one without the other is refused at `decide`
  (`decision.invalid`). It replays in order with `click`, `box`, `trim` and `add`. A positive polygon adds every opaque pixel
  inside it (outline included, `fill_polygon`'s rule) and may start a Layer, or lift a removed one again; its hole gets an
  INPAINTER fill keyed by the polygon (`{"polygon": <layer>, "points", ...}`), as an `add`'s does. A negative one is a trim's
  equivalent: no Runner call. Needs-input: a negative polygon before anything lifted its Layer; a `background` outside the fit
  image; a positive polygon with a `plate` Decision (added after review: on that path nothing fills its hole, so the object
  would stay in the Plate as well, which is why a `box` is refused there too). A negative one trims a difference Layer.
  `min_piece` applies to a polygon's pixels as to any Layer's, after the replay (the spec says so).
- **The Op** (`kiripix/ops/masks.py`, `polygon_pick`): the polygon's pixels, less those within `tolerance` (OKLab) of the colour
  at `background`. `layers.polygon_region` adds the fit image's opacity; the Stage and the Probe both call it.
- **The Probe** `polygon-preview <asset> <layer> x,y x,y x,y [neg] [tolerance=T background=x,y]` (`kiripix/commands/probes.py`,
  `kiripix/core/layer_stats.py`, a new optional `LayerStatsHooks.polygon`): `picked` (the pixels it would move) and `after` (the
  Layer as built, with them added or taken away, and its pieces). Records nothing, takes no lock.
- **The UI**: a Polygon tool (`P`) on the Layers screen with **+ Add** / **− Take away**; corners by click, closed by clicking
  the first point or Enter, Backspace and Esc as on Masks. From the third corner the `polygon-preview` Probe's `picked` is tinted
  (a − polygon tints only what is on the Layer). `MaskTool` gained an optional `polygonPreview` gesture; the Masks screen doesn't
  use it. **Leave the background** (the Owner's choice, 2026-12-04): a tolerance field and a **Pick background** button with
  the Polygon tool; while picking, the next canvas click samples the point (recorded nothing, placed no corner), and both go
  with each polygon and its preview. A tolerance with no background picked is said under the field, and the polygon then
  takes every pixel inside.
- **No `version` bump on `layers`.** What it writes is unchanged for every Decision list that could exist before (a polygon was
  refused), and so is its `runner_calls` answer (the early return now checks "no lifting Decisions", not "no segmentations", so
  a Layer made of polygons alone still gets its fill; with a click or box present both are the same). No kept answer can be stale.
- **Tests**: `tests/cli/test_layer_polygon.py` (13, CLI seam: exact pixels, no segmentation call, colour tolerance, the refusals,
  replay with clicks and brushes plus undo and redo, a removed Layer lifted again, a frozen Layer refined, the `plate` path, the Probe, and the
  Decision and Probe over REST, with the Probe's output against its contract schema); `web/e2e/layers.spec.ts`, one flow
  (preview from the corners, Enter records one Decision, − closes on the first point), and one for the picked background
  and tolerance going with the Decision. The screen's check before a − polygon or
  a Shift-click now counts a box or polygon as a lift and a later `remove` as undoing it. README and spec §6.1 (`layers`, and the
  Probe list) updated.
