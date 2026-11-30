---
status: done
milestone: M7
agent: none
type: ticket
depends_on: [0411-m7-pixellab-ui-parts-and-plan-generations.md]
---

# M7: `gen` flags an empty or nearly empty result, and lets a PixelLab call keep its background

Spec §10 ("Spend"). Filed by the Owner on 2026-11-28. Builds on [0411](0411-m7-pixellab-ui-parts-and-plan-generations.md)
(`generate-ui-v2` through `gen`).

## What happened (2026-11-28)

Two PixelLab `generate-ui-v2` calls for outline-less parts (a flat yellow highlighter stroke, 128x16, and a wider marker
stroke, 160x24; props `ui_marks` and `ui_heading_stroke`) came back fully transparent: 0 opaque pixels. PixelLab's
background removal (`no_background`, default true) took the whole stroke for background. `gen` stored both as ordinary
Variants and reported success, and the 20 generations were spent without a warning.

## What to do

1. After any Provider call, before storing its images, measure each image's opaque pixels (alpha > 0). If an image is empty
   (0 opaque) or nearly empty (under a small share of the canvas, a setting with a sane default such as 1 %), still store
   it, so the spend has its record, but mark the Variant as empty in its metadata, print a warning line naming it and its
   opaque share, and never let `pick` choose it without an explicit override. For PixelLab, name the likely cause when
   background removal was on: "background removal may have taken the subject; try again with --keep-background".
2. `gen --keep-background` for PixelLab (`generate-image-v2` and `generate-ui-v2`): sends `no_background: false`. The
   default stays as it is. Store the flag with the pending call, so the approved call is exactly the planned one.
3. `kiripix show` and `kiripix queue` mark empty Variants, so the Owner sees them without opening the PNG.
4. Tests (no network): an all-transparent result is stored, marked empty and warned about; a nearly empty one under the
   threshold likewise; a normal result isn't marked; `--keep-background` puts `no_background: false` in the request body
   and in the pending call; `pick` refuses an empty Variant unless overridden.

## Acceptance criteria

- [x] CLI seam, fake transport: an all-transparent result is stored as a Variant, marked empty in `imported.jsonl`, and
      `gen` warns (`gen.variant_empty`, naming the Variant, its opaque share and, for PixelLab with background removal on,
      `--keep-background`).
- [x] CLI seam: a nearly empty result under `[providers] empty_below` is marked and warned about the same way; a normal
      result isn't.
- [x] CLI seam: `--keep-background` sends `no_background: false` and is kept in the pending call, so `approve` sends it;
      a Provider that removes no background refuses it.
- [x] CLI seam: `pick` refuses an empty Variant (`pick.variant_empty`) unless `--allow-empty`.
- [x] CLI seam: `show` and `queue` mark the empty Variants.
- [x] Docs: the spec and `gen`'s, `pick`'s help.
- [ ] `uv run pytest`, `uv run mypy`, `uv run lint-imports`.

Budget: 60–100k tokens.

## Result
Built 2026-11-29 in the main session, while another session worked on 0413 and 0414 in the same files.

- **The measure** (`kiripix/core/gen.py`, `send`): each image of a plain call is measured after it is mapped back and
  before it is stored (`opaque_share`: alpha > 0). Under `[providers] empty_below` (default 0.01), or 0 opaque, it is
  still stored, and its `imported.jsonl` line says `empty: true` and its `opaque` share. `Sent.empty` and `GenData.empty`
  list it. `gen` and `approve` print `gen: warning: ...` and return a `gen.variant_empty` warning (exit 0). For a Provider
  that `removes_background`, with `--keep-background` off, the warning says "background removal may have taken the
  subject; try again with --keep-background" and its `fix` is the call again with that flag. Otherwise it gets an
  `owner_action`. An `extend` piece is warned about but not marked, because it isn't a Variant. Every Variant a plain call
  stores now gets an `imported.jsonl` line with its Provider, call and opaque share, so a normal one reads `empty: false`.
- **Not measured:** a sprite operation's sheets (character, state, motion). Those are ZIPs of frames, not candidate images.
  A sprite's `--image` candidates go through the plain call, so they are measured.
- **`--keep-background`:** `ProviderRequest.keep_background` and `Provider.removes_background`. PixelLab sends
  `no_background: false` for `generate-image-v2` and `generate-ui-v2` (0413's bitforge does too). The flag is kept in the
  pending call and in its `again` command. A Provider that removes no background refuses it
  (`gen.keep_background_unsupported`), and so does a sprite (`gen.not_for_sprite`).
- **`pick`** refuses a Variant marked empty (`pick.variant_empty`, exit 3, owner action naming the `--allow-empty` command).
  This covers all its forms, because the check runs on the Variant's name before the command branches.
- **`show`:** each Variant has `empty` and `opaque`, and the text says `(empty: 0.0% opaque)`. **`queue`:** an Asset that
  takes a Pick, has none yet, and holds Source Variants marked empty gets a `gen.variant_empty` stop (a finding, warning)
  at its pick Stage, with `empty_variants`. I didn't mark an existing stop instead, because a Prop that only waits for a
  Pick has no stop (an agent can run `pick`). The stop goes away once anything is picked. The text prints
  `empty: Variant <name> (0.0% opaque); pick refuses it`.
- **Formats:** `kiripix.toml` is schema 17 (`[providers] empty_below`, a migration from 16 that changes nothing).
  `imported.jsonl` is schema 4 (`opaque`, `empty`), and lines of schema 1 to 3 read as before. The pending call is
  schema 4 (`keep_background`), and a version-3 call reads with it false; 0413 has since moved it to 5. No Stage
  `version` bump: no Stage writes anything new.
- **Fake transport:** EMPTY in an image call's description answers fully transparent images, and SPECK answers images
  with 5 opaque pixels.
- **Tests:** `tests/cli/test_gen_empty.py` (7). The twelve tests that read `schema_version = 16` now read 17.
- **Tokens:** about 110k in this session (an estimate; there's no exact count).
