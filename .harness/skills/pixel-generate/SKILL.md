---
name: pixel-generate
description: Convert a local reference image into validated isometric pixel-art game assets with a 45-degree camera yaw, 30-degree camera elevation, 32x16 or 64x32 tile footprints, 85-95 percent ground coverage, native 32/48/64-or-larger canvases, a shared indexed 16-color palette, and an autoresearch-style regenerate/evaluate/keep loop. Use when the user invokes /pixel-generate, requests isometric pixel sprites from reference images, or needs projection, tile coverage, palette, alpha, and pixel-grid validation for game assets.
---

# Pixel Generate

Create isometric game sprites from a reference image while keeping the evaluator immutable.

## Run the workflow

1. Locate the workspace root and read `.harness/guardrails.yaml`.
2. Run the guide generator before processing the first asset:

   ```bash
   python3 .harness/skills/pixel-generate/scripts/pixel_harness.py guides
   ```

3. Inspect the source visually and with the deterministic inspector:

   ```bash
   python3 .harness/skills/pixel-generate/scripts/pixel_harness.py inspect <source>
   ```

4. Treat the source as a reference image and the matching `*-cage.png` as the projection reference. Generate one large candidate on a perfectly flat `#ff00ff` background. Preserve the subject silhouette, material, major colors, and recognizable details. Fix the orthographic camera at yaw 45 degrees and elevation 30 degrees so the ground axes use a 2:1 pixel staircase. Show balanced left and right faces, no cast shadow, no text, and no watermark.
5. Remove the chroma key with the installed imagegen helper. Do not edit the source:

   ```bash
   python "${CODEX_HOME:-$HOME/.codex}/skills/.system/imagegen/scripts/remove_chroma_key.py" \
     --input <candidate> --out <candidate-alpha.png> --auto-key border \
     --soft-matte --transparent-threshold 12 --opaque-threshold 220 --despill
   ```

6. Finalize and stage the candidate:

   ```bash
   python3 .harness/skills/pixel-generate/scripts/pixel_harness.py finalize \
     <source> <candidate-alpha.png> --footprint auto --sizes 32,48,64 --attempt 1
   ```

7. Inspect each `preview-grid.png`, `ground-footprint.png`, and projection cage against the source. Require recognizable subject identity, yaw 45 degrees, elevation 30 degrees, balanced side visibility, and ground width/depth coverage between 85 and 95 percent.
8. If the visual inspection passes, record the observed projection, approve the stage, and promote it:

   ```bash
   python3 .harness/skills/pixel-generate/scripts/pixel_harness.py approve \
     <staged-directory> --prompt-file <final-prompt.txt> --projection-pass \
     --observed-yaw 45 --observed-elevation 30
   ```

9. If deterministic validation or visual inspection fails, read the emitted violations, change only the candidate prompt/crop/anchor treatment, and generate the next attempt. Keep a candidate only when its lexicographic score improves. Stop at five attempts.
10. Return only an accepted and visually approved asset directory under `assets/pixel/`. Keep rejected evidence under `.harness/runs/`.

## Apply defaults

- Interpret `auto` as a conservative `1x1` footprint for an isolated object. Require an explicit footprint for known buildings, rooms, or elongated map objects.
- Generate 32, 48, and 64 profiles in one invocation.
- Use 32x16 tiles below 64 pixels and 64x32 tiles at 64 pixels or above.
- Keep yaw 45 degrees and elevation 30 degrees immutable. The resulting screen ground axes are plus/minus 26.565 degrees and must retain exact 2:1 pixel staircases.
- Estimate the ground projection from the connected lower 25 percent of the candidate. Scale it to a 90 percent target and accept only 85-95 percent width and depth coverage.
- Expand the square canvas to the next 16-pixel multiple when the footprint or ratio-preserving subject does not fit. Never shrink the tile or distort the source proportions to satisfy coverage.
- Count transparent pixels outside the palette and share at most 16 opaque colors across every profile.
- Center the ground mask on the footprint, then move the complete sprite downward until one additional pixel would make its contact band cross the ground mask or tile side. Record zero remaining downshift slack as a hard requirement.
- Keep every contact and ground-mask pixel inside the tile. Accept a non-zero bottom-point gap only when the narrowing tile sides prevent another safe downward pixel.
- Never use bilinear, bicubic, antialiased, or fractional-alpha output.
- Keep deterministic passes under `.harness/runs/` until projection review passes. Do not overwrite an existing accepted asset directory; promote to a `-vN` sibling.

## Read detailed rules

Read [references/validation.md](references/validation.md) when diagnosing a failed candidate or changing validation behavior.
