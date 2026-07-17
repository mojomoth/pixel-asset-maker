# Validation contract

## Geometry

- Fix the orthographic camera yaw at 45 degrees and elevation at 30 degrees.
- Derive the screen ground-axis angle as `atan(sin(30 degrees)) = 26.565051 degrees` and rasterize it as a 2:1 staircase.
- Use a plus/minus 4-degree visual tolerance at requested size 32 and plus/minus 2 degrees at requested sizes 48 and above.
- Rasterize every tile with a 2-horizontal-by-1-vertical staircase.
- Use four opaque pixels at the top and bottom caps.
- Compose footprint cells with `x=(column-row)*tile_width/2` and `y=(column+row)*tile_height/2`.
- Place the footprint at the horizontal center and bottom of the square sprite canvas.
- Initially align the subject's lowest opaque row to the footprint centerline.
- Define contact pixels as opaque pixels in the lowest `max(2, tile_height/8)` subject rows.
- Require every contact pixel to fall inside the filled footprint mask.
- Translate the complete sprite downward one pixel at a time while every contact pixel remains inside both the ground mask and the tile mask.
- Stop at the maximum safe offset and require `downshift_slack_pixels` to equal zero.
- Report the remaining distance from the lowest sprite pixel to the tile's bottom point. Do not force that distance to zero when doing so would cross a side boundary.
- Estimate the projected ground envelope from the connected lower 25 percent of the subject alpha.
- Uniformly project that envelope into the declared tile shape and target 90 percent of the guide width and depth.
- Accept width and depth coverage only in the inclusive 85-95 percent range.
- Require the ground center to be within 1 pixel for 32x16 tiles or 2 pixels for 64x32 tiles.
- Expand the square canvas by 16-pixel increments when ratio-preserving scale needs more room.

## Raster and color

- Require RGBA PNG output at the declared native canvas size.
- Require alpha values to be exactly 0 or 255.
- Exclude transparent pixels and require no more than 16 opaque RGB colors.
- Derive one palette from the largest profile and apply it without dithering to all profiles.
- Resize only with nearest-neighbor sampling.

## Candidate loss

Compare attempts lexicographically in this order:

1. projection review failure
2. hard failure count
3. ground coverage distance from 90 percent
4. ground center error
5. remaining safe downshift pixels
6. bottom-point gap
7. contact or ground-mask pixels outside the footprint
8. fractional-alpha pixels
9. colors beyond the 16-color budget
10. isolated opaque pixel count

Keep a new attempt only when the tuple is smaller. `finalize` stages deterministic passes but does not publish them. `approve` promotes only when the source remains recognizable and the observed projection is within the requested-size tolerance.
