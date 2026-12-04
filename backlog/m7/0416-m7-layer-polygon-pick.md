---
status: todo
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

- [ ] A positive polygon on a new Layer ID lifts exactly the pixels inside it; a negative one on an existing Layer
  returns exactly those to the Plate; `layers.recompose_mismatch` stays clean.
- [ ] With `colour_tolerance`, pixels within it of the sampled background stay in the Plate.
- [ ] Replay order holds with clicks, boxes and brushes; undo and redo work; a frozen Layer can still be refined.
- [ ] Contract sample, REST body; README and spec (§ layers).
