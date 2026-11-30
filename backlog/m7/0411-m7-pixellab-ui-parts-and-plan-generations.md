---
status: in-progress
milestone: M7
agent: none
type: ticket
depends_on: [../m6/0387-m6-pixellab-provider-jobs-and-operations.md]
---

# M7: PixelLab's `generate-ui-v2` through `gen`, and PixelLab spend counted as plan generations

Spec §8 and §10 ("Spend"). Filed by the Owner on 2026-11-28, the day they subscribed to PixelLab's yearly plan (2,000
generations a month). A game's UI kit needs UI parts (panels, frames, buttons, bars) in an exact palette, and `gen` only sends
`generate-image-v2` today. Builds on [0387](../m6/0387-m6-pixellab-provider-jobs-and-operations.md) (the Provider) and
[0386](../m6/0386-m6-pixellab-provider.md) (its Decisions).

## The endpoint

PixelLab's OpenAPI (`https://api.pixellab.ai/v2/openapi.json`, read 2026-11-28), `POST /generate-ui-v2` ("Generate UI (Pro)"):

- A background job (202, `background_job_id`), polled like the other endpoints; the images in the job's `last_response`.
- Body (`GenerateUIV2Request`, no extra keys): `description` (required, 1 to 2000 characters), `image_size {width, height}` (16
  up to the aspect max: 512x512 square, 688x384 16:9; the schema's hard limits are width 792, height 688), `seed` (int >= 0),
  `no_background` (default true), `concept_image {image: Base64Image, size: {width, height}}` (an image to guide the design),
  `color_palette` (a text hint, at most 200 characters), `target_palette {colors: [hex...] (2 to 256), name, max_colors (2 to
  64), smart}` (with `colors`, every pixel of every image is one of them).
- `generate-image-v2` takes `seed` and `target_palette` too (same schema).
- Cost, in generations, by canvas: up to 256x256: 10; up to 341x341: 15; up to 512x512: 25. A non-square size is priced at its
  own aspect: 16:9 344x192 | 458x256 | 688x384, 4:3 300x224 | 400x298 | 600x448, 3:2 316x212 | 421x282 | 632x424 (portrait
  ratios transpose them). The job's `usage` is the real charge.

## What to do

1. `gen <prop> --provider pixellab --model generate-ui-v2`: the prompt goes to `description`, the size (`--size WxH`) to
   `image_size`, `--reference` to `concept_image`, `--seed` to `seed`. A new option gives `target_palette`: a list of hex
   colours, or a file of them (one per line, or a `.hex`/`.gpl` palette), plus an optional max colours. Sizes over the aspect
   max are refused with a message that names the allowed pairs.
2. Estimates: `generate-ui-v2` is estimated in generations from the table above; the other PixelLab models keep their
   current estimates.
3. The plan: PixelLab calls are counted against a monthly generations allowance (a setting) instead of the USD budget, and
   `kiripix` shows the month's generations used beside the USD spend.
4. Tests for the body, the size refusal, the palette option and the estimate, with no network calls, as the existing
   Provider tests. Docs: the Provider's docstring and wherever `gen`'s models are listed.
5. Proof: one real call through the normal queue and approval: a 256x256 "pixel art notebook-paper panel with a spiral
   binding on the left, cream paper, navy outline" with a 4-colour target palette (#f8e0c4, #e8d8c8, #303058, #404070).
   Report the generations it charged and the image's path.

## Owner decisions (2026-11-28)

- **`budget_usd_month` now covers OpenAI only** (and any other Provider paid in USD). PixelLab calls on the plan count only
  against the generations allowance; their ledger lines keep a USD value, at the dated rate, for the record.
- **The allowance counts from the plan's start, 2026-11-28.** PixelLab's ledger lines before it were paid from prepaid
  credits: they stay in the month's USD spend and use none of the allowance.

## Acceptance criteria

- [x] CLI seam, fake transport: `gen --model generate-ui-v2` sends `description`, `image_size`, `no_background`, `seed`,
      `concept_image` (from `--reference`) and `target_palette` (from a list, a `.hex` file and a `.gpl` file, with
      `max_colors`); the candidates are Variants and the ledger line has the generations charged.
- [x] CLI seam: a size over the aspect max is refused before anything is sent, naming the allowed pairs; a bad palette
      (not hex, too few colours, max colours out of range) is refused the same way.
- [x] CLI seam: the estimate in generations by canvas and aspect (10 / 15 / 25 at the table's edges, a 16:9 size).
- [x] CLI seam: with the plan set, a PixelLab call is refused past the month's generations, not the USD budget; the USD
      budget leaves out PixelLab's plan lines; lines before the plan's start count in USD; `cost` shows the generations used
      beside the USD.
- [x] Docs: the Provider's docstring, `gen`'s summary and the spec say so.
- [x] One real call, its generations and image path in the Result.
- [ ] `uv run pytest` (the touched files pass; the full suite was stopped twice by the Owner, not yet run), `uv run mypy`, `uv run lint-imports`.

Budget: 120–200k tokens.

## Result
Built 2026-11-28 in the main session; the full suite is still to run (the touched tests, `mypy` and `lint-imports` pass).

- **Provider** (`kiripix/providers/pixellab.py`, prices dated 2026-11-28): `models` is `generate-image-v2` (default) and
  `generate-ui-v2`. The UI call sends `description`, `image_size`, `no_background`, `seed`, `concept_image` (the first
  `--reference`, up to 792 px) and `target_palette`; both models take `seed` and `target_palette`. `UI_TIERS` holds the
  size table; a size is priced at the aspect nearest its own (10 / 15 / 25 generations), its USD at $0.0173 a generation.
  `fit_size` brings a size core chose (a Prop's 1024 square) down to its aspect's cheapest tier, 256x256.
- **Provider base:** `models`, `takes_seed`, `takes_palette`, `usd_per_generation`, `estimate_generations`,
  `generations_for_usd`, `size_refusal`, `palette_refusal`; `ProviderRequest` gains `seed`, `palette`, `palette_name`,
  `max_colours`.
- **`gen`** gains `--model`, `--size` (refused when the model can't take it: `provider.size_unsupported`, naming the
  largest size at each aspect, its fix the cheapest tier), `--seed`, `--target-palette` (colours, or a `.gpl`/`.hex`/text
  file; a `.gpl`'s `Name:` or the file's stem is the palette's name) and `--max-colours`. Refusals: `provider.model_unknown`,
  `gen.seed_unsupported`, `gen.palette_unsupported`, `gen.palette_invalid`, `gen.not_for_sprite` (a sprite's calls choose
  their own). The `again` command quotes a value holding `#`.
- **The plan:** `[providers] pixellab_generations_month` and `pixellab_plan_since` (`kiripix.toml` schema 16, a no-op
  migration from 15). A PixelLab call from the plan's start is capped in generations (`cost.generations_exceeded`), an
  operation's USD estimate converted at the dated rate. A ledger line counts in generations when it is a plan call charged
  (or, cancelled, estimated) in generations; every other line counts in USD (no ledger format change). The pending call is
  schema 3 (`estimated_generations`, `remaining_generations`, `generations_month`, `seed`, `palette`, `palette_name`,
  `max_colours`; versions 1 and 2 read with their defaults). `gen`, `approve --list` and `cost` show the generations used
  and left beside the USD.
- **Seen in the art Project on 2026-11-28, before this ticket:** after the plan began, one `generate-image-v2` call was
  charged 10 generations and five calls (`generate-image-v2`, `animate-with-text-v3`) were charged in USD. A line charged
  in USD stays in the USD spend, so such calls still count against `budget_usd_month`.
- **The real call** (the art Project, `prop.ui_notebook_panel`, call `01M8JDCW6BYTRXGN21HWNBZ8WM`, approved by the
  Owner): 256x256, the 4-colour palette; **charged 10 generations** (as estimated; $0.173 at the dated rate, outside the
  USD spend). Image: `urban-mystery-club-art/assets/prop/ui_notebook_panel/src/34685ba35ef1f9ed.png`: every opaque pixel is
  one of the four colours, the background transparent. The month: 20 of 2000 generations used.
- The art Project's `kiripix.toml` gained the two plan settings (2000, 2026-11-28), and its `budget_usd_month` comment
  now says OpenAI only.
- Tests: `tests/cli/test_pixellab_ui.py` (11, passing); `test_pixellab.py` takes the new prices date; eleven tests that read
  `schema_version = 15` now read 16.
- Tokens: about 150k in this session (an estimate; there's no exact count).
- Not done: the PixelLab MCP the Owner added on 2026-11-28 calls PixelLab outside Kiripix. Its calls skip `approve`, the
  ledger and the allowance check, so `cost` undercounts the plan by whatever it spends.
