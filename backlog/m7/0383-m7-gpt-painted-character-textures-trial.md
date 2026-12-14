---
status: done
milestone: M7
agent: character-pipeline
type: trial
---

# M7: trial: generated 3D NPCs that read like the painted NPCs, made locally

Spec §2 (principle 3, one look across Kinds), §6.3 (`render`, `palette`, `finish`, "A character made from a base"), §10
(`gen`, "Spend"). Escalated by the Owner, 2026-12-08; replaces "GPT Image paints a character's texture" (2026-11-24),
whose texture work is now one lever of this trial. Prototype code and every trial output stay in the session scratchpad
or the Owner's private art repo (`trials/0383/` there), never under `kiripix/` or `backlog/`: the repo is public, so no
game names, assets or renders here. Nothing in the art Project is written except through Kiripix Commands.

## The goal (the Owner, 2026-12-08)

A **local** NPC generator: the art repo's parametric character generator (bases, clothing parts, colours, held items)
makes a random NPC from 3D, Kiripix turns it into sprite sheets, and the NPC is in the game **with no external model
call** (no PixelLab, no GPT Image per NPC). GPT Image may be used **once per reusable piece** (a garment's texture, a
face), never per NPC. Animation stays the 3D clips; clips beyond Mixamo are [0418](0418-m7-animstudio-clips-trial.md),
not this ticket.

**The target:** the NPCs the game now makes by hand: painted whole by GPT Image, shrunk by a script to 52 px, 24
colours, idles from PixelLab. Of the two batches so far, the **second's proportions** (smaller, adult heads, about 5
heads tall) are the standard (the Owner, 2026-12-08); the first batch's larger heads are not. The game's older
PixelLab-only sprites in the art Project's `assets/sprite/` are **not** a reference (rejected by the Owner).

**The look must stay flat (the Owner, 2026-12-08, as in 0382):** the target sprites carry some colour shading and shadow,
but it is painted in once and **does not change as the character moves between light sources**. A render whose lighting
moves over the body as the character turns or walks past a light reads as volume and is rejected. Every lever below keeps
that: shading is part of the sprite's colours, fixed, never computed from the room's lights.

## The gap, measured (2026-12-08)

Nine generated NPCs (south idle, from their exports) against the nine target NPCs, at 1x
(`trials/0383/packet/generated_vs_target_x5.png` in the art repo):

| | Generated 3D | Target | Lever |
|---|---|---|---|
| Colours in a frame | 12 to 21 | 41 to 45 | `palette colors` (16 today) and 4-step ramps |
| Height | 50 to 63 px | 49 to 53 | `height`; find what makes 58 from 52 |
| Face | white eye blocks from `finish`'s stamp; no nose, mouth or face shading | small dark eyes, brows, a shaded face | a face painted once per base head, as texture or stamp |
| Shading | flat fills and one shadow band | 4 to 5 tones a surface, folds, a light from the upper left, fixed | the render large and shrunk; painted textures |
| Material detail | none | folds, seams, hair strands | **textures painted once per library part** |
| Silhouette | cylinder torsos, arms against the sides, helmet hair | a waist, free arms | the generator's shape values (`head`, `waist_w`, `arms_out`, ...) |
| Downscale | rendered straight at 52 px, banded | painted at about 460 px, premultiplied Lanczos shrink, 24 colours by k-means, the edge darkened to the outline brown | **render large, shrink the target's way** |
| In-game light | a normal map, flattened by a strength (the game's actor shader), so room lights still model volume | no normal map: flat under every light | the generated NPC's normal map off or flat (a game setting; record, don't change the game) |

The render's key light is already fixed in camera space (`render_frames.py`, `light_vector`), so the baked shading
doesn't turn with the room. But its bands come from the Model's normals each frame, so in a walk they slide over the
body, which reads as volume. A painted-in tone (a texture) stays on the cloth.

## What to do

Cheapest levers first. Each one is measured on **one sheet**: the same 5 generated NPCs (south and east idle, and a walk
frame) beside the same 5 target NPCs, 5x nearest, captioned, plus the colours per frame. The Owner looks after each step.

0. **The setup.** Pick the 5 generated NPCs (varied: build, age, clothing; one with a held item if the generator has
   one). Measure where today's height comes from (52 asked, 58 to 63 out). Check whether a walk's bands slide (a GIF of
   today's walk, s and e) so later steps can show they don't.
1. **Render large, shrink the target's way** (no new art, $0). `render` at about 8 to 9x the game size (`height` scaled),
   then the target's shrink: premultiplied Lanczos, alpha from the coverage, k-means colours (24, and 40), the edge to the
   outline brown. Try it in the scratchpad first, on `render`'s output, before any Kiripix change. Then the same with
   fewer, softer bands and no hard band edge at the large size, so the shrink makes the clusters. Record what the shrink
   does to a walk (shimmer between frames: count the pixels that change between two frames of a held pose).
   **The Owner's picks after step 1 (2026-12-08):** b2 (unlit, the shade fixed on the surface from the rest pose) goes
   forward, rendered large and shrunk at 24 colours; a `render` option for it is a later ticket (Owner: OK). Sprites are
   sized by their measured extent. A stronger baked shade waits for step 4's textures.
2. **Proportions, limbs and height.** The generator's shape values set so the 5 match the target's head and limb
   proportions (about 5 heads tall); arms off the body. Record the values as a proposed default for the generator's bases.
   **The Owner, after step 1:** the resized NPCs lost their proportions, worst in the **limbs**. The thin teen's arms and
   legs are unnaturally thin, and worse in the walk; the heavy man has skinny legs; the tall woman reads unnaturally thin
   from the side. Polish the 3D Models more carefully. Measure limb widths in px (arm, forearm, thigh, shin, s and e)
   against the target NPCs. Split the cause between the Model's own shape (`arm_thick`, `thigh`, `calf`, and what
   `build` and `height` do to them) and the shrink (Lanczos and the alpha cut thin a 2 px limb to 1). Fix each where it
   lives: the generator's shape and its defaults, or a minimum limb width the shrink keeps. Check the walk, not only the
   stills.
   **Height range:** a generator parameter for the range the sprites' heights fall in (for example 49 to 53 px, as the
   targets), mapping a character's stature into it, instead of one fixed height. Proposed in the art repo's generator;
   record what it needs from Kiripix's `height`, if anything.
   **Eyes back to the targets' look (the Owner, after step 1).** Today the Models have very large black eyes, made so the
   eyes would survive the downscale as dots. They didn't, so `finish` stamps large white and black eyes over the frame,
   which also made a blink possible. All of it conflicts with the target's look: small dark eyes in a shaded face, with
   brows. Revert the large eyes in the generator's Models, render with no eye stamp (`finish` `eyes` off), and aim for
   the targets' eyes. Say what the shrink keeps of them. The blink is a game feature: record what losing the stamp means
   for it, and don't change the game.
   **The Owner, after step 2 (2026-12-08):** the legs are better. The arms are better from the east but **still
   extremely thin from the south**: fix that first in step 3, and try shin .13. The height range stays 49 to 53 px. The
   blink is dropped for now: in the game, an eye pixel that occasionally changes its hue may be enough (record only). The
   generator changes move into the art repo's generator once steps 3 and 4 settle, not before.
3. **A face, once per base head**, only if step 2's eyes don't hold. **The Owner, after step 2:** judge the eyes together
   with brows and a shaded face, and lift brims, caps and fringes so the face shows from the 30° camera. Two ways, the cheaper first: (a) a painted face in the head's texture (GPT Image once
   per base, or drawn), so it rotates with the head and survives the shrink; (b) a better `finish` stamp per direction.
   The texture route needs a usable UV layout: today's is mirrored and stacked, part 1 below made a clean one.
   **The Owner, after step 3 (2026-12-08):** the arms are fixed. **The faces got worse**, so step 3b redoes them before
   step 4:
   - The brows don't show.
   - The women got very large foreheads from the lifted hairline and look alien. Lift hats and brims, not the hairline.
   - All three test men wear hats, and each has a different face problem. The set needs more men without hats, and the
     generator needs **more haircuts** (the Owner: extra tokens on the generator are welcome in this ticket).
   - The targets all have a **shadow under the chin** (on the neck); no generated head does.
   - Generated **heads are a little bigger** than the targets'.
   - **Facial hair** turns into a splash of dark pixels: the bearded man's face read better before step 3 than after it.
   - **No black eyes.** The targets' eyes are darker shades of the skin, 2 to 3 px, never black or near-black. The eye
     rule's fixed dark brown and the Models' dark eye material are both wrong for this look.
   **The Owner, after step 3b (2026-12-08):**
   - Make **own hair meshes**, not edits of the kit's shells.
   - Keep the eye at 0.58 of the skin.
   - The tall woman's face looks better, and is the only normal face so far.
   - **The heavy woman doesn't read as human:** her buns show flesh-coloured pixels, like growths or horns.
   - **Every man's forehead is too big.**
   - Keep comparing with the target NPCs until the heads read like theirs, then go on to step 4.
   **The Owner, after step 3c (2026-12-09):**
   - The four texture calls are approved.
   - Most haircuts still read as **helmets**. Study the targets' more natural hair; mind that most of the targets
     face a little sideways, so compare like with like.
   - Swatches stay grey.
   - Add a lighter top or strand highlight to the hair.
   - Move the men's eyes up one row (likely an effect of the top-down view).
4. **Painted textures per library part** (the original idea of this ticket, now per part, not per character): for 3 or 4
   parts (a jacket, jeans, a sweater, a hair style), a texture painted once with folds, seams and strands and a **fixed,
   gentle** shading (no hard light: a little darker low and in the folds), projected onto the part's UVs (part 1's
   projection) or painted on its UV layout, and rendered **unlit** (the texture's colour only, or the bands at very low
   strength). Expected about $0.10 a part through `kiripix gen` on a temporary Prop (only `gen` reaches OpenAI; the
   Owner's `approve`), or free in ChatGPT by the Owner. **Recolouring:** the generator recolours parts; the painted
   texture keeps only its lightness on a part that is recoloured or ramp-swapped (skin, hair, swappable clothing), and the
   part's colour comes from the generator. Say how.
   **The Owner, after step 4 (2026-12-09).** Cloth textures are unnoticeable at 52 px; they are paused. Hair tonal range
   improved. Still wrong:
   - **Hair shapes:** some cuts resemble nothing at all. The first man's hair and the tall woman's read best, but revert
     her over-saturated orange.
   - **The heavy woman's hair** reads as a dark cap with a light top. More styles are needed, long ones especially.
   - **Facial hair got worse** (the bearded man's barely shows; the bald man's was better before).
   - **Eyes:** the tilt made no visible difference, and some eyes still don't read as eyes (the old man, the thin teen).
     Two faces got thinner (the thin teen, the curly-haired man).
   - **The flat cap:** that head doesn't read as a head (hat, eyes, no chin shadow).

   **Decisions:**
   - Light baked once per facing, from the upper left of the screen (Claude's proposal, agreed).
   - Undo the head tilt and move the eyes up on the head itself.
   - Strand shapes in the hair's outline, a softer highlight kept off hats, darker hair for the teen.
   - **Clothing variety beats cloth texture:** today most NPCs wear one single-colour top and one single-colour bottom.
     The targets wear several elements (pockets, collars, hoods, layers, bags) and far more variety.
   - Go on to step 4b, then step 5.

   **Step 4b ($0, no calls):**
   - The light baked per facing, with 2 or 3 firm tones and inner lines between the arm and the torso.
   - The hair, facial hair, eyes, faces and flat cap fixed as above.
   - The generator's clothing library extended toward the targets' variety.
   **The Owner, after step 5 (2026-12-10): no go yet, and no follow-up tickets.** Keep iterating in this ticket until
   the random NPCs read like people and like the painted NPCs. Very few of step 5's do. The variety is better, but the
   sprites read as mushy, blurry, often abstract splashes of pixels next to the painted ones. Specific faults:
   - Bags and other worn items draw over the hands in side views (walk and idle).
   - Plaid and checked patterns look terrible; better without.
   - Some arms in side views are big fleshy blobs.
   - Caps have holes, and the visor looks detached from the crown.
   - Faces still don't read as faces.

   The references are all the painted NPCs in the game repo's hand-made NPC folder, which now holds more of them.

   **Next: at least 5 more cycles,** each one:
   1. Compare the current random NPCs with the references.
   2. Record what looks wrong.
   3. Propose fixes and implement them.
   4. Generate new random NPCs.
   5. Repeat.
   **The Owner, after cycle 5 (2026-12-10):**
   1. **Eyes got worse.** In animation they read as 2 or 3 very dark pixels moving across the face in different
      directions, as if something crawls over it. The earlier eyes, darker shades of the skin moving as one group, read
      as a face; go back to that.
   2. **Clothing** is much better and can still improve.
   3. **Hair:**
      - There are too many bald characters.
      - The ones with hair have little variety in cut.
      - Women's hair is generally better, but some cuts carry a blob of hair on top that moves almost by itself. That
        type must go.
   4. **Bags** still draw over the hands in side views.
   5. **Shading:** against the painted NPCs, hair shading is poor, and there is little or no shade under the chin, so
      neck and chin can't be told apart.
   6. **South walks:** the arms disappear during the movement.
   7. **Colour:** tones are crisper and more contrasted than the painted NPCs'.

   **Method (the Owner):** compare correctly. Put each generated NPC next to a painted one, full body, facing the same
   direction. Compare anatomy, facial structure pixel by pixel, hair shape, shading and outline, clothing, the shade on
   body parts (under the chin), and the shapes of arms, legs and feet. Pay attention to details. Then 5 more cycles.
5. **The random run:** 10 NPCs made by the generator with the chosen settings and textures, no hand step, placed among
   the target NPCs in two of the game's rooms (idle and walk, s, e, n), for the Owner's go or no-go. Time and cost per
   NPC (should be minutes and $0).
6. **The in-game light** (record only): what the generated NPCs look like with the normal map off against today's
   strength, in one of the game's lit rooms. A game ticket follows if it matters.

**Part 1 of the old plan (2026-11-24, scripts and results in git `fb67f66`, folder removed since)** is the base for steps
3 and 4. It found that the Model has no texture and mirrored, stacked UVs, so it unwrapped a clean layout (Smart UV, 2048
px). It projected four unlit orthographic views (front, back, sides, 1024 px, T-pose) back onto the Model per texel, best
facing wins, seams blended. The round trip without painting differed by a mean of 0.3 to 0.5 sRGB levels. **31% of the
surface no view sees** (mostly the top of the head and the hair shell, then the arms' upper and lower faces), filled from
the nearest seen texels of the same material. Cycles' Diffuse Color pass of a Principled BSDF is up to 7% darker than its
base colour, so a textured `render` needs a Diffuse BSDF. Rebuild what's needed from that commit into the scratchpad.

## What to record, in this ticket (in generic words; game specifics in the art repo's `trials/0383/notes.md`)

- Each step's sheet path, its colours per frame, and the Owner's verdict.
- The settings that won (render size, shrink, colours, bands), and what each Kiripix Stage did to the shrunk frames
  (`fit`, `palette`, `finish`): which to keep, change or skip. The target route skips a `palette` Stage because it spoiled
  a painted face.
- The texture parts made, their cost, and the Owner's minutes per part.
- A recommendation: **go**, with follow-up tickets (a `render` option or Stage for "render large, shrink"; textures as part
  of the generator's library; the face; the generator's new defaults; each `version` bump that follows), or **no-go** and why.

## Notes

- Ticket history: the 2026-11-24 plan (a character's texture painted by GPT Image) ran its part 1 with no spend and
  stopped for the Owner; the Owner's step was never run. A "hybrid" (painted sprite, PixelLab skeleton motion) was proposed
  on 2026-12-08 and rejected: it needs external calls per character, against the goal.
- [0382](0382-m7-character-render-matches-the-painted-rooms.md) built the render's colour levers (hue shift, longer ramps,
  sel-out, contact shading); its settings are still unpicked. Use them where they help, flat.
- No test calls OpenAI or PixelLab (the Owner, 2026-11-23: tests cost $0).

## Acceptance criteria

- [ ] The step sheets, the random run and the recommendation above, with the Owner's go or no-go recorded.
- [ ] Every `gen` call in the art Project's ledger; total spend stated.
- [ ] Every scratch Asset removed with `kiripix` Commands at the end and listed.

## Result (steps 0 and 1) (2026-12-08)

Scratchpad only, $0, no Kiripix code change, no scratch Asset, no `gen` call. Sheets, GIFs, scripts and raw numbers are in the
art repo, `trials/0383/step0/`, `step1/`, `scripts/`, `data/`; game-specific notes in `trials/0383/notes.md`. Five
generated NPCs (an old stooped man in a long coat and cap, a heavy man in a hooded parka, a thin teen in shorts, a heavy
woman in a skirt with hair buns, a tall woman with long hair and a jacket); the generator has no held item (only a worn
messenger bag no NPC uses), so none holds one. Blender 5.2.3, camera `top34_8`, CPU renders (no GPU lock).

**Step 0, the height.** The asked height is the Model's z extent times cos(elevation), exact in the rest pose. The excess is
the camera's look-down: a point farther from the camera is higher on screen by `y * sin(30)`, and the toes sit 0.3 to 0.36
units in front of the root, so they hang 4.5 to 5.5 px lower than height alone puts them (the head adds at most 1.6 px); the
idle pose is 0.2 to 0.6 px lower than rest; the extent rounds up (about 1 px); `finish`'s outline adds 2 px. Asked 48, 56, 47,
50, 55 came out 53, 63, 53, 56, 61 (+5 to +7); at 52 asked that is 58 to 60. Fix: size the render by the sprite's measured
extent, not the z extent (in step 1 this gives asked = out exactly, with the outline inside it).
**Step 0, the bands.** In today's walk (raw render at game size, bands 2, shadow .22), pixels that change colour while staying
inside one material, per step: 55 (s) and 36 (e) of about 710 opaque, per NPC 7 to 85; so the bands do slide. Strips with
the changed pixels marked: `step0/walk_today_bands_slide_*`; GIFs `step0/walk_today_{s,e}.gif`.

**Step 1.** Render at 8.5x, premultiplied Lanczos shrink, alpha from coverage, one k-means palette per NPC (24 or 40), the edge
to the outline brown; no `palette` or `finish`. Variants: a = today's bands; b1 = 8 soft bands (per-frame normals, blurred);
b2 = unlit colour times a shade made once from the rest pose and stored on the surface (moves with it); u = unlit, the floor.
Sheets (5x, NPCs against 5 target NPCs, with 24 and 40 colours): `step1/sheet_a_banded_x5.png`,
`sheet_b1_soft_bands_x5.png`, `sheet_b2_unlit_baked_x5.png`; walk GIFs `step1/walk_{a_banded,b1_soft_bands,b2_unlit_baked}_{s,e}.gif`.

| (mean of 5 NPCs) | colours a frame | height | walk recolour in a material per step, s / e | any pixel change per step, s / e |
|---|---|---|---|---|
| today | n/a | asked +5 to +7 | 55 / 36 | 389 / 508 |
| u, 24 | 38 (32 to 43) | asked | 7.4 / 3.2 | 298 / 392 |
| a, 24 | 40 (31 to 45) | asked | 18.6 / 12.7 | 319 / 416 |
| b1, 24 | 39 (29 to 44) | asked | 18.5 / 11.8 | 314 / 409 |
| b2, 24 | 39 (29 to 43) | asked | 23.4 / 8.0 | 325 / 412 |
| a, 40 | 59 (45 to 67) | asked | 30.0 / 17.9 | 360 / 444 |
| b1 / b2, 40 | 59 | asked | 40.5 / 21.1 and 35.8 / 18.2 | 369 / 445 and 369 / 447 |

Targets: 41 to 45 colours a frame, 49 to 53 px. 24 colours gives the right count (the edge colours add about 15); 40 is too
many and shimmers more. Render large plus shrink cuts the in-material walk recolour by about two thirds and sets the height,
but does not remove it (floor 3 to 7). b2's shade, stuck to the surface, is not lower on this count than a, because the shade
moves with a swinging limb and recolours the pixels it passes; the count cannot tell sliding from moving with the body, so the
GIFs and the Owner's eye decide. Total change in a walk is mostly motion (down only about 15%). Not tried: faces, `palette`,
`finish`, proportions, textures (steps 2 to 4). Kiripix side, if it goes ahead: a `render` option "render at k times, shrink the
target's way, size by measured extent" (a `version` bump of `render`, and of `sheet` if it takes the shrunk frames); the
baked-shade variant needs a Blender-side change (a colour attribute from the rest pose), not made here.
Recommendation for step 2: take forward render large + shrink at 24 colours, with variant **b2** (unlit, shade fixed on the
surface) as the base for the flat rule and textures, **a** as the fallback if the Owner prefers its look in the GIFs.

## Result (step 2) (2026-12-08)

$0, no Kiripix code change, no `gen` call, no Asset made or touched. The generator changes are a trial copy in the art repo
(`trials/0383/chargen_trial/`: `generate.py`, `library.toml`; the bases and kit are read from `chargen/`, output went outside the
art Project, `chargen/out` is untouched). Sheet, GIFs, scripts and data: `trials/0383/step2/`; notes in `trials/0383/notes.md`.
Same 5 NPCs; rows of the sheet (`step2/sheet_step2_rows_x5.png`): today, A (step 1's pick), B new shape defaults, C + limb floors,
D + small eyes, E proposed, then 5 target NPCs. Walk GIFs: `step2/walk_E_{s,e}.gif`, `step2/walk_A_vs_E_{s,e}.gif` (old above, new below).

**Limbs: the cause is the Model, not the shrink.** The shrink keeps 98 to 100% of the render's area and 97 to 102% of the
width in the leg rows (Lanczos plus the alpha cut), so no minimum-width rule is needed there. The Model's limbs are thin: the nude
bases' arms are 2.0 (female) and 3.4 (male) px wide at 52 px, shins 3.9; clothing adds 1 to 2 px only where it covers; the generator's thin
side of `build` shrank arm, thigh and calf by up to 0.13 more; on the heavy side the torso grew faster than the legs (waist depth 1.5,
thigh 1.3, calf 1.2), so legs read skinny. Widths in sprite px, measured the same way on the targets and on the generated NPCs
(runs at fixed fractions of the height), mean of 5, s view: target shin 4.7, thigh 5.6, height 51.6, 3% of leg-row runs 2 px or less.
Old Models: shin 3.6, thigh 5.7 (thin teen 2.7 and 3.3), side shin 4.0, walk shin 2.9, 7% thin runs in the walk (thin teen 28%).
Proposed (E): shin 4.4, thigh 6.6 (thin teen 3.7 and 4.8), side shin 4.5, walk shin 3.4, 1.6% thin runs (thin teen 2%); tall woman shin
3.8 to 4.3 and side 4.3 to 4.8; heavy man shin 4.3 to 5.0 with a narrower torso (chest 15.7 to 14.0 px, hips 19.0 to 17.5). Shins are
still 0.2 to 1.0 px under the target mean (walk lower than idle); `Leg` .12 to .13 would close it (not run). The targets have one view,
so side widths are generated only.
Fixes, where they live: (1) the generator's shape defaults: thin side of `build` less thin (about half), heavy side's legs
follow the torso (thigh .3 to .5, calf .2 to .5), torso growth reduced (waist, chest, hips, shoulders, neck); (2) a limb floor in the
generator (`limb_min`): a minimum 3D limb width as a share of the sprite height, seen from front and side: arm .085, forearm .075, thigh .145,
shin .120, the limb's vertices pushed off its bone axis by their weight; thin teen's 3D forearm 2.1 to 3.5 px, shin 3.1 to 5.9.

**Height range.** `[sprite] px_range = [49, 53]` and `stature = [0.90, 1.10]` (a parameter of the library, or `[shape] px_range` per NPC):
sprite height = lo + (hi - lo) * clamp((stature - .90) / .20), stature = the Model's height / 2.0 * `shape.height`. The 5 NPCs come out
50, 53, 49, 50, 52 (were 48, 56, 47, 50, 55). It needs nothing from Kiripix beyond `height` meaning the sprite's own extent, which is the
`render` option step 1 approved (with today's `render` it adds 5 to 7 px).

**Eyes.** The Models' eye patches (5.8 x 2.6 px for the pair, plus `finish`'s stamp) are scaled to 0.45 in the generator (`[shape] eye`), the
`finish` stamp is off, and `render`'s `eyes` can stay on (it only records positions). What the shrink keeps: by itself, 0 to 2 px,
and the dark is lost on 4 of 5 faces (k-means merges a half-covered pixel into another cluster); with a rule in the shrink (a game pixel
with at least 30% eye coverage takes one fixed dark brown) 2 dark px from the front, 1 from the side, 2 to 4 in the walk: the targets' 1 to
2 px low-contrast eyes. The rule is the only new shrink feature step 2 needs. Not solved: the thin teen's cap, the old man's cap and the heavy
woman's buns hide the face from the 30 degree look-down (an hat and hair fit matter, step 3 with the face, brows and shading).
**Blink:** closed-eye frames of a clip's `blink` list exist only through `finish`'s stamp; without it the sheet has no blink (the target NPCs have
none). If the game wants one it draws it: `render` still records each eye's place per frame. The game is unchanged.

Kiripix follow-ups if it goes ahead (no change made): the `render` option (render at k, shrink, size by extent, the baked shade) with the eye rule,
as one ticket with `version` bumps of `render` and what reads its frames. Proposed generator changes to take into `chargen/` (the owner's
call): the shape defaults, `limb_min`, `px_range`, `eye`.

## Result (step 3) (2026-12-08)

$0, no Kiripix code change, no `gen` call, no Asset made or touched. Generator changes stay in the trial copy in the art repo
(`trials/0383/chargen_trial/`); sheet, GIFs, head crops, scripts and data in `trials/0383/step3/`, notes in `trials/0383/notes.md`.
Same 5 NPCs. Sheet `step3/sheet_step3_rows_x5.png` (rows: A step 1, E step 2, F1 arm/shin floors and an eye-patch fix, F2 + lifted hats
and hair, F3 + painted face, F4 + thicker arms held in and palette detail, F5 + larger eye patch = proposed, then the 5 targets); walk GIFs old
against new, s and e: `walk_A_vs_F5_{s,e}.gif`, `walk_E_vs_F5_{s,e}.gif`, `walk_F5_{s,e}.gif`; head crops at 8x beside the target heads:
`heads_8x_vs_targets.png`.

**South arms.** Cause: (1) `limb_min` held (3D forearm of the thin teen 2.1 to 3.5 px), but a limb's run in the shrunk sprite is about 0.63 of the
3D extent (shins the same), and step 2's arm floors (.085, .075) had been set by eye, not calibrated to the sprite as the legs' were; (2) in the
front view the arm hangs beside the waist, narrower than the shoulders, so a background gap separates arm and torso (27% of the arm-band rows in
the s walk; thin teen 59%; targets 0%), and a separated limb gets the outline on both edges, so a 3 px forearm is two outline pixels and one of skin:
a stick; in the side view the arm overlaps the torso and the swing adds depth, so it reads wide. Not the shrink (area kept 98 to 100%).
Fix, in the generator: arm floors .125 and .110 of the height (were .085, .075) and `arms_in` (arms held 6 degrees toward the torso in every clip): gap rows 27% -> 0%,
separated-arm run 2.3 -> 3.1 px before the gap closed, chest-and-arm silhouette in the s walk 17.4 px (old) and 17.6 (step 2) -> 16.9 against the
targets' 15.8. Shin .13: idle shin 4.58 px against the targets' 4.67 (was 4.44), walk shin 3.5 (was 3.4), thin runs in the walk 2% and 3%.
**A bug in step 2:** shrinking the eye patch by moving vertices let garment colour into the face (patches under the eyes on 4 of 5 NPCs); now the patch is
shrunk by giving its outer faces to the skin.

**Face.** Eyes with brows and a shaded face, in the cheapest way: a face in the head's vertex colours (brows, lids, nose, mouth, one cheek and the chin
darker, key light from the upper left, placed from the eyes' own midpoint and spacing), the `paint` attribute the generator's paint step already uses; no
texture, no `gen`. Result at the 10 px head: eyes survive on all 5 NPCs (the eye rule, patch .65: 3 to 4 eye pixels in the s idle, 2 to 4 in the walk,
none in the side view), two pixels wide each, a little wider than the targets' dots; brows survive as a darker row where the hair doesn't cover them
(2 of 5), nose and mouth only as faint tone, the cheek as a tone step. A palette that counts pixels unlike their neighbours up to 5 times helps the brows a
little. Caps, brims, buns and fringes lifted (rim +.025, brim x.7, hair cut-off above the eyes .075 to .135): the buns and bangs clear the brows;
the old man's flat cap, the teen's cap and the heavy man's beanie still hide the forehead. A painted face texture is the next step only if
the brows, nose and mouth are wanted at the targets' level.
**Blink:** dropped for now. The Owner's idea for the game, recorded only: an eye pixel that occasionally changes its hue. The game is unchanged.

Kiripix side, if it goes ahead (nothing changed): the `render` option now also carries the eye rule and the detail-weighted palette (both in the shrink). Generator:
`limb_min`, `arm_floor`, `arms_in`, `px_range`, `eye`, `face`, `lift` stay in the trial copy until step 4 settles.

### Result (step 3b)

Faces redone in the trial copy of the generator only (nothing in Kiripix changed, $0, no Asset touched). Outputs in the art repo,
`trials/0383/step3b/`: `heads_8x_A_F5_G_vs_targets.png` (rows: targets, A, F5, new G, three new men), `sheet_step3b_figures_x4.png`,
`walk_G_s.gif`, `walk_G_e.gif`, `walk_F5_vs_G_s.gif`, `walk_F5_vs_G_e.gif`, `heads_G_14x.png`, plus `scripts/`, `data/`, `npcs/`.
Game specifics are in `trials/0383/notes.md`.

- **Eyes:** the eye material and the eye rule are now a darker step of the NPC's own skin (0.55 in the Model, 0.60 at the rule), never black.
  Measured eye lightness against the skin beside it: mean 0.57 over 8 NPCs (range 0.45 to 0.65); targets' median 0.58 (0.42 to 0.8). 3 to 4 px.
- **Foreheads:** the hairline lift is for hats and brims only; hair is back at its old line, lowered a little more (hairline 0.05, fringe 0.045).
  Women: 0.6 to 2.5 rows (targets about 1.5 to 2). Men with hair: 2.7 to 3.2 rows, still about one row above the targets; not solved.
- **Chin shadow:** baked into the head's vertex colours on the neck below the jaw (value 0.55, fading over 0.09); it survives the shrink and shows on the neck.
- **Head size:** measured, not bigger. Silhouette head width 9.25 px mean (targets about 9.7 on the clean ones), head height with outline about 10 rows
  (targets about 10.3); `sprite.head` kept at 1.0. Wide hair was the exception: buns narrowed (scale 0.8) from 15 to 12 px.
- **Brows:** dropped. Targets show at most a faint one-pixel row merged with the eyes; vertex brows only added dark specks. Nose and right cheek kept faint (0.90, 0.92); mouth and tip dropped.
- **Facial hair:** `beard_short` (full beard drawn in, 0.93/0.9/0.9), `goatee`, `moustache_chin`; eye pixels are never inside the beard mass in the test set.
- **Despike:** the crown's apex rendered as a 1 px spike; the trial shrink drops a lone pixel above a wider run.
- **Haircuts added** (all from the kit's CC0 1.0 meshes, own cuts and scaling, only in the trial copy): fade (Buzzed, sides cut), receding (SimpleParted, hairline back),
  balding (SimpleParted, bare crown), curly and afro (Buzzed grown out and bumped), quiff (SimpleParted, raised). Existing: short, buzzed, parted, parted_close, long, ponytail, long_tail, buns. Bald = no hair part.
  The curl bumps are too small to read at this size; only the volume shows. Afro and quiff were not rendered.
- **Test set (8):** hatless men big_man (beard), thin_teen, man_fade (goatee), man_bald (moustache), man_curly; hatted elder_coat (flat cap); heavy_woman, tall_woman.
- **Open:** men's forehead one row too tall; eyes sit about one row lower than the targets'; head metrics are by eye/measured silhouette, not a fixed Check.

### Result (step 3c)

Own hair meshes in the trial generator (`own_hair`, art repo `trials/0383/chargen_trial/generate.py` and `library.toml`): a sphere shrink-wrapped onto
each head's skull, pushed out by a thickness, cut at a hairline that follows the azimuth (front, temples, ears, nape). Own geometry, no licence question.
Styles made: crop (short), parted (volume on one side), fade (sides and back cut high, thin), curly (overlapping spheres on the cap), buns (two solid
spheres sitting on a closed cap: no skin between or through them), bald top (open crown), long (a drape to the shoulders; tested, not adopted). The kit
`long` stays for the tall woman, the reference face: unchanged and not regressed. The elder keeps the base's own short hair under his cap.
Outputs, `trials/0383/step3c/`: `heads_8x_G_H_vs_targets.png` (rows: targets, G, H), `sheet_step3c_figures_x4.png`, `walk_H_s.gif`, `walk_H_e.gif`, `heads_H_14x.png`, `data/`, `npcs/`, `scripts/`.
- **Forehead rows** (skin rows above the eyes, large render): men 1.4 to 1.9 (was 2.7 to 3.2), heavy woman 1.3, tall woman 2.5 (kit hair, unchanged); targets about 1.7.
- **Eye row** (rows from the silhouette top): 6 to 7 (was 6 to 9); targets about 5.5 to 6. Eye lightness 0.58 of the skin on average (kept).
- **Heavy woman:** two solid buns, 3 px across, hair-coloured; a closed cap under them, so no flesh shows. At 52 px they read as small bumps on the crown.
- **Weak spots:** the flat-topped cap reads somewhat like a helmet on the men (dark mass over the forehead); curls show as volume only. A hair texture (step 4) or a lighter top may help.

### Result (step 4, route and plan; the calls wait for the Owner)

Done without any call (`trials/0383/step4/`): (1) **UV layouts:** `uv_layouts/` (Smart UV, 1024) for a heavy man and a woman: the generated garments unwrap into hundreds of
shredded islands, so painting on the UV layout is not practical. (2) **Route that works:** `apply_textures` in the trial generator: a swatch per part (top, bottom, hair),
box-projected from the rest-pose position stored in a colour attribute (it sticks to the surface in a clip), used for its lightness only (normalised by its mean) and multiplied
into the part's own colour: the generator's colour stays, the swatch gives folds and strands. Skin and eyes are never textured. Works with the b2 unlit render and the baked shade.
`route_test_synthetic_swatches_x5.png` and `route_test_large_render_H_left_T_right.png` test it with swatches made in numpy (low contrast; a faint mottling shows, as expected).
(3) **Plan, 4 pending `gen` calls on temporary Props** (`prop.trial_tex_jacket`, `_jeans`, `_sweater`, `_hair`, 1024 x 1024, OpenAI medium, about $0.062 each, about $0.25 total): neutral grey seamless
swatches, one reference each (the numpy swatch, for scale). Nothing approved. The temporary Props are removed with `kiripix delete` after the Owner's look.

### Result (step 4)

The four approved calls ran (OpenAI, 1024 x 1024, medium): jacket `01M9CGBDFP2DHS1X8SCYTNKB6V`, jeans `01M9CGBMZ68QABBEA4Y5GXJKQQ`, sweater `01M9CGBNHQA6HMFCGBJB6C713Q`,
hair `01M9CGBP317BW2N0CZC9GC042F`. **Actual cost from the ledger: $0.2093** (about $0.0523 each; estimate was $0.062 each). Owner's minutes: approving only, not timed.
The swatches (`trials/0383/step4/tex_gpt/`) came back as neutral grey, seamless, with folds, twill, knit columns and strands: usable as they are. Temporary Props kept until the Owner's look:
`prop.trial_tex_jacket`, `prop.trial_tex_jeans`, `prop.trial_tex_sweater`, `prop.trial_tex_hair`.

- **Applied** through `apply_textures` (box projection from the rest pose, lightness only, about the swatch's mean) with a `contrast` factor and a scale per part: jacket 1.2 repeats per unit and contrast 2.0, sweater 0.5 and 2.4
  (a rib about 2 px), jeans 1.0 and 1.8, hair 1.5 and 1.3. The part's colour still comes from the generator (a recoloured part keeps the swatch's lightness only; skin and eyes are never textured).
- **Tones against the targets** (idle south frame, mean over the NPCs; `step4/tones.json`): distinct colours per frame 39 (targets 43); tones in the torso band 8.8 (7.6); in the legs 5.3 (4.6, was 3.9 flat);
  hair luma spread 31.6 (32.1, was 18.2 flat), hair from 36 to 123 (targets 27 to 130). The textures add folds and strands that survive the shrink as one or two extra tones per surface; on cloth the effect is small at 52 px, on hair it is clear.
- **Helmet fix:** hair is no longer an even shell: thickness lumps, volume rising towards the crown, a fringe swept forward, a parting groove (parted), an irregular hairline, a tapered nape and sides, and a light top / dark underside highlight (`hair_light`).
  The hair now reads with an uneven silhouette and a lighter crown; most cuts are still plain compared with the targets' strands. Compared in the south and south-east views, beside the targets (most face sideways).
- **Eyes up one row:** the men's head is tipped back 14 degrees (`head_pitch`, in the rest pose so every clip keeps it). Measured: eye row from the silhouette top 5 to 7 (was 6 to 7), so about half a row; eye lightness 0.53 of the skin. More tilt would show the chin up.
- Outputs: `trials/0383/step4/` `heads_8x_s_se_H_U_vs_targets.png`, `sheet_step4_figures_x4.png` (rows H, textures, textures plus new hair, targets), `walk_U_s.gif`, `walk_U_e.gif`, `heads_U_s_se_12x.png`, `tones.json`, `scripts/`, `npcs/`.

### Result (step 4b)

$0, no calls, no Kiripix change; the trial generator and library only (art repo `trials/0383/chargen_trial/`). Outputs in `trials/0383/step4b/`: `heads_8x_3b_4_4b_vs_targets.png` (rows: targets, 3b, 4, 4b s, 4b se),
`sheet_step4b_figures_x4.png`, `walk_X_s.gif`, `walk_X_e.gif`, `hair_lab_styles_s_se_x8.png`, `shimmer_X.json`, `scripts/`, `npcs/`.
- **Light baked per facing:** `render`'s baked option already rewrites the shade per direction from the rest pose's normals against a key light fixed at the screen's upper left; it now runs at strength 0.5, 3 firm levels, low 0.15 (was a soft 0.32 gradient).
  Chin shadow kept (face paint). Inner lines between arm and torso: in the trial shrink, a torso-garment pixel beside a sleeve or arm pixel (by the material pass) takes 0.62 of its colour, below the neck line.
  Walk shimmer (pixels in same-material areas that change between walk frames, mean over the 8 NPCs; step 1's b2 in brackets): south 22.1 (23.5), east 14.6 (8.0), held-pose idle 2.4 (4.0). Flat in south and idle; east is higher, from the inner lines and the firm tones.
- **Hair:** the own meshes gained a hairline with noise, thickness lumps, crown volume, a swept fringe, a parting groove, a tapered nape, ragged hems and waves; new styles: long straight, long wavy, shoulder length, bob, ponytail (own cap plus a tube), low bun, quiff. Kept and refined: the crop (first man) and the kit long (tall woman).
  The highlight is gentler (0.78 to 1.23 of the hair's own colour, hue kept), and off under hats. Teen's hair darker (new colour `hair_darkbrown`). Heavy woman: long wavy hair.
- **Facial hair:** back to the step 3b meshes, now in a material of their own (the hair texture and highlight no longer touch them), so they read as in 3b; the bald man's moustache shows again.
- **Eyes and faces:** head tilt undone. Eyes moved up 0.04 units (about one row) on the head itself: the eye patch is chosen from skin faces higher on the face; hats and kit hair keep their old line. Measured eye row from the silhouette top: 5 to 7 (6 to 7 before; targets about 5.5 to 6).
  Eye colour 0.5 of the skin (was 0.58; the Owner's 0.58 kept in the generator default, the shrink uses 0.5 so the pixels read: eye/skin lightness measures 0.48).
  Thin faces: the cause was `head_wide = 1 + 0.05 * build`, narrowest for slim builds; now 1.07 plus 0.04 for heavy builds.
- **Flat cap:** a short front brim, a crown that bulges at the sides and back (`puff`), a lighter tweed colour; the eyes show under it and the chin shadow is there. Reads as a cap on a head in the sheet; the brim is thin at 52 px.
- **Clothing variety added** (library parts, all recolourable): `tee_striped` (horizontal stripes in a second colour), `tee_pocket` and `jacket_pocket` (a chest pocket patch, accent colour), `sweater_band` (a hem band), `cargo` and `cargo_shorts` (thigh pockets), `backpack` (box on the back and two chest straps); and the two-tone sleeve (`colours.sleeve`) now picked at random. Already present and now drawn from at random: flannels, overshirt, hoodie with hood, parka, coat, cardigan, collars, belts, messenger bag.
- **Not solved:** most cuts still read plainly next to the targets' strands; the eye lightness at 0.48 is below the target's 0.58 median on purpose; the old man's head reads better but his eyes stay faint under the brim.

### Result (step 5)

Ten NPCs made at random by `randgen.py` (seed 20261209; the generator's rules only: base by sex, random shape, hair, top, bottom, shoes, optional hat, belt, bag, beard, colours from the library with a garment never within 80 RGB of the bare skin: no hand tweak per NPC; a first draw without that colour rule produced two NPCs that read as shirtless, so the rule was added to the generator and the seed rerun).
Rendered large and shrunk with the 4b settings (24 colours, 3 firm bake tones, despike, eye rule at 0.5 of the skin, inner lines), idle and walk in s, e and n. Outputs in `trials/0383/step5/`: `sheet_step5_ten_beside_targets_x3.png`, `composite_<room>_idle_{s,e,n}.png` and `composite_<room>_walk_{s,e,n}.gif` for two rooms (a station concourse and a station platform), `npcs/`, `scripts/`, `data/time_R.txt`.
- **Time and cost per NPC:** generation 2.2 s (22 s for ten), large render 90 s wall for all ten in parallel (about 9 s of wall time each, CPU, all clips and four facings), shrink and finish 2.6 s each (26 s for ten). About 2.5 minutes for ten NPCs on this machine, no hand step, **$0**.
- **What reads:** variety is real now (stripes, plaid, pockets, bags, hoods, skirts, hats, two-tone sleeves) and the group sits among the targets; the generated NPCs are still plainer in the face and hair, and their upper bodies show more flat colour than the painted ones.
- Not placed with the game's in-room occlusion; the composites are flat pastes on the room plates. The pending decision is the Owner's go or no-go.

### Cycle 1 (after the Owner's step-5 note)

- **Wrong:** blank faces; hair reads as a dark cap; clothes and limbs thick; plaid noise; bags over hands; caps with holes; contrast too high (luma std 55 against 40 for the painted references) and fewer small regions (43 against 55 per 100 px).
- **Changed:** a material-aware shrink (each small pixel takes the dominant material's mean colour, so a part stays a flat region); depth-edge inner lines (a pixel next to a nearer one is darkened, so arms separate from the body); no plaid, check or stripe tops in the random set; the messenger bag moved back off the hands; the fixed set frozen (10 NPCs, seed 20261209) so cycles compare.
- **Measured:** colours per frame 52.6 to 62.5 (references 61); region density 43 to 35 (worse, flat parts); luma std 55.5 to 53.
- Sheet: `trials/0383/cycle1/`.

### Cycle 2

- **Changed:** hat dome closed under the rim and the brim ring joined to the dome (no holes, visor attached); bake strength 0.5 to 0.4; 32 palette colours.
- **Measured:** colours per frame 73 to 75; luma std 54 to 57 (not yet down; contrast is driven by outlines and palette extremes); regions 38 to 40 per 100 px.
- Sheet: `trials/0383/cycle2/`.

### Cycle 3

- **Changed:** a face rule in the finish: one dark pixel per eye (the strongest eye-coverage pixel on each side), a mouth hint (skin x0.72, two pixels when the eyes are wide apart) three rows below; in profile the eye is placed two px inside the face front, at the same row below the head top as in the south view, with a nose-side mouth pixel; none in the north view.
- **Result:** south and profile faces now read as faces at 1x; eyes were wider than the references before the one-pixel rule.
- Sheet: `trials/0383/cycle3/` (heads_8x shows the faces beside the painted heads).

### Cycle 4

- **Wrong:** skirts and long coats bell out; they swing with the legs in a walk.
- **Changed:** less flare on the skirt and the coat (0.06 to 0.025, 0.045 to 0.02); the skirt follows the legs less (leg weight capped at 0.7).
- **Measured:** hem width in idle south unchanged to within 1 px; too small an effect (the width comes from the hips, not the flare). Fresh set luma std 46.5, colours 78.
- Sheet: `trials/0383/cycle4/`.

### Cycle 5

- **Changed:** the skirt and coat rings follow the leg width at their height (they may narrow below the hips; flare is added, not kept as a floor), which removes the bell.
- **Measured:** fixed set colours 75 per frame, luma std 54, regions 39 per 100 px (references 61, 40, 55); the long coats and skirts now hang straight.
- Sheet: `trials/0383/cycle5/`.

Overall after 5 cycles: faces read, caps are closed, plaid is gone, skirts hang straight. Still short of the painted NPCs: hair shape and shading, small hands and arms in side views, little 1-px detail (creases, collars), and tone range (luma std 54 against 40).

## Cycles 6 to 10 (after the Owner's review of cycle 5)

Method change, used from cycle 6 on: pair sheets. Each generated NPC is drawn beside the most similar painted reference (same sex class, same facing: south with south, sideways with sideways, flipped when the painted one faces the other way), full body, at 1x and 8x nearest. Each cycle's folder has `pairs_1x_*`, `pairs8x_*`, `audit_metrics.md` (per-NPC proportions) and `audit.md` (the ranked gaps). Scripts are in `trials/0383/scripts_scratchpad/` (`pairs.py`, `auditsum.py`, `bagtest.py`, `eyecheck.py`, `armcheck.py`).

### Cycle 6

- **Wrong (Owner):** eye pixels crawl in animation (my per-frame pixel pick); too many bald; a bun blob that moves on its own; bags over the hands; weak hair shading and no chin shade; crisp, saturated colours.
- **Changed:**
  - Eyes are back to a darker shade of the skin (x0.5), now made in the mesh (a patch on the head), so they move only with the head; patch pulled 30% toward the face centre. Brow, nose shadow and mouth are mesh patches too (skin x0.86, 0.86, 0.74); the neck is a darker skin step (x0.80), which gives the chin shade.
  - Hair: no buns or knots (the blob); 7 more cuts for men and 1 for women; bald only for 10% of men and no women; a lit and shadow split on hair (x1.3 and x0.74 by position, light from the upper left).
  - Bags: the messenger bag moved to the back of the hip and raised, the backpack raised, so the arm swing never reaches them; hands are their own material, standing out from garments.
  - Colour: the library palette rebuilt from the painted sprites' own clusters (muted, darker); natural hair colours only; tone compress and slight desaturation in the finish.
- **Verified:** hand pixels a bag hides, counted for the near-side hand (the hand the depth pass shows nearer the camera) by rendering each bag NPC with and without the bag in e, w, ne, nw, se and sw, idle and walk (5 NPCs, 300 frames): 0.7 px in total, at most 0.4 px in any frame (target 0). Before the change, with the old placement, both hands together lost 656 px. Eyes: 80 consecutive frame pairs in south idle and walk, the eye moved more than 1 px relative to the head in 6 (worst 1.5 px, rounding), no frame without an eye. South walk arms: per frame, the arm pixels that can be told from their neighbours (a luma step of 14 or more across a material border, not counting the silhouette) were never below 7.
- **Measured (set means):** luma mean 63.5 (painted 63.0), luma std 32.5 (painted 36.9).
- Folder: `trials/0383/cycle6/`.

### Cycle 7

- **Audit top gaps:** bare thick legs under skirts, big pale shoes, no waist line, 80 colours per sprite against 43.
- **Changed:** tights (own colour, or skin) under skirts; dark shoes and soles; fewer shorts; a waist line and vertical arm/torso lines; depth-line threshold 3% to 1.2%; a final per-NPC re-quantise to 40 colours; tone compress 0.92.
- **Measured:** colours per frame 38 (painted about 43); luma std 37.6; profile eyes: none in the three NPCs whose long hair or cap covers the face side, steady in the others (no flicker).
- Folder: `trials/0383/cycle7/`.

### Cycle 8

- **Audit top gaps:** limbs wider than the painted ones (thick legs and arms read as padding), idle pose the same for all.
- **Changed:** the minimum limb widths in the generator lowered by about 15%, the recipe's arm floor lowered; brow, nose and mouth made a little darker so they show at 1x.
- **Measured against the painted references (set means, south view):** hip 14.8 px against 14.1, legs 23.0 against 23.7, luma mean 60.6 against 61.5, luma std 36.1 against 36.0, colours per sprite 38.7 against 43.3. Eyes: 5 of 80 consecutive pairs moved more than 1 px relative to the head (worst 1.5). South walk arms: at least 10 distinguishable interior arm pixels in every frame of every NPC.
- Folder: `trials/0383/cycle8/`.

### Cycle 9

- **Audit top gaps:** one idle pose for all; no cuff or collar lines.
- **Changed:** a pose layer over the idle clip (render side): weight on one leg, hands in front, one hand forward; cuff and collar lines in the finish.
- **Measured / judged on the pair sheets:** the leg presets read well; the hand presets are bad (elbows wide, thin arms like wings) and were rejected. 34 regions per 100 px against 55, luma std 37.9 (fixed set) against 39.8 painted.
- Folder: `trials/0383/cycle9/`.

### Cycle 10

- **Audit top gaps:** hand poses, 1-px structure, face contrast; and the long cap brim hid the eyes of the cap wearers in the south view.
- **Changed:** hand presets emptied (only relaxed and weight on one leg remain); the cap brim 0.13 to 0.07 and the short cap 0.075 to 0.06 with the rim raised.
- **Verified** (see `trials/0383/cycle10/audit.md`): hidden near-hand pixels under a bag 0.58 (fixed set, 5 NPCs, 300 frames) and 0.43 (fresh set, 7 NPCs, 420 frames), at most 0.35 px in one frame; eyes present in every south frame of the fixed set and move with the head (5 of 80 frame pairs moved more than 1 px, worst 1.6, rounding); arms in the south walk: at least 7 distinguishable interior arm pixels in every frame.
- **Measured (set means, south view, painted in brackets):** luma mean 60.6 (61.5), luma std 36.1 (36.0), colours per sprite 38.7 (43.3), hip 14.8 (14.1), legs 23.0 (23.7), shoulder 15.5 (16.9), head width 9.1 (10.3); regions per 100 px 34 (55).
- Folder: `trials/0383/cycle10/`.

**The Owner, after cycle 10 (2026-12-10):** much better overall, and much closer in volume and shading. Next 3 cycles (11 to 13), thorough reviews.

1. Poses are out of scope for now (Mixamo later, when needed). The walk animations come first.
2. The new palette is too muted: muddy and over-desaturated against the painted references. Keep the volume and shading, bring saturation back.
3. Faces still don't read as faces at 1x. The eyes still travel across the face during the walk.
4. Body proportions differ from the painted ones. No wider heads: some generated heads are already too wide. The painted "head width" probably measured hair or props (a camera), not the head.
5. Hair still reads as hats or helmets on almost every NPC: no volume. Hair casts no shadow on the face: no shade under the hairline or, for long hair, on the face sides and ears. No chin shadow either.
6. Add backpacks to the bag set at some point.
7. Question to answer: would rendering smaller (a smaller frame before the shrink), or a different render size, get closer to the painted route? That route shrinks a relatively small, high-quality painted image with the script.

**Cycle 11 (no poses; rigid head and face).** Poses dropped, all idle poses relaxed. The head and face are made once per clip and direction and copied into every frame at a whole-pixel shift, so the face is the same pixels in every frame. Measured the way a viewer sees it (eye position against the head outline, eye-pair shape): 91 of 200 frames had a different eye-pair shape before, 0 now; eye steps against the head outline 6 before, 0 now. Faces at 8x show the lit and shadow side, eyes, brow, nose. Render-size experiment: rendering at 4, 6 and 8.5 large pixels per game pixel gave the same metrics and near-identical sprites, so the render size is not the lever. Folder `trials/0383/cycle11/`, sub-folder `ksize`.

**Cycle 12 (proportions, chroma).** Measured on clean painted references with the game's head definition: painted head 9.9 tall and 8.7 wide, shoulders 16.9, hips 14.4. Earlier head-width numbers were polluted by hair and props. Heads not widened; shoulders wider; class chroma gains retuned (fixed set saturation: skin 0.46 against 0.46 painted, hair 0.46 against 0.49). The "purple hair" was a purple beanie; hat colours restricted. Folder `trials/0383/cycle12/`.

**Cycle 13 (hair, shade, backpacks).** Every own hair style gets volume and an uneven outline; hair shades the face (band under the hairline, sides) and the chin and neck get a darker band. Backpacks are in the fixed set (2 backpacks, 3 messenger bags); hidden near-side hands 0.0 px in the fixed and fresh sets. Shoulders match painted (16.6 against 16.9) but hips are now 3 px too wide and fresh-set heads too tall (12.5 against 9.9). Folder `trials/0383/cycle13/`.

**The Owner, after cycle 13 (2026-12-10):** overall worse. Next 3 cycles (14 to 16); fix as many faults per cycle as possible, never spread one fix over several cycles.

1. Walk frames show horizontal cuts across the middle of the sprites.
2. Faces still have all kinds of shapes and proportions, and their features don't read as human faces. The face shade is better, but some faces are so small that the eyes cover half the face.
3. The comparison method doesn't work: looking at the references doesn't tell the agent what reads as a face at pixel level. Find a better, measurable way to compare.
4. Haircuts are still bad and lack variety. Use hair meshes or references found online (free licences); a paid image call for hair references only if that fails.
5. Fix the other faults found in cycle 13 as well: hips and torso too wide, heads too tall in the fresh set, too many hats, pale patches and merged arms in the side view, blobby feet, the painted route's exact shrink not yet tried.

**Cycle 14 (cuts, face spec, hips).** The horizontal cuts in the walk frames came from the rigid head paste: it cleared more rows above the neck than the pasted head block covered, leaving up to 12 empty rows between head and body in some frames. Fixed, and an automatic check counts empty rows inside the figure per walk frame: 41 and 42 frames of 240 in cycles 11 and 13, 0 now in both sets. The face is now a measured spec taken from the painted references at 1x (face box 5 to 8 by 6 to 9 px, eyes 1 px at 0.52 to 0.67 of the skin, eye row, spacing, mouth, chin band), forced onto every generated head: every measure in range for all 20 NPCs and every frame; the eye pair is the same pixels in every frame. Three comparison signals were added: per-NPC spec conformance, FLIP between each generated head and its closest reference head (mean 0.32; reference against reference 0.30 to 0.52), and a blind swap-test sheet with a separate key. Hips are inside the reference range again (15.2 and 14.2 against 14.4 plus or minus 1). The painted route's exact shrink was tried on the fixed set: cleaner but loses the face and inner detail. Folder `trials/0383/cycle14/`.

**Cycle 15 (hair).** Real hair meshes from the MakeHuman asset packs (CC0 only: the system-assets pack and the hair01 pack; assets marked AGPL, CC-BY or with no licence line were left out) are fitted to each head. Twenty cuts are in the library: 9 for men (four short crops, afro, two crops and two variants) and 11 for women (bobs with and without bangs, long, long cut at the shoulders, braid, ponytail, pixie). The fixed set takes 8 mesh cuts; hats are 2 of 10 (20 percent) in the fixed set and 0 of 10 in a fresh set; one bald man in the fresh draw. All face-spec, cut, eye-shape and hidden-hand checks still pass. The hair has volume and an outline that is not a cap, but the heads got about 1 px too wide and 1 px too short against the reference head definition. Folder `trials/0383/cycle15/`; licences per asset in `notes.md`.

**Cycle 16 (leftover faults, final checks).** Skirt wearers get tights instead of bare legs, soles and shoes are dark (no white or grey boots), dark arms against a dark torso get a lighter rim, arms are held closer to the body, and an eye pixel can no longer fall outside the face box. Final numbers over both sets (10 NPCs each, 240 walk frames each): cut check 0 and 0; face-spec conformance 1.00 for all 20 NPCs with correct eye pixels in every frame; eye-pair shape changes 0; hidden near-side hands under bags 0.26 and 0.0 px in total; hips 15.0 against 14.4 (range 13.4 to 15.4); hats 2 of 10 (fixed) and 0 of 10 (fresh). Still off: head width 9.6 and 10.2 against 8.7 (the MakeHuman hair is wide), shoulders 1.4 px narrow, the face is one flat box under every cut, the foot shape is a blob. Folder `trials/0383/cycle16/`.

**The Owner, after cycle 16 (2026-12-11):** before any painted heads, fix the head shapes: all heads look deformed in the last iterations.

**Cycle 17 (head shapes).** Where it broke: the head outline had a painted-like profile in cycles 10 to 14 (width over height 0.91 to 0.92 against 0.87 painted, a round crown); cycle 14's stamped face box made the faces flat squares; cycle 15's mesh hair made the head too wide (10.4 px against 9.0), too short and flat on top (top row 6.8 px against 3.9), and cycle 16 kept it. The bare 3D head was a little too short and wide (width over height 1.01). Changes: a longer, narrower head and thinner neck; mesh hair with a rounded crown close to the skull and the front of the face cut free; the face box dropped, so the features sit on the head's own face skin; skin tones drawn stratified in the random set. Means now: head 9.7 and 10.3 px tall, 8.2 and 8.8 wide, width over height 0.87 and 0.86 against 10.4, 9.0 and 0.87 painted; per-NPC spread is wider than in cycle 13 (width/height inside 0.75 to 1.0 for 6 and 7 of 10). Cuts 0, eye-shape changes 0, FLIP 0.306 (best so far). The face spec now passes in 7 and 6 of 30 sequences (natural faces are shorter than the old box), and faces are small under fringes. Folder `trials/0383/cycle17/`.

**Cycle 18 (the combination).** Cycle 17's mesh hair gave tall domes that read as hats and its faces shrank under the hair, so it was set back: the head mesh, own hair meshes, hair-on-face shade, chin band, rigid head and mesh-patch face are as in cycle 13, and mesh hair and stamped faces are no longer used. Kept from later cycles: the cut fix, hip and shoulder balance, tights under skirts, dark soles, the dark-arm rim, at most 20 percent hats, bald about 10 percent of men, hidden hands near 0, and stratified skin tones (fresh garments drawn mostly from saturated colours, saturation 0.27 against 0.28 painted). Head means (height, width, width over height), painted 10.4, 9.0, 0.87: fixed set 10.0, 9.3, 0.93 (width in range for 9 of 10, width over height 0.75 to 1.0 for 8 of 10); fresh set 9.5, 8.8, 0.93 for the 8 heads that can be measured (long hair hides the narrowing in the other 2). Cuts 0, eye-shape changes 0, hidden hands 0.3 px in total. Folder `trials/0383/cycle18/`.

**The Owner, after cycle 18 (2026-12-11):** before a full painted-head library, test painted heads on 3 to 4 NPCs first, to keep the cost small until the approach is proven.

**Cycle 19, phase 1 (painted heads on 4 NPCs).** Prepared with nothing sent: four NPCs of the cycle 18 fixed set that cover the range (a man with a short cut and beard, a woman with long hair, a dark-skinned woman, an older grey-haired man); one temporary Prop `prop.trial_heads` (deleted with the `trial_tex_*` Props at the end); one pending GPT Image call for 12 heads (4 people by south, east and north) on a transparent background, 1536 x 1024 medium, estimated $0.10, with the approved painted NPC sheet as the style reference and a layout guide of the 3D heads. Waiting for the Owner's approval. Phase 2 (cut, shrink by the painted route to the cycle 18 head size, neck colour match, rigid paste) runs after it. Folder `trials/0383/cycle19/`.

**Cycle 19, phase 2 (painted heads on 4 NPCs).** The Owner approved the one pending call (12 heads, 4 people by south, east and north, one transparent 1536 x 1024 sheet); it cost $0.061 against an estimate of $0.098. The sheet was usable: 12 separate heads in the right grid and directions, each matching its NPC, in the painted style. Heads were shrunk by the painted route (premultiplied Lanczos, 24 colours, the 3D outline colour on the edge) to the cycle 18 head size per NPC, with the neck's skin matched to the body, and pasted rigidly per clip and direction at the body's head position. Results on the 4 NPCs: cut check 0 of 96 walk frames, pasted head pixels identical in every frame of a clip (eye shape and step 0), head height 10.5 and width 10.2 against painted 10.4 and 9.0, FLIP to the closest painted head 0.346 against 0.339 for the 3D heads (no gain on that metric). Hair, beard, age and skin read as painted; faces are still blotches at 1x because the source heads are about 190 px tall and shrink about 19 times, twice the painted route's factor. Folder `trials/0383/cycle19/`.

**The Owner, after cycle 19 (2026-12-11):** not impressed so far. A few female faces came out well, but other faces don't read as faces at all and look stretched, and the side views show heads in all kinds of wrong shapes. A second test call is approved to prepare, kept small.

**Cycle 20, phase 1 (a second, small painted-head call).** Before spending again, the first sheet was composited again with one uniform shrink factor per NPC and no clipping of the painted head, to see how much of the stretched look was ours: the heads are now in natural proportion and the side views keep more of their nose and chin, but faces are still blotches at 1x, so the rest comes from the sheet (heads about 190 px tall, shrunk about 19 times). The second call is prepared and waits for the Owner: the same four people, one 1024 x 768 transparent sheet (4 people by front, side and back), heads about 90 px tall so the shrink is about 9 times like the painted route, the camera 35 degrees down, a real profile and natural head shape asked for, a fully clear background; estimate $0.06. Folder `trials/0383/cycle20/`.

**Cycle 20, phase 2 (the second painted-head call).** The Owner approved it; it cost $0.052. The sheet was much better than the first: 12 separate heads in the right grid, the camera looking down, natural head shapes and real profiles, each matching its person. Heads came out about 125 px tall, not 90, so the shrink is about 12 times; the returned alpha has a faint haze (7 percent of pixels at alpha 1 to 8) that is cleaned by cutting alpha below 40. Composited with one uniform factor per NPC, the chin found automatically from the profile, no clipping, the outline closed, the head pasted rigidly with the body's bob: cut check 0, pasted head identical in every frame, FLIP to the closest painted head 0.336 against 0.339 for the 3D heads (no gain), distinct face features per head about 2.0 against 2.9 painted. Hair, beard, age and skin read as painted; faces and profiles remain a few pixels of noise at 1x. Folder `trials/0383/cycle20/`.

**Cycle 21, phase 1 (a dense-grid painted-head call).** GPT Image draws heads larger than asked (190 px and 125 px for 140 and 90 asked), so the last test forces the size with the cell: one 1024 x 768 transparent sheet of 40 small busts, 8 people by 5 views (front, front three-quarter, profile, back three-quarter, back) in cells 128 px wide, so a head cannot exceed about 100 px and the shrink to the painted head height is about 9 times. The four people of the earlier calls plus four more from the fixed set; camera 35 degrees down, natural shapes, real profiles and a fully clear background asked for, with a guide image of the 3D heads in the same grid. Waiting for the Owner's approval; estimate $0.06. Folder `trials/0383/cycle21/`.

**Cycle 21, phase 2 (the dense-grid painted-head call).** The Owner approved it; it cost $0.053. One 1024 x 768 sheet gave 40 usable heads: 8 people by 5 views (front, front three-quarter, profile, back three-quarter, back), every cell filled, the camera looking down, natural head shapes and real profiles, each matching its person. The cells forced the heads to 77 to 85 px, so the shrink to a painted-size head is about 8 times; the returned alpha is a haze over the whole background (52 percent of pixels at alpha 1 to 8) and was cleaned by cutting alpha below 40. Composited as before for all 8 people (uniform factor, chin found automatically from the profile with one fallback for a flat cap, rigid paste with the body's bob, 3D skin matched): cut check 0 of 192 walk frames, pasted heads identical in every frame, head height 10.8 and width 9.6 against painted 10.4 and 9.0, distinct face features per head 2.6 against 2.9 painted (cycle 20: 2.0), FLIP to the closest painted head 0.345 against 0.328 for the 3D heads (no gain). Hair, profile shapes and diagonals are better than the 3D heads; front faces are about as readable as the 3D ones, not clearly better. Folder `trials/0383/cycle21/`.

**The Owner, after cycle 21 (2026-12-11):** the painted-head composites are the worst result of the trial: heads out of proportion to necks and bodies, stray pixels not joined to the body, distorted heads (worst in side views) where the head is cut off mid-way and shoulders or another head start. Decision: stop this direction. Faces or heads stamped from generated images do not work. The best state is cycle 18 (3D heads).

## Result (2026-12-13)

**Cycles 22 to 27: the 3D route for the one customisable character.** After the Owner moved the generated NPCs to
the painted route, the generator was kept only for the main character: two shared bases (male, female) with
customisable skin, hair colour, haircut, clothes and held items. Six cycles changed many things at once and were
steered by checks (tone counts, row widths, sameness) that passed while the look got worse: faces stayed unreadable,
short cuts read as hats, trousers looked dirty, and the replacement MakeHuman bodies were worse than the first bases.
The Owner stopped the 3D route. The lesson: one or two changes per test, each judged by eye against the best result
so far, regressions reverted; a passing check is not progress.

**The painted route, approved by the Owner.** The main character is now made the way the painted figures are:
- **Bases from GPT Image.** One transparent 2048 x 1536 sheet of a bare man and woman in plain underwear, front,
  side and back. Reference 1 is a pose guide of grey proportion mannequins at x8; reference 2 the approved style
  sheet. Without the pose guide the first call painted heads too small (6–7 px after the shrink against 9–10).
- **Shrink.** Glow cut at alpha 230, then the faithful shrink to 40 colours at each view's own scale (man 52 px,
  woman 50 px, heads 10–11 by 9). The underwear is swapped to a placeholder hue for the shrink so the eyes stay dark,
  and the sub-pixel shift with a symmetric face is picked by eye.
- **PixelLab.** A v3 character per base from its three stills, 8 directions, high top-down. Hair and clothes are
  equipment items (6 generations each, recolours free); walk and run come from PixelLab's 8-frame templates (24
  generations per base and animation). Putting the items on an animation costs about 19 generations per item:
  walk 96 + 126, run 118 + 144. A recolour made after that carries the animation frames; one made before carries
  none. All directions of one animation share its motion settings, so a template's pose can't be changed for one
  direction: the run's front views keep a foreshortened knee, which the Owner accepted.
- **A local build script** cleans each item layer (specks under 3 px, off-colour pixels, a 1 px outline where an item
  sticks out, leftover underwear filled) and maps skin and hair by lightness onto the target project's 4-tone ramps,
  so an in-engine palette swap gives every skin and hair colour (3 x 3 checked, clean in every direction).
- **Output:** two bases, four outfits, walk and run in 8 directions, every frame checked at x3 and as a GIF.

**Spend:** GPT Image $0.14 (two calls). PixelLab about 690 generations: 10 for a stopped PixelLab-first try, 3 for
the bases, 78 for items, 96 for animations, 18 for a run re-roll, 484 for putting the items on walk and run.

**What moves out of Kiripix.** The outputs and the build script stay in the Owner's private art repo; bringing them
into the target project, and the rest of the character's animations, is that project's work. No Kiripix code
changed. The trial folders were deleted on 2026-12-13, so the folder paths above no longer exist; the trial Props
are for the Owner to delete with `kiripix delete`.
