---
status: done
milestone: M7
agent: none
type: ticket
depends_on: [0411-m7-pixellab-ui-parts-and-plan-generations.md, 0412-m7-gen-flags-empty-results-and-keeps-the-background.md]
---

# M7: PixelLab's bitforge as a plain-call model, and generate-image-v2 estimated at what it's charged

Spec §10 ("Spend"). Filed by the Owner on 2026-11-29. Builds on [0411](0411-m7-pixellab-ui-parts-and-plan-generations.md)
(`gen --model`, plan generations) and [0412](0412-m7-gen-flags-empty-results-and-keeps-the-background.md)
(`--keep-background`).

## Why

`generate-image-v2` is charged 10 generations a call at any size up to 256 px. In the art Project's cost ledger every 0216
and 0266 call, 16x16 to 64x40, was charged 10, and one at 40x32 was charged 15. `IMAGE_USD` estimated it at $0.082 (about
4.74 generations), so `gen` stated about half the charge. Small icons and style-matched sprite crops should go on
bitforge, which PixelLab's help prices at about 1 generation.

## What to do

1. `gen --model bitforge` (`POST /create-image-bitforge`): `description`, `image_size` (16 px minimum side, max area 200x200;
   refused past it with `provider.size_unsupported`), `style_image` from the first `--reference`, `style_strength` (new
   `gen --style-strength N`, 0 to 100), `no_background` unless `--keep-background`, `seed`, `--target-palette` as
   `color_image` (a PNG of one pixel a colour); refuse `--max-colours`. One image a request: `-n N` sends N requests.
   Read `usage` for the charge.
2. Estimates: bitforge 1 generation an image until measured; generate-image-v2 10 a call (`IMAGE_USD` = 10 x
   `USD_PER_GENERATION`), however many candidates.
3. A sprite's `--image` (with `--style`) takes `--model bitforge` too.
4. Tests in the Provider's style, no network.
5. README's Generation table and `gen --help` name the three models, what each is for and its price.
6. One real call to measure bitforge's charge, and the estimate set to it.

## Acceptance criteria

- [x] `gen --model bitforge` sends the body above; the OpenAPI (read 2026-11-29) says it answers synchronously,
  `{"usage", "image": <base64 image>}`, with no background-job variant.
- [x] A size with a side under 16 or over 200 px is `provider.size_unsupported`, naming 200x200 (40000 px).
- [x] `--max-colours` with bitforge is `gen.palette_invalid`; `--style-strength` with another model, or with no style
  image, is `gen.style_strength_unsupported`.
- [x] `-n N` sends N requests; the estimate is N generations; generate-image-v2's is 10 a call.
- [x] A sprite's `--image --model bitforge [--style ...] [--style-strength N]` goes to bitforge.
- [x] README and `gen --help` name the three models.
- [x] One real bitforge call measured; `BITFORGE_GENERATIONS` set to its charge.

## Result

- **Provider** (`kiripix/providers/pixellab.py`, prices dated 2026-11-29): model `bitforge` (endpoint
  `create-image-bitforge`, `PLAIN_ENDPOINTS`). The OpenAPI's `ImageSize` caps *each side* at 200 (not only the area), so a
  size is refused when either side is under 16 or over 200 px (256x128 is refused, though it is under 40000 px).
  `style_image` is a bare base64 image (not generate-image-v2's `{image, size}`). The API's `style_strength` default is 0,
  which would leave the style image out, so with a style image and no `--style-strength` Kiripix sends
  `BITFORGE_STYLE_STRENGTH` = 50 (the OpenAPI's "balanced"). This is a constant, not a `[providers.pixellab]` setting, so no
  settings migration. Without a style image no strength is sent.
- **-n**: N requests, one after another. With `--seed S` the n-th sends S + n, or every image would be the same. If a
  later request fails, the images already made are the result, and their charges are recorded. If the first fails, it is
  `provider.call_failed` as before.
- **Estimates**: `IMAGE_GENERATIONS` = 10, `IMAGE_USD` = 0.173; `BITFORGE_GENERATIONS` = 1.0 an image (measured below).
- **Provider base**: `ProviderRequest.style_strength`; `takes_style_strength(model)`; `palette_refusal` takes the model.
- **Pending call**: `schema_version` 5 (`style_strength`); a version-4 call reads as having none.
- **gen**: `--style-strength`; a sprite's `--image` takes `--model` and `--style-strength` (anything else on a sprite
  refuses them: `gen.flag_unsupported`). A sprite's `--canvas` that the model can't take is refused, not fitted.
- **No Stage `version` bump**: no Stage's output changed.
- **Tests**: `tests/cli/test_pixellab_bitforge.py` (9). The fake transport answers bitforge synchronously and refuses unknown
  keys and sizes outside 16 to 200. `test_pixellab_ui.py`'s pending-call version (it still said 3 after 0412) and image
  estimate, and `test_pixellab.py`'s prices date, follow. Two tests that 0411/0412 had left behind follow too:
  `test_project.py` (`kiripix.toml` schema 17) and `test_import_sheet.py` (`show`'s `empty`/`opaque` on a sheet).
- **Measured** (2026-11-29): call `01M8M5R0CYQFTJNEPBX1GCM8YN` in the art Project (prop `bitforge_probe`, 16x16, style
  image `ui_icon_cases`, strength 50) was charged 1.0 generation ($0.0173), read from PixelLab's `usage` (the ledger line
  has `"estimated": false`). `BITFORGE_GENERATIONS` stays 1.0; the estimate matched, so no test or number changed.
