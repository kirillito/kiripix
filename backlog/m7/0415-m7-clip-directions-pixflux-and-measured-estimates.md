---
status: done
milestone: M7
agent: none
type: ticket
depends_on: [0413-m7-pixellab-bitforge-and-the-image-estimate.md]
---

# M7: a sprite clip in fewer directions, PixelLab's pixflux from an init image, and the state and rig estimates measured

Spec §6.4 and §10 ("Spend"). Filed by the Owner on 2026-11-29, from the game's 0266 PixelLab pass.

## Why

- A battle-only clip made in the game's four grid facings (e, s, w, n) couldn't export from an 8-direction sprite without
  paying for four diagonals nobody sees: sprite.raccoon's `climb` (sheet `9fb70254ebc1eb57`, east/north/south/west, 8 frames
  each) failed `kiripix run sprite.raccoon` for ne, nw, se, sw.
- Image-to-image from our own art (a crop of a painted room, the prompt the change) needs PixelLab's pixflux and its
  `init_image`; an init image of the wrong size must be refused before sending, not by PixelLab.
- The ledger (2026-11-29, sprite.raccoon) charged a 32 px `--state` 10 generations (estimated 4.34) and a `--motion rig` 4 a
  direction (estimated 5.09 for four, charged 16).

The Owner's follow-up dropped bitforge's reference padding (its style image copies the object and ignores the prompt, so it
won't be used for style-matched art): bitforge stays as it was, and an init image is never padded.

## What to do

1. A `clip` Decision's `directions`; `gen --clip ... --directions` records it on the clip it makes; `frames` to `export`
   expect only those; never mirror.
2. pixflux's `init_image` must be exactly the canvas (or the canvas is its own size without `--size`); a mismatch is
   `provider.reference_size` naming both sizes. No padding.
3. `gen --model pixflux` with `--init <png> [--init-strength N]`, `--text-guidance N`, the palette as `color_image`,
   `no_background` unless `--keep-background`, `seed`; its size rule; `-n N` is N requests; 1 generation an image.
4. The state and rig estimates set to the ledger's charges.

## Acceptance criteria

- [x] `decide <sprite> frames` with `{"decision": "clip", "data": {"name": "climb", "directions": ["e","s","w","n"]}}` lets
  an 8-direction sprite with a four-direction `climb` run to the end with no error, and its export has `climb_s/w/n/e` only.
- [x] `gen --clip <name> --directions e,s` records the directions on the clip (merged into its latest `clip` Decision); with
  every direction of the sprite nothing is recorded.
- [x] `frames.direction_missing` and `sheet.frame_count` check a clip against its own directions; frames in directions it
  doesn't name are left out.
- [x] `gen --model pixflux` sends the body above; an init image of another size than the canvas is `provider.reference_size`.
- [x] Sizes outside pixflux's rule are `provider.size_unsupported`; background removal past 200x200 is
  `provider.background_unsupported` with the fix `--keep-background`.
- [x] State and rig estimates are the measured charges; the charge still counts once known.
- [x] README, `gen --help` and the spec name them.

## Result

- **Clip directions** (`kiripix/recipes/sprite_frames.py`): the `clip` Decision takes `directions` (DIRECTIONS, at least
  one, unique). `frames` writes the clip's entry with `wanted` (the named directions the sprite asks for, in the compass
  order), leaves the clip's frames in the other directions out (counted in the "left out" note), and notes a named
  direction the sprite doesn't ask for. `frames.direction_missing` checks `wanted` when there is one. `fit` copies `wanted`
  into `render.json`; `palette` and `finish` carry it; `sheet`'s `sheet.frame_count` (`check_frame_count`'s new `own`) uses
  it. `export` was already per direction present, so it writes no `<clip>_<dir>` for the others. A clip with no
  `directions` writes the same bytes as before, so **no Stage `version` bump**: only a new Decision changes an input hash.
  The sprite has no `clips` Stage: the Decision is on `frames`.
- **gen** (`kiripix/core/gen_sprite.py`, `_record_clip_directions`): after a motion call stores its sheet, a `--directions`
  narrower than the sprite's records a `clip` Decision on `frames` (the clip's latest Decision kept whole, `directions` set).
- **pixflux** (`kiripix/providers/pixellab.py`): model `pixflux`, endpoint `create-image-pixflux` (synchronous; the
  `-background` variant isn't used), sent by bitforge's loop (`_one_a_request`). `pixflux_refusal` and `pixflux_fit` hold
  the size rule; `background_refusal` refuses background removal past 40000 px of area (I chose the refusal over keying
  out: `--keep-background` gives the flat colour, which `fit`'s chroma can key). `init_image_strength` and
  `text_guidance_scale` are sent only when given (the API's defaults are 300 and 8). The outline, shading, detail, view and
  direction hints aren't wired.
- **Provider base**: `ProviderRequest.init_image`, `init_strength`, `text_guidance`; `takes_init`, `init_strengths`,
  `text_guidances`, `takes_references`, `background_refusal`.
- **Core** (`kiripix/core/gen.py`): `--init` is an input of role `init`, sent as `init_image`, never placed, padded or
  scaled; `_init_size` makes the canvas the init image's own size or refuses (`provider.reference_size`).
  `gen.init_unsupported`, `gen.text_guidance_unsupported`, `gen.reference_unsupported`, `provider.background_unsupported`.
  **Pending call `schema_version` 6** (`init_strength`, `text_guidance`, role `init`); a version-5 call reads as having none.
- **Estimates**: `STATE_GENERATIONS` 10, 15, 20, 27 by canvas edge (10 measured at 32 px; the larger the old guesses scaled
  by 10 / 4.34), `RIG_USD` 1 generation, `ANIMATE_USD` 3 generations a direction (measured at 8 frames; 15 frames at least
  that). `PIXFLUX_GENERATIONS` 1 (PixelLab's help). The ledger still records PixelLab's charge, not these.
- **Tests**: `tests/cli/test_pixellab_pixflux.py` (8), `tests/cli/test_sprite_clip_directions.py` (6); `test_gen_sprite.py`'s
  rig test (estimate 8 generations, and `walk` now wants only s, e) and a new state estimate test; `test_serve.py`'s
  `gen --init` as a multipart part; `test_gen_skeleton.py`'s estimate (animate-with-skeleton-v3 at 3 generations a
  direction); pending-call version 6 in the bitforge and UI tests; `kiripix/commands/index.py` regenerated. The fake transport
  answers pixflux synchronously, refuses unknown keys, bad sizes and an init image off the canvas, and echoes the init image.
- **Not measured**: no real pixflux call was made; `PIXFLUX_GENERATIONS` is PixelLab's stated price until one is.
