---
status: dropped
milestone: M7
agent: character-pipeline
type: trial
---

# M7: trial: clips from outside Mixamo, retargeted in AnimStudio

Spec §6.3 (`rig`, `clips`; "A character made from a base"), §2 ("Animation comes from 3D (Blender and Mixamo clips) or is
imported"). The Owner, 2026-12-01: Mixamo's list of animations is too small for the game's needs. Prototype code stays in the
session scratchpad or the Owner's private art repo, never under `kiripix/` or `backlog/` (the repo is public: no game names,
assets or trial outputs). Nothing in the art Project is written except through Kiripix Commands.

## The idea

[AnimStudio](https://github.com/Sheggyb/AnimStudio) (AGPL-3.0; created 2026-10, very young: check it still runs) is a
browser tool that loads a rigged `.glb` and **retargets animations onto that character's own skeleton**: Mixamo FBX (no upload
of the character to Mixamo), the **Quaternius Universal Animation Library 1 and 2** (CC0, shipped in its `animations/`), and
`.bvh` motion capture (CMU, Truebones, Rokoko). It also adjusts a move to the body (*Keep head level* for big heads, *Plant
feet*, *Fix foot sliding*, loop checks, an edit layer on top) and exports a `.glb` on the character's skeleton. The AGPL covers
its code, not what it exports.

If its export keeps the base's bone names and rest pose, a clip from it is just a clip source: `import --role clip-source`
already takes `.glb`, and the `rig` rule (every bone of the base's `rig.json`, by exact name, under the same parent) is met by
construction. Kiripix would need no retargeting of its own.

Other sources to keep in mind (not tried here unless AnimStudio fails): [Mesh2Motion](https://mesh2motion.org/) (open source,
rigs and animates in the browser), the Cinevva animation tool (260 CC0 moves, Quaternius and MakeHuman packs), and text-to-motion
models (HY-Motion 1.0, NVIDIA Kimodo: licences unresolved). Bandai Namco's dataset and AMASS are non-commercial: don't use them.

## What to do

0. **Licences, first, recorded here.** Read upstream, not second-hand: Quaternius UAL 1 and 2 (expected CC0), the CMU
   Motion Capture Database's terms (reported free for any use, raw data not resold), AnimStudio's AGPL (it is run as a tool;
   no line of it goes into Kiripix). Stop and ask the Owner if any source isn't clear for a commercial game.
1. **Run AnimStudio** from a clone in the scratchpad (its `start.bat`). Say whether its retarget can run without the GUI
   (its `tools/` scripts, a Node entry point) so an agent could drive it later, or only by hand.
2. **The character.** Take the Owner's base character built by the Project's generator (the one the current clips were
   made for), as `.glb` on its base skeleton: the generator's own `.glb`, or one exported from its `model.blend` into the
   scratchpad. Load it in AnimStudio and record what it does to the skeleton: bone names, parents, rest pose, bone rolls, any
   bone it adds or renames. **If the exported `.glb` doesn't keep the base's bones by name and parent, stop and report**: that
   decides the trial.
3. **The clips** (5, about the Owner's time per clip recorded):
   - `idle` and `walk` from Quaternius UAL, to compare with today's Mixamo `idle` and `walk` on the same character;
   - two moves Mixamo lacks or does badly that the game needs (**the Owner picks them** from UAL's list; propose four
     candidates from it first);
   - one CMU `.bvh` (a walk or a gesture) to test the mocap path, cleaned in AnimStudio (foot sliding, loop).
   Export each from AnimStudio as `.glb` on the character's skeleton, tagged *In Place* for travelling moves.
4. **Into Kiripix, Commands only.** A scratch character `trial_ual_clips` made from the same base (`new character ... --base`),
   each export added with `import --role clip-source`, one `clip` Decision each (`decide <id> clips`), then `run --all` through
   `sheet`. Record every finding: `rig.base_mismatch`, `clips.source_missing`, the root-motion and foot-plant figures `clips`
   writes, the sheet's pivot drift. Remove the scratch character when the trial ends (`kiripix` Commands only) and list it in the
   Result.
5. **Check the round trip on a known clip.** Load one of today's Mixamo clip sources into AnimStudio unchanged, export it, import
   it as a second clip source, and render both: differing pixels per frame at game size (0 is the hope). That separates the
   retarget's own error from the source motion's.
6. **Measure** on the game-size frames (s, e, n; and every direction for one clip): foot sliding (the planted foot's pixel drift per
   contact), pivot drift, limbs through the body, the head's size and position against today's clips, and whether the move
   reads at game size.

## What to record, in this ticket

- The licences found (step 0), with links.
- What AnimStudio does to the skeleton (step 2), and whether the retarget can run without the GUI.
- The round-trip difference (step 5).
- Per clip: source, AnimStudio adjustments used, Kiripix findings, the measures of step 6, the Owner's minutes.
- A sheet for the Owner, enlarged 4x (nearest), each panel captioned with clip, source and direction: today's Mixamo `idle` and
  `walk` beside the UAL ones, the two new moves, the CMU clip. Kept in the scratchpad or the art repo; its full path given here.
- A recommendation: go (with follow-up tickets, for example a `clips` source that is an AnimStudio export, a note in the spec's
  `clips` row, a Project clip library of CC0 moves shared by every base), or no-go and why, and whether Mesh2Motion or a
  Blender-side retarget should be tried instead.

## Notes

- No API, no money: everything here is free and local.
- Don't change `rig` or `clips` for the trial. If an AnimStudio export needs a change in Kiripix to import, say what, and stop
  there; the change is a follow-up ticket.

## Acceptance criteria

- [ ] Step 0's licences recorded; nothing used that isn't clear for a commercial game.
- [ ] The table, the round-trip figure, the sheet and the recommendation above, with the Owner's go or no-go recorded.
- [ ] The scratch character removed, and nothing of the trial left under `kiripix/` or `backlog/`.

## Closed (2026-12-13)

Dropped by the Owner after [0383](0383-m7-gpt-painted-character-textures-trial.md): characters are no longer rendered from 3D Models; their animations come from PixelLab, so 3D clips from outside Mixamo are not needed.
