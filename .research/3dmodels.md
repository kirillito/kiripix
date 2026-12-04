Yes—but I think the key distinction is that you're not really looking for a character generator, you're looking for an automated character-production pipeline.

Your pipeline is roughly:










1. Base character
Reusable mesh, preferably modular and license-friendly












2. Procedural customization
Body, face, hair, clothing, accessories, materials, proportions












3. Rigging & animation
Rig, animation library, retargeting, poses












4. Sprite rendering
Consistent camera, lighting, resolution, directional views, animation frames, transparent backgrounds


I suspect the biggest problem with your current Quaternius → Blender → Mixamo → sprite pipeline isn't necessarily the character model itself. It's the final sprite-rendering stage—the camera, resolution, lighting, silhouette, animation frame consistency, and how the 3D render is translated into pixel art.

There are some open-source projects worth investigating, though not all solve the complete pipeline.
The projects I would investigate
1. SpriteForge — closest match to your sprite problem






















10















My first recommendation
SpriteForge
GitHub repositoryThis is probably the most directly relevant project for improving your current pipeline.

It takes an animated 3D model and lets you control:
- Camera directions (up to 26 preset directions, plus custom angles)
- Lighting
- Pixel-art style
- Palette restrictions
- Shading steps
- Outlines
- Smoothing
- Animation frames
One particularly important feature is that it maintains a shared palette across frames and directions, helping prevent color flickering when characters animate or rotate.

It uses Blender in the background, exports individual frames or sprite sheets, and has a built-in rendering workflow rather than requiring you to manually work inside Blender.

Why I think it matters for your project:

You already have AI agents constructing characters. Instead of having your agents reinvent the sprite renderer, you could investigate using SpriteForge as your rendering backend—or use its code as a reference for a dedicated renderer your agents can call.

It's early-stage software (0.9), Windows-tested, and GPL-3.0, so I would check how easy it is to automate and whether its license works with how you distribute your tools. 

GitHub


2. framemill — automated sprite-sheet production






















7














GitHub repositoryThis is a more pipeline-oriented tool for turning rigged models into game-ready sprite sheets.

It supports:
- FBX, GLB, glTF, OBJ
- 1, 4, 8 or 16 directions
- Configurable frame counts
- Mixamo-oriented presets
- Camera framing and scale controls
- Animation sampling and root-motion removal
- Lighting and color adjustments
- Dithering and palette processing
- PNG, TGA and BMP
- CLI rendering
Its CLI is particularly interesting for your coding-agent setup:
framemill render walk.fbx -o hero --preset mixamo --angles 8 --frames 8 --format png,tga


It also supports portable render recipes, which are useful for reproducibility across a large cast.

Unlike SpriteForge, this seems oriented more toward predictable production output than experimenting with the artistic pixel treatment.

Why I think it matters:

Your agents could generate a character, invoke framemill with a standardized rendering configuration, and get predictable output without having to write the sprite-sheet rendering logic themselves.

It supports Windows, macOS and Linux, and is GPL-3.0. 

GitHub


3. Ducz CharacterCreator — specifically built around Quaternius














GitHub repositoryThis one is unusually relevant to what you are doing because it already uses Quaternius modular character assets.

It's a browser-based Three.js character builder that includes:
- Modular heads, bodies, legs and feet
- 21 outfits
- Accessories
- Material recoloring
- Shared skeleton
- 24 built-in animations
- Rigged GLB export
- JSON-based character definitions
It uses the Ultimate Modular Characters and Ultimate Modular Women packs.

Why it's interesting:

You might be duplicating work that this project has already done—particularly the modular assembly, skeleton compatibility, material handling, and character-definition schema.

Rather than simply using it as a finished product, I'd inspect its architecture and potentially adapt the character assembly system to your own agent-driven pipeline.

It is MIT-licensed, and its source assets are credited as CC0. 

GitHub


4. AnimStudio — an alternative to your Mixamo animation workflow














GitHub repositoryThis is a browser-based character animation studio.

It allows you to:
- Load GLB characters
- Add a skeleton to models that don't have one
- Import Mixamo animation packs
- Import Quaternius animation packs
- Import BVH motion capture
- Modify animations
- Export game-ready GLB
It is not a sprite generator, but could be useful for the animation portion of your pipeline if you want to automate more of the process or avoid depending entirely on Mixamo.

It's AGPL-3.0. 

GitHub

5. MakeHuman + MPFB — procedural human character generation






















9














Projects
- MakeHuman Community
- MPFB2 (Blender add-on)
If your objective is to generate an unlimited number of different human NPCs, this is one of the more established open-source foundations.

MakeHuman provides parametric humans with extensive customization:
- Body shape and proportions
- Face shape
- Age-related appearance
- Skin
- Hair
- Clothing
- Rigging
MPFB lets you work with MakeHuman functionality directly in Blender, which is especially useful for scripted generation.






















5











The advantage over Quaternius is that you aren't limited to swapping predefined mesh parts. You can modify actual proportions and morph parameters, potentially generating characters who genuinely look different from one another.

The downside: MakeHuman tends toward realistic human anatomy and appearance. If you're targeting stylized RPG sprites, you'd probably need to establish your own stylization pass, materials, proportions, lighting, and rendering.

I would use this if your character diversity problem is more important than maintaining a particular low-poly aesthetic.

6. Ara 3D Gen — an entire open-source character ecosystem














GitHub repository · Website

This is an interesting newer project that combines character creation, animation and export.

It offers:
- Procedural human character creation
- Body and face customization
- Clothing, hair and accessories
- A large library of animations
- GLB, FBX and OBJ export
- Character generation from code or an AI assistant
- MIT-licensed code and CC0 character assets
It is more of a complete character creation platform than a sprite pipeline, but could potentially be used as a foundation for your agents to create characters before handing them off to Blender for rendering.

It seems particularly interesting for automated NPC creation because its architecture aims to support programmatic character generation, rather than just manual creation through a GUI. 

GitHub


7. codex-to-2d-sprites — remarkably close to an AI-agent workflow





































GitHub repositoryThis is worth checking even though it isn't a character-creator platform.

It's an open-source Codex skill that automates a pipeline involving:
- 3D character models
- Rigging
- Mixamo motion
- Blender multi-direction rendering
- Sprite refinement with image generation
- Visual QA
It supports 4- and 8-direction animation and actions like idle, walk, run, roll and jump.

The important difference from your pipeline is that it incorporates a refinement and quality-assurance stage, not just a 3D render followed by sprite export.

This is closer to the way you are building your own system: an agent controls the tools, examines intermediate outputs, identifies visual defects, and iterates.

However, it still doesn't provide the complete procedural character creator you're looking for, and it requires access to an image-generation tool for its refinement stage. 

GitHub

Other tools specifically focused on 3D → sprite conversion
There are several smaller projects worth examining, even if they aren't complete character generators.










3D_to_SpriteSheet
GitHubSimple Blender 4.5 add-on that converts rendered animation frames into sprite sheets. Minimal, but potentially useful for adapting into your own Blender automation.













game-asset-pipeline
GitHubAn automated Blender/Python 3D-to-sprite pipeline with a Godot validation harness. I particularly like the emphasis on detecting defects such as floating feet, inconsistent brightness and visual problems that only become obvious in-game.













glbTo2d
GitHubA deterministic pipeline for turning animated GLB models into sprite sheets, with Blender rendering and a viewer for inspecting the results.













Voxel Sprite Cruncher
GitHubA local Blender-to-sprite-sheet pipeline with color, normal and material-ID rendering modes, plus toon lighting and sprite processing.



These are more focused on the rendering problem than character generation. 

GitHub+3


What I think you should actually do
I wouldn't replace your entire pipeline yet. I think your existing approach is fundamentally sound.

Instead, I would experiment with a few combinations:
Pipeline A — improve what you have
Lowest effort

Quaternius → Blender customization → Mixamo → SpriteForge
Test whether the quality problem is mostly rendering, pixel processing, camera setup, lighting or sprite size.
Pipeline B — fully automated production
Best for coding agents

Quaternius → Blender Python → Mixamo animations → framemill CLI → automated QA
Consistent, reproducible output. Agents can generate hundreds of characters with standardized settings.
Pipeline C — maximize character diversity
Best for generating unique NPCs

MakeHuman/MPFB → procedural morphing → clothing → rig → animation → Blender sprite rendering
Much more flexibility in facial features, body shapes and proportions than simply combining modular pieces.
Pipeline D — agent-first
Most aligned with your project

Character brief → coding agent → procedural Blender character → animation → SpriteForge-style renderer → visual QA agent → final sprite sheets
Use existing tools as building blocks, with your own orchestration, character schema and validation system.
Why your sprites may look bad
This is probably worth investigating before you abandon Quaternius.

If your output looks muddy, generic, or lacks the visual clarity of actual pixel-art sprites, there are several common problems:










Poor downsampling
Rendering directly at tiny sprite resolution destroys detail and produces muddy pixels.










Weak silhouette
3D models often have subtle details that disappear at small sizes. Shape and readability matter more.










Inconsistent color palette
Independent frame rendering causes lighting and color changes throughout animations.










Wrong camera and lighting
Perspective, shadows, camera angle and lighting can make a good model look terrible as a sprite.

For example, rather than rendering a character at 64 × 64 and accepting the result, I'd test:
1. Render at 256 × 256 or 512 × 512.
2. Use a fixed orthographic camera and fixed character framing.
3. Use deliberately designed stylized lighting rather than default realistic lighting.
4. Downsample using a controlled algorithm.
5. Apply palette reduction and optional outlines.
6. Keep a shared palette and consistent lighting across all frames.
7. Test the resulting sprite in the actual game at native resolution.
The last point is extremely important. A sprite that looks beautiful zoomed in can be completely unreadable at the size it actually appears in your game.

My shortlist
Project	What I'd use it for	Priority
SpriteForge	Sprite quality and rendering experimentation	Highest
framemill	Automated sprite rendering pipeline	Highest
Ducz CharacterCreator	Quaternius modular character construction	Highest
MPFB2	Procedural human variation	High
AnimStudio	Animation pipeline	Medium
codex-to-2d-sprites	Agent orchestration and visual QA ideas	High

My biggest recommendation: look at SpriteForge first, then framemill. I think you may be much closer to solving the problem than you realize. Your character-generation system may be perfectly adequate; you might just need a better final rendering pipeline.

If you want, I can do a deeper investigation specifically into open-source AI-agent character pipelines—including projects that procedurally generate the 3D character, clothing, hair, facial variation, rigging, and animations, rather than just converting existing models into sprites.


Animation research
Animation sources besides Mixamo
Usable for a commercial game:

[Quaternius Universal Animation Library (CC0)](https://quaternius.itch.io/universal-animation-library): 120+ clips in FBX, glTF and .blend. I'd try this first, since the licence is CC0 and it's game-oriented.
[Mesh2Motion](https://mesh2motion.org/): an open-source Mixamo alternative that runs in the browser (rigging and animation, exports GLB or FBX).
[Cinevva animation tool](https://app.cinevva.com/tools/animations): 260 CC0 motions and 99 poses, drawn from Quaternius and the MakeHuman packs, retargeted onto your GLB or FBX.
CMU motion capture database: about 2,500 BVH clips, free for any use as far as I know. It's raw mocap, so it needs cleanup and retargeting. I didn't confirm the licence in this search.
AI text-to-motion: HY-Motion 1.0 from Tencent has a community FBX converter, but sources disagree on its licence. Kimodo from NVIDIA has Apache-2.0 code, but its model weights come under NVIDIA licences. Check both licences before relying on them.