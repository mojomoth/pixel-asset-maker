#!/usr/bin/env python3
"""Deterministic guide, pixelization, composition, and validation harness."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence

from PIL import Image, ImageChops, ImageDraw


SCRIPT_PATH = Path(__file__).resolve()
WORKSPACE = SCRIPT_PATH.parents[4]
GUARDRAILS_PATH = WORKSPACE / ".harness" / "guardrails.yaml"


def load_guardrails() -> dict:
    with GUARDRAILS_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def slugify(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value).strip("-").lower()
    return value or "asset"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def round_up(value: int, multiple: int) -> int:
    return int(math.ceil(value / multiple) * multiple)


def pixel_values(image: Image.Image) -> Iterable:
    getter = getattr(image, "get_flattened_data", None)
    return getter() if getter else image.getdata()


def parse_footprint(value: str) -> tuple[int, int]:
    try:
        columns, rows = (int(part) for part in value.lower().split("x", 1))
    except (TypeError, ValueError):
        raise ValueError(f"invalid footprint: {value}") from None
    allowed = {tuple(map(int, item.split("x"))) for item in load_guardrails()["geometry"]["footprints"]}
    if (columns, rows) not in allowed:
        raise ValueError(f"unsupported footprint: {value}")
    return columns, rows


def tile_mask(width: int, height: int) -> Image.Image:
    """Return a filled 2:1 diamond with four-pixel top/bottom caps."""
    if width != height * 2 or height % 2:
        raise ValueError("tile size must have an even 2:1 ratio")
    mask = Image.new("L", (width, height), 0)
    pixels = mask.load()
    half = height // 2
    for y in range(height):
        distance = y if y < half else height - 1 - y
        row_width = min(width, 4 * (distance + 1))
        left = (width - row_width) // 2
        for x in range(left, left + row_width):
            pixels[x, y] = 255
    return mask


def outline_from_mask(mask: Image.Image) -> Image.Image:
    pixels = mask.load()
    width, height = mask.size
    outline = Image.new("L", mask.size, 0)
    out = outline.load()
    for y in range(height):
        for x in range(width):
            if not pixels[x, y]:
                continue
            neighbors = ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1))
            if any(nx < 0 or ny < 0 or nx >= width or ny >= height or not pixels[nx, ny] for nx, ny in neighbors):
                out[x, y] = 255
    return outline


def footprint_layers(tile_width: int, tile_height: int, footprint: str) -> tuple[Image.Image, Image.Image]:
    columns, rows = parse_footprint(footprint)
    span = columns + rows - 2
    width = tile_width + span * tile_width // 2
    height = tile_height + span * tile_height // 2
    fill = Image.new("L", (width, height), 0)
    grid = Image.new("L", (width, height), 0)
    cell_fill = tile_mask(tile_width, tile_height)
    cell_line = outline_from_mask(cell_fill)
    min_x = -(rows - 1) * tile_width // 2
    for row in range(rows):
        for column in range(columns):
            x = (column - row) * tile_width // 2 - min_x
            y = (column + row) * tile_height // 2
            fill.paste(ImageChops.lighter(fill.crop((x, y, x + tile_width, y + tile_height)), cell_fill), (x, y))
            grid.paste(ImageChops.lighter(grid.crop((x, y, x + tile_width, y + tile_height)), cell_line), (x, y))
    return fill, grid


def rgba_from_mask(mask: Image.Image, color: tuple[int, int, int, int]) -> Image.Image:
    result = Image.new("RGBA", mask.size, color)
    result.putalpha(mask)
    return result


def projection_axis_angle(camera_yaw_deg: float, camera_elevation_deg: float) -> float:
    yaw = math.radians(camera_yaw_deg)
    elevation = math.radians(camera_elevation_deg)
    horizontal = abs(math.cos(yaw))
    vertical = abs(math.sin(yaw) * math.sin(elevation))
    return math.degrees(math.atan2(vertical, horizontal))


def projection_cage(tile_width: int, tile_height: int, footprint: str, cage_height: int | None = None) -> Image.Image:
    _, grid = footprint_layers(tile_width, tile_height, footprint)
    cage_height = cage_height if cage_height is not None else tile_width // 2
    result = Image.new("RGBA", (grid.width, grid.height + cage_height), (0, 0, 0, 0))
    floor = rgba_from_mask(grid, (0, 220, 255, 255))
    result.alpha_composite(floor, (0, cage_height))
    draw = ImageDraw.Draw(result)
    columns, rows = parse_footprint(footprint)
    min_x = -(rows - 1) * tile_width // 2
    vertices: set[tuple[int, int]] = set()
    for row in range(rows):
        for column in range(columns):
            x = (column - row) * tile_width // 2 - min_x
            y = cage_height + (column + row) * tile_height // 2
            vertices.update(
                {
                    (x + tile_width // 2, y),
                    (x + tile_width - 1, y + tile_height // 2),
                    (x + tile_width // 2, y + tile_height - 1),
                    (x, y + tile_height // 2),
                }
            )
    for x, y in sorted(vertices):
        draw.line((x, y, x, max(0, y - cage_height)), fill=(255, 214, 0, 255), width=1)
    return result


def generate_guides(output: Path) -> list[Path]:
    guardrails = load_guardrails()
    output.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for tile_width, tile_height in guardrails["geometry"]["tile_sizes"]:
        for footprint in guardrails["geometry"]["footprints"]:
            _, grid = footprint_layers(tile_width, tile_height, footprint)
            path = output / f"iso-{tile_width}x{tile_height}-{footprint}.png"
            rgba_from_mask(grid, (0, 220, 255, 255)).save(path)
            written.append(path)
            cage_path = output / f"iso-{tile_width}x{tile_height}-{footprint}-cage.png"
            projection_cage(tile_width, tile_height, footprint).save(cage_path)
            written.append(cage_path)
        _, base_grid = footprint_layers(tile_width, tile_height, "1x1")
        base = output / f"iso-{tile_width}x{tile_height}-base.png"
        rgba_from_mask(base_grid, (255, 214, 0, 255)).save(base)
        written.append(base)
    manifest = {
        "schema_version": guardrails["schema_version"],
        "slope_rule": guardrails["geometry"]["slope_rule"],
        "top_bottom_cap_pixels": guardrails["geometry"]["top_bottom_cap_pixels"],
        "projection": guardrails["geometry"]["projection"],
        "files": [str(path.relative_to(WORKSPACE)) for path in sorted(written)],
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return written


def alpha_bbox(image: Image.Image) -> tuple[int, int, int, int] | None:
    rgba = image.convert("RGBA")
    return rgba.getchannel("A").getbbox()


def inspect_source(source: Path) -> dict:
    with Image.open(source) as opened:
        image = opened.convert("RGBA")
        bbox = alpha_bbox(image)
        colors = image.convert("RGB").resize((64, 64), Image.Resampling.NEAREST).getcolors(maxcolors=4096) or []
        dominant = [
            {"rgb": list(rgb), "samples": count}
            for count, rgb in sorted(colors, reverse=True)[:8]
        ]
        return {
            "source": str(source),
            "sha256": sha256(source),
            "width": opened.width,
            "height": opened.height,
            "mode": opened.mode,
            "alpha_bbox": list(bbox) if bbox else None,
            "dominant_sample_colors": dominant,
            "auto_footprint": "1x1",
            "auto_footprint_reason": "conservative default for an isolated reference object",
        }


def binary_alpha(image: Image.Image) -> Image.Image:
    rgba = image.convert("RGBA")
    alpha = rgba.getchannel("A").point(lambda value: 255 if value >= 128 else 0)
    rgba.putalpha(alpha)
    return rgba


def profile_geometry(target: int, footprint: str, guardrails: dict) -> dict:
    tile_width, tile_height = (
        guardrails["geometry"]["tile_selection"]["below_64"]
        if target < 64
        else guardrails["geometry"]["tile_selection"]["at_least_64"]
    )
    fill, grid = footprint_layers(tile_width, tile_height, footprint)
    actual = round_up(
        max(target, fill.width, fill.height),
        guardrails["geometry"]["canvas_rounding_multiple"],
    )
    grid_x = (actual - fill.width) // 2
    grid_y = actual - fill.height
    baseline = grid_y + fill.height // 2
    return {
        "requested": target,
        "actual": actual,
        "tile_width": tile_width,
        "tile_height": tile_height,
        "grid_x": grid_x,
        "grid_y": grid_y,
        "baseline": baseline,
        "fill": fill,
        "grid": grid,
    }


def lower_envelope(image: Image.Image, fraction: float) -> dict:
    rgba = binary_alpha(image)
    bbox = rgba.getchannel("A").getbbox()
    if not bbox:
        raise ValueError("candidate has no opaque subject pixels")
    band_top = max(bbox[1], bbox[3] - max(1, int(math.ceil((bbox[3] - bbox[1]) * fraction))))
    alpha = rgba.getchannel("A").load()
    left = rgba.width
    right = -1
    top = rgba.height
    bottom = -1
    for y in range(band_top, bbox[3]):
        for x in range(bbox[0], bbox[2]):
            if alpha[x, y] == 255:
                left = min(left, x)
                right = max(right, x)
                top = min(top, y)
                bottom = max(bottom, y)
    if right < left:
        raise ValueError("candidate lower envelope has no opaque pixels")
    return {
        "bbox": [left, top, right + 1, bottom + 1],
        "width": right - left + 1,
        "height": bottom - top + 1,
        "center_x": (left + right) / 2,
        "bottom": bottom,
    }


def update_canvas_geometry(geometry: dict, actual: int) -> dict:
    updated = dict(geometry)
    updated["actual"] = actual
    updated["grid_x"] = (actual - geometry["fill"].width) // 2
    updated["grid_y"] = actual - geometry["fill"].height
    updated["baseline"] = updated["grid_y"] + geometry["fill"].height // 2
    return updated


def contact_coordinates(image: Image.Image, tile_height: int) -> list[tuple[int, int]]:
    rgba = binary_alpha(image)
    bbox = rgba.getchannel("A").getbbox()
    if not bbox:
        return []
    band_rows = max(2, tile_height // 8)
    contact_top = max(bbox[1], bbox[3] - band_rows)
    alpha = rgba.getchannel("A").load()
    return [
        (x, y)
        for y in range(contact_top, bbox[3])
        for x in range(bbox[0], bbox[2])
        if alpha[x, y] == 255
    ]


def max_safe_downshift(
    image: Image.Image,
    footprint_mask: Image.Image,
    ground_mask: Image.Image,
    tile_height: int,
) -> int:
    bbox = image.convert("RGBA").getchannel("A").getbbox()
    contacts = contact_coordinates(image, tile_height)
    if not bbox or not contacts:
        return 0
    footprint = footprint_mask.load()
    ground = ground_mask.load()
    max_canvas_shift = image.height - bbox[3]
    feasible = [
        shift
        for shift in range(max_canvas_shift + 1)
        if all(footprint[x, y + shift] and ground[x, y + shift] for x, y in contacts)
    ]
    return max(feasible) if feasible else 0


def shift_down(image: Image.Image, amount: int) -> Image.Image:
    if amount <= 0:
        return image.convert("RGBA").copy()
    shifted = Image.new("RGBA", image.size, (0, 0, 0, 0))
    shifted.alpha_composite(image.convert("RGBA"), (0, amount))
    return shifted


def place_subject(candidate: Image.Image, geometry: dict, guardrails: dict) -> tuple[Image.Image, Image.Image, dict]:
    candidate = binary_alpha(candidate)
    bbox = candidate.getchannel("A").getbbox()
    if not bbox:
        raise ValueError("candidate has no opaque subject pixels")
    subject = candidate.crop(bbox)
    coverage = guardrails["geometry"]["ground_coverage"]
    envelope = lower_envelope(subject, coverage["source_lower_band_fraction"])
    desired_ground_width = geometry["fill"].width * coverage["target_ratio"]
    scale = desired_ground_width / envelope["width"]
    new_size = (
        max(1, int(round(subject.width * scale))),
        max(1, int(round(subject.height * scale))),
    )
    subject = subject.resize(new_size, Image.Resampling.NEAREST)
    subject = binary_alpha(subject)
    resized_envelope = lower_envelope(subject, coverage["source_lower_band_fraction"])
    minimum_canvas = max(
        geometry["actual"],
        subject.width + 2,
        subject.height + geometry["fill"].height // 2,
        geometry["fill"].width,
    )
    canvas_size = round_up(minimum_canvas, guardrails["geometry"]["canvas_rounding_multiple"])
    geometry = update_canvas_geometry(geometry, canvas_size)
    canvas = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    x = int(round(canvas_size / 2 - resized_envelope["center_x"]))
    y = geometry["baseline"] - subject.height + 1
    canvas.alpha_composite(subject, (x, y))
    placed_envelope = lower_envelope(canvas, coverage["source_lower_band_fraction"])
    ground_width = max(1, placed_envelope["width"])
    ground_height = max(1, int(round(geometry["fill"].height * ground_width / geometry["fill"].width)))
    ground_shape = geometry["fill"].resize((ground_width, ground_height), Image.Resampling.NEAREST)
    ground_mask = Image.new("L", (canvas_size, canvas_size), 0)
    ground_x = int(round(canvas_size / 2 - ground_width / 2))
    ground_y = int(round(geometry["baseline"] - ground_height / 2))
    ground_mask.paste(ground_shape, (ground_x, ground_y))
    footprint_mask = embedded_footprint_mask(geometry)
    anchor_shift = max_safe_downshift(canvas, footprint_mask, ground_mask, geometry["tile_height"])
    canvas = shift_down(canvas, anchor_shift)
    final_bbox = canvas.getchannel("A").getbbox()
    geometry["anchor_shift_y"] = anchor_shift
    geometry["sprite_bottom_y"] = final_bbox[3] - 1 if final_bbox else None
    geometry["guide_bottom_y"] = geometry["grid_y"] + geometry["fill"].height - 1
    geometry["ground_bottom_gap_pixels"] = (
        geometry["guide_bottom_y"] - geometry["sprite_bottom_y"] if final_bbox else None
    )
    return canvas, ground_mask, geometry


def derive_palette(image: Image.Image, max_colors: int) -> list[tuple[int, int, int]]:
    rgba = image.convert("RGBA")
    pixels = [rgb for rgb, alpha in zip(pixel_values(rgba.convert("RGB")), pixel_values(rgba.getchannel("A"))) if alpha]
    if not pixels:
        raise ValueError("cannot derive a palette from an empty image")
    strip = Image.new("RGB", (len(pixels), 1))
    strip.putdata(pixels)
    quantized = strip.quantize(colors=max_colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    raw_palette = quantized.getpalette() or []
    counts = sorted(quantized.getcolors(maxcolors=max_colors) or [], reverse=True)
    result: list[tuple[int, int, int]] = []
    for _, index in counts:
        rgb = tuple(raw_palette[index * 3 : index * 3 + 3])
        if len(rgb) == 3 and rgb not in result:
            result.append(rgb)
    return result[:max_colors]


def apply_palette(image: Image.Image, palette: Sequence[tuple[int, int, int]]) -> Image.Image:
    rgba = binary_alpha(image)
    source = list(pixel_values(rgba))
    converted = []
    cache: dict[tuple[int, int, int], tuple[int, int, int]] = {}
    for red, green, blue, alpha in source:
        if not alpha:
            converted.append((0, 0, 0, 0))
            continue
        key = (red, green, blue)
        nearest = cache.get(key)
        if nearest is None:
            nearest = min(
                palette,
                key=lambda color: (red - color[0]) ** 2 + (green - color[1]) ** 2 + (blue - color[2]) ** 2,
            )
            cache[key] = nearest
        converted.append((*nearest, 255))
    result = Image.new("RGBA", rgba.size)
    result.putdata(converted)
    return result


def palette_image(palette: Sequence[tuple[int, int, int]]) -> Image.Image:
    result = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    pixels = result.load()
    for index, color in enumerate(palette[:16]):
        column = index % 4
        row = index // 4
        for y in range(row * 16, row * 16 + 16):
            for x in range(column * 16, column * 16 + 16):
                pixels[x, y] = (*color, 255)
    return result


def embedded_footprint_mask(geometry: dict) -> Image.Image:
    result = Image.new("L", (geometry["actual"], geometry["actual"]), 0)
    result.paste(geometry["fill"], (geometry["grid_x"], geometry["grid_y"]))
    return result


def validate_sprite(image: Image.Image, geometry: dict, max_colors: int, ground_mask: Image.Image) -> dict:
    rgba = image.convert("RGBA")
    data = list(pixel_values(rgba))
    alpha_violations = sum(alpha not in (0, 255) for _, _, _, alpha in data)
    opaque_colors = {(red, green, blue) for red, green, blue, alpha in data if alpha == 255}
    palette_excess = max(0, len(opaque_colors) - max_colors)
    wrong_size = int(rgba.size != (geometry["actual"], geometry["actual"]))
    bbox = rgba.getchannel("A").getbbox()
    contact_overflow: list[list[int]] = []
    contact_ground_miss: list[list[int]] = []
    isolated = 0
    footprint_mask_image = embedded_footprint_mask(geometry)
    footprint_bbox = footprint_mask_image.getbbox()
    ground_bbox = ground_mask.getbbox()
    if not footprint_bbox or not ground_bbox:
        raise ValueError("footprint and ground masks must be non-empty")
    guide_width = footprint_bbox[2] - footprint_bbox[0]
    guide_depth = footprint_bbox[3] - footprint_bbox[1]
    ground_width = ground_bbox[2] - ground_bbox[0]
    ground_depth = ground_bbox[3] - ground_bbox[1]
    width_ratio = ground_width / guide_width
    depth_ratio = ground_depth / guide_depth
    coverage = load_guardrails()["geometry"]["ground_coverage"]
    coverage_failure = int(
        width_ratio < coverage["minimum_ratio"]
        or width_ratio > coverage["maximum_ratio"]
        or depth_ratio < coverage["minimum_ratio"]
        or depth_ratio > coverage["maximum_ratio"]
    )
    coverage_error_ppm = int(
        round((abs(width_ratio - coverage["target_ratio"]) + abs(depth_ratio - coverage["target_ratio"])) * 1_000_000)
    )
    guide_center = ((footprint_bbox[0] + footprint_bbox[2] - 1) / 2, (footprint_bbox[1] + footprint_bbox[3] - 1) / 2)
    ground_center = ((ground_bbox[0] + ground_bbox[2] - 1) / 2, (ground_bbox[1] + ground_bbox[3] - 1) / 2)
    center_error = max(abs(ground_center[0] - guide_center[0]), abs(ground_center[1] - guide_center[1]))
    tile_key = f"{geometry['tile_width']}x{geometry['tile_height']}"
    center_tolerance = coverage["center_tolerance_pixels"][tile_key]
    center_failure = int(center_error > center_tolerance)
    footprint_pixels = footprint_mask_image.load()
    ground_pixels = ground_mask.load()
    grounding = load_guardrails()["geometry"]["grounding"]
    downshift_slack = max_safe_downshift(rgba, footprint_mask_image, ground_mask, geometry["tile_height"])
    guide_bottom_y = geometry["grid_y"] + geometry["fill"].height - 1
    sprite_bottom_y = bbox[3] - 1 if bbox else None
    bottom_gap = guide_bottom_y - sprite_bottom_y if sprite_bottom_y is not None else geometry["actual"]
    ground_overflow: list[list[int]] = []
    for y in range(rgba.height):
        for x in range(rgba.width):
            if ground_pixels[x, y] and not footprint_pixels[x, y]:
                ground_overflow.append([x, y])
    if bbox:
        band_rows = max(2, geometry["tile_height"] // 8)
        contact_top = max(bbox[1], bbox[3] - band_rows)
        alpha = rgba.getchannel("A").load()
        for y in range(rgba.height):
            for x in range(rgba.width):
                if alpha[x, y] != 255:
                    continue
                if y >= contact_top:
                    if not footprint_pixels[x, y]:
                        contact_overflow.append([x, y])
                    if not ground_pixels[x, y]:
                        contact_ground_miss.append([x, y])
                neighbors = 0
                for ny in range(max(0, y - 1), min(rgba.height, y + 2)):
                    for nx in range(max(0, x - 1), min(rgba.width, x + 2)):
                        if (nx, ny) != (x, y) and alpha[nx, ny] == 255:
                            neighbors += 1
                if neighbors == 0:
                    isolated += 1
    tile_overflow_count = len(ground_overflow) + len(contact_overflow)
    hard_failures = (
        wrong_size
        + int(alpha_violations > 0)
        + int(palette_excess > 0)
        + coverage_failure
        + center_failure
        + int(grounding["require_zero_downshift_slack"] and downshift_slack > 0)
        + int(tile_overflow_count > 0)
        + int(bool(contact_ground_miss))
    )
    score = [
        hard_failures,
        coverage_error_ppm,
        int(round(center_error * 1000)),
        downshift_slack,
        bottom_gap,
        tile_overflow_count,
        alpha_violations,
        palette_excess,
        isolated,
    ]
    return {
        "accepted": hard_failures == 0,
        "hard_failure_count": hard_failures,
        "wrong_size": bool(wrong_size),
        "actual_canvas": list(rgba.size),
        "expected_canvas": [geometry["actual"], geometry["actual"]],
        "opaque_color_count": len(opaque_colors),
        "palette_excess_colors": palette_excess,
        "alpha_violation_pixels": alpha_violations,
        "ground_coverage": {
            "width_ratio": round(width_ratio, 6),
            "depth_ratio": round(depth_ratio, 6),
            "minimum_ratio": coverage["minimum_ratio"],
            "target_ratio": coverage["target_ratio"],
            "maximum_ratio": coverage["maximum_ratio"],
            "error_ppm": coverage_error_ppm,
        },
        "ground_center": {
            "error_pixels": round(center_error, 6),
            "tolerance_pixels": center_tolerance,
        },
        "grounding": {
            "anchor_policy": grounding["anchor_policy"],
            "downshift_slack_pixels": downshift_slack,
            "sprite_bottom_y": sprite_bottom_y,
            "guide_bottom_y": guide_bottom_y,
            "bottom_gap_pixels": bottom_gap,
        },
        "tile_overflow_pixels": tile_overflow_count,
        "tile_overflow_coordinates": (ground_overflow + contact_overflow)[:256],
        "contact_ground_miss_pixels": len(contact_ground_miss),
        "contact_ground_miss_coordinates": contact_ground_miss[:256],
        "isolated_pixel_penalty": isolated,
        "score": score,
    }


def composite_preview(image: Image.Image, geometry: dict, validation: dict, ground_mask: Image.Image) -> Image.Image:
    preview = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ground_alpha = ground_mask.point(lambda value: 96 if value else 0)
    ground_layer = Image.new("RGBA", image.size, (48, 220, 96, 255))
    ground_layer.putalpha(ground_alpha)
    preview = Image.alpha_composite(preview, ground_layer)
    preview = Image.alpha_composite(preview, image.convert("RGBA"))
    grid_layer = Image.new("RGBA", preview.size, (0, 0, 0, 0))
    grid_rgba = rgba_from_mask(geometry["grid"], (0, 230, 255, 255))
    grid_layer.alpha_composite(grid_rgba, (geometry["grid_x"], geometry["grid_y"]))
    preview = Image.alpha_composite(preview, grid_layer)
    pixels = preview.load()
    for x, y in validation["tile_overflow_coordinates"]:
        pixels[x, y] = (255, 32, 32, 255)
    return preview


def unique_output_dir(base: Path) -> Path:
    if not base.exists():
        return base
    version = 2
    while base.with_name(f"{base.name}-v{version}").exists():
        version += 1
    return base.with_name(f"{base.name}-v{version}")


def display_path(path: Path) -> str:
    try:
        return str(path.relative_to(WORKSPACE))
    except ValueError:
        return str(path)


def approve_output(
    staged_path: Path,
    prompt_file: Path,
    observed_yaw: float,
    observed_elevation: float,
    projection_pass: bool,
) -> dict:
    work_dir = staged_path / "candidate-output" if (staged_path / "candidate-output").is_dir() else staged_path
    manifest_path = work_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not manifest.get("deterministic_accepted"):
        raise ValueError("cannot visually approve a deterministically rejected output")
    if not projection_pass:
        raise ValueError("projection review must explicitly pass")
    projection = manifest["projection"]
    tolerance = min(item["angle_tolerance_deg"] for item in manifest["profiles"])
    yaw_error = abs(observed_yaw - projection["camera_yaw_deg"])
    elevation_error = abs(observed_elevation - projection["camera_elevation_deg"])
    if yaw_error > tolerance or elevation_error > tolerance:
        raise ValueError(
            f"projection outside tolerance: yaw error {yaw_error:.3f}, elevation error {elevation_error:.3f}, tolerance {tolerance:.3f}"
        )
    prompt_destination = work_dir / "final-prompt.txt"
    shutil.copy2(prompt_file, prompt_destination)
    manifest["accepted"] = True
    manifest["visual_review_required"] = False
    manifest["visual_review"] = {
        "status": "accepted",
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "observed_yaw_deg": observed_yaw,
        "observed_elevation_deg": observed_elevation,
        "yaw_error_deg": round(yaw_error, 6),
        "elevation_error_deg": round(elevation_error, 6),
        "tolerance_deg": tolerance,
        "criteria": [
            "source subject remains recognizable",
            "silhouette and material remain recognizable",
            "principal color relationships remain recognizable",
            "left and right ground axes match a 45-degree camera yaw",
            "top visibility matches a 30-degree camera elevation",
            "projection cage and ground footprint align",
        ],
        "final_prompt": "final-prompt.txt",
    }
    manifest["score"][0] = 0
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    output_root = Path(manifest["output_root"])
    if not output_root.is_absolute():
        output_root = WORKSPACE / output_root
    destination = unique_output_dir(output_root / manifest["asset_slug"])
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(work_dir, destination)
    run_dir = work_dir.parent
    result_path = run_dir / "result.json"
    result = {
        "accepted": True,
        "deterministic_accepted": True,
        "visually_approved": True,
        "score": manifest["score"],
        "run_dir": display_path(run_dir),
        "staged_dir": display_path(work_dir),
        "output_dir": display_path(destination),
    }
    result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return {
        "accepted": True,
        "visually_approved": True,
        "output_dir": display_path(destination),
        "manifest": display_path(destination / "manifest.json"),
    }


def finalize(source: Path, candidate_path: Path, footprint: str, sizes: Sequence[int], attempt: int, output_root: Path) -> dict:
    guardrails = load_guardrails()
    if footprint == "auto":
        footprint = inspect_source(source)["auto_footprint"]
    parse_footprint(footprint)
    run_id = f"{slugify(source.stem)}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
    run_dir = WORKSPACE / guardrails["output"]["runs"] / run_id
    work_dir = run_dir / "candidate-output"
    work_dir.mkdir(parents=True, exist_ok=False)
    candidate_archive = run_dir / "candidate-alpha.png"
    shutil.copy2(candidate_path, candidate_archive)
    with Image.open(candidate_path) as opened:
        candidate = opened.convert("RGBA")
    ordered = sorted(set(sizes), reverse=True)
    prepared: dict[int, tuple[Image.Image, Image.Image, dict]] = {}
    for target in ordered:
        geometry = profile_geometry(target, footprint, guardrails)
        prepared[target] = place_subject(candidate, geometry, guardrails)
    palette = derive_palette(prepared[ordered[0]][0], guardrails["raster"]["max_opaque_colors"])
    palette_image(palette).save(work_dir / "palette.png")
    profiles = []
    all_accepted = True
    total_score = [0, 0, 0, 0, 0, 0, 0, 0, 0]
    for target in sorted(prepared):
        placed, ground_mask, geometry = prepared[target]
        sprite = apply_palette(placed, palette)
        label = str(target) if geometry["actual"] == target else f"{target}-to-{geometry['actual']}"
        profile_dir = work_dir / label
        profile_dir.mkdir(parents=True)
        validation = validate_sprite(sprite, geometry, guardrails["raster"]["max_opaque_colors"], ground_mask)
        sprite.save(profile_dir / "sprite.png")
        ground_mask.save(profile_dir / "ground-footprint.png")
        composite_preview(sprite, geometry, validation, ground_mask).save(profile_dir / "preview-grid.png")
        (profile_dir / "validation.json").write_text(json.dumps(validation, indent=2) + "\n", encoding="utf-8")
        profile = {
            "requested_canvas": target,
            "actual_canvas": geometry["actual"],
            "tile": [geometry["tile_width"], geometry["tile_height"]],
            "footprint": footprint,
            "baseline_y": geometry["baseline"],
            "anchor_shift_y": geometry["anchor_shift_y"],
            "sprite_bottom_y": geometry["sprite_bottom_y"],
            "guide_bottom_y": geometry["guide_bottom_y"],
            "ground_bottom_gap_pixels": geometry["ground_bottom_gap_pixels"],
            "angle_tolerance_deg": (
                guardrails["geometry"]["projection"]["angle_tolerance_deg"]["32"]
                if target == 32
                else guardrails["geometry"]["projection"]["angle_tolerance_deg"]["48_plus"]
            ),
            "directory": label,
            "validation": validation,
        }
        profiles.append(profile)
        all_accepted = all_accepted and validation["accepted"]
        total_score = [left + right for left, right in zip(total_score, validation["score"])]
    manifest = {
        "schema_version": guardrails["schema_version"],
        "accepted": False,
        "deterministic_accepted": all_accepted,
        "attempt": attempt,
        "score": [1] + total_score,
        "source": inspect_source(source),
        "candidate": {"path": display_path(candidate_archive), "sha256": sha256(candidate_archive)},
        "footprint": footprint,
        "projection": guardrails["geometry"]["projection"],
        "palette": [list(color) for color in palette],
        "profiles": profiles,
        "visual_review_required": True,
        "asset_slug": slugify(source.stem),
        "output_root": display_path(output_root),
    }
    (work_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    result = {
        "accepted": False,
        "deterministic_accepted": all_accepted,
        "score": [1] + total_score,
        "run_dir": str(run_dir.relative_to(WORKSPACE)),
        "staged_dir": str(work_dir.relative_to(WORKSPACE)),
        "output_dir": None,
    }
    if not all_accepted:
        shutil.copy2(candidate_archive, run_dir / "rejected-candidate.png")
    (run_dir / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    guides = subparsers.add_parser("guides", help="generate deterministic tile guide PNGs")
    guides.add_argument("--output", type=Path, default=WORKSPACE / "assets" / "pixel" / "guides")
    inspect = subparsers.add_parser("inspect", help="inspect a reference image")
    inspect.add_argument("source", type=Path)
    finalize_parser = subparsers.add_parser("finalize", help="pixelize and validate a generated candidate")
    finalize_parser.add_argument("source", type=Path)
    finalize_parser.add_argument("candidate", type=Path)
    finalize_parser.add_argument("--footprint", default="auto")
    finalize_parser.add_argument("--sizes", default="32,48,64")
    finalize_parser.add_argument("--attempt", type=int, default=1)
    finalize_parser.add_argument("--output-root", type=Path, default=WORKSPACE / "assets" / "pixel")
    approve = subparsers.add_parser("approve", help="review and promote a deterministic pass")
    approve.add_argument("staged_path", type=Path)
    approve.add_argument("--prompt-file", type=Path, required=True)
    approve.add_argument("--projection-pass", action="store_true", required=True)
    approve.add_argument("--observed-yaw", type=float, required=True)
    approve.add_argument("--observed-elevation", type=float, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "guides":
        files = generate_guides(args.output)
        print(json.dumps({"generated": len(files), "output": str(args.output)}, indent=2))
        return 0
    if args.command == "inspect":
        print(json.dumps(inspect_source(args.source), indent=2))
        return 0
    if args.command == "approve":
        result = approve_output(
            args.staged_path,
            args.prompt_file,
            args.observed_yaw,
            args.observed_elevation,
            args.projection_pass,
        )
        print(json.dumps(result, indent=2))
        return 0
    sizes = [int(item) for item in args.sizes.split(",") if item.strip()]
    result = finalize(args.source, args.candidate, args.footprint, sizes, args.attempt, args.output_root)
    print(json.dumps(result, indent=2))
    return 0 if result["deterministic_accepted"] else 2


if __name__ == "__main__":
    sys.exit(main())
