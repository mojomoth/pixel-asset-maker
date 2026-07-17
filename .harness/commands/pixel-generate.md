---
command: /pixel-generate
skill: pixel-generate
arguments: "<source-image> [--footprint auto|1x1|2x1|1x2|2x2] [--sizes 32,48,64] [--max-attempts 5]"
---

Invoke `.harness/skills/pixel-generate/SKILL.md` and follow it exactly.

Defaults:

- `--footprint auto`
- `--sizes 32,48,64`
- `--max-attempts 5`
- output root `assets/pixel/`

Keep deterministic passes staged under `.harness/runs/`. Publish only after an explicit 45-degree yaw and 30-degree elevation review passes. Reject a run that has no accepted schema-v2 manifest. Report the accepted directory and the final prompt.
