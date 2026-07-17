from __future__ import annotations

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw


SCRIPT = Path(__file__).parents[1] / "skills" / "pixel-generate" / "scripts" / "pixel_harness.py"
SPEC = importlib.util.spec_from_file_location("pixel_harness", SCRIPT)
HARNESS = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(HARNESS)


class GridTests(unittest.TestCase):
    def test_projection_angle(self):
        angle = HARNESS.projection_axis_angle(45, 30)
        self.assertAlmostEqual(angle, 26.565051, places=5)

    def test_projection_cage(self):
        cage = HARNESS.projection_cage(32, 16, "2x2")
        self.assertEqual(cage.size, (64, 48))
        self.assertIsNotNone(cage.getchannel("A").getbbox())

    def test_tile_caps_and_ratio(self):
        mask = HARNESS.tile_mask(32, 16)
        self.assertEqual(mask.size, (32, 16))
        self.assertEqual(sum(value > 0 for value in HARNESS.pixel_values(mask.crop((0, 0, 32, 1)))), 4)
        self.assertEqual(sum(value > 0 for value in HARNESS.pixel_values(mask.crop((0, 15, 32, 16)))), 4)
        self.assertEqual(sum(value > 0 for value in HARNESS.pixel_values(mask.crop((0, 7, 32, 8)))), 32)

    def test_footprint_dimensions(self):
        expected = {"1x1": (32, 16), "2x1": (48, 24), "1x2": (48, 24), "2x2": (64, 32)}
        for footprint, size in expected.items():
            fill, grid = HARNESS.footprint_layers(32, 16, footprint)
            self.assertEqual(fill.size, size)
            self.assertEqual(grid.size, size)

    def test_canvas_expands_for_large_footprints(self):
        guardrails = HARNESS.load_guardrails()
        self.assertEqual(HARNESS.profile_geometry(32, "2x2", guardrails)["actual"], 64)
        self.assertEqual(HARNESS.profile_geometry(64, "2x1", guardrails)["actual"], 96)
        self.assertEqual(HARNESS.profile_geometry(64, "2x2", guardrails)["actual"], 128)


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.guardrails = HARNESS.load_guardrails()
        self.geometry = HARNESS.profile_geometry(32, "1x1", self.guardrails)

    def ground_mask(self, width: int) -> Image.Image:
        depth = max(1, round(self.geometry["fill"].height * width / self.geometry["fill"].width))
        shape = self.geometry["fill"].resize((width, depth), Image.Resampling.NEAREST)
        result = Image.new("L", (self.geometry["actual"], self.geometry["actual"]), 0)
        x = round(self.geometry["actual"] / 2 - width / 2)
        y = round(self.geometry["baseline"] - depth / 2)
        result.paste(shape, (x, y))
        return result

    def settle(self, image: Image.Image, ground: Image.Image) -> tuple[Image.Image, int]:
        footprint = HARNESS.embedded_footprint_mask(self.geometry)
        shift = HARNESS.max_safe_downshift(image, footprint, ground, self.geometry["tile_height"])
        return HARNESS.shift_down(image, shift), shift

    def test_valid_sprite(self):
        image = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rectangle((12, 10, 19, self.geometry["baseline"]), fill=(80, 120, 60, 255))
        ground = self.ground_mask(29)
        unsettled = HARNESS.validate_sprite(image, self.geometry, 16, ground)
        self.assertFalse(unsettled["accepted"])
        self.assertGreater(unsettled["grounding"]["downshift_slack_pixels"], 0)
        image, shift = self.settle(image, ground)
        self.assertGreater(shift, 0)
        result = HARNESS.validate_sprite(image, self.geometry, 16, ground)
        self.assertTrue(result["accepted"])
        self.assertEqual(result["grounding"]["downshift_slack_pixels"], 0)

    def test_coverage_boundaries(self):
        image = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        ImageDraw.Draw(image).rectangle((13, 10, 18, self.geometry["baseline"]), fill=(80, 120, 60, 255))
        results = {}
        for width in (27, 28, 30, 31):
            ground = self.ground_mask(width)
            settled, _ = self.settle(image, ground)
            results[width] = HARNESS.validate_sprite(settled, self.geometry, 16, ground)["accepted"]
        self.assertFalse(results[27])
        self.assertTrue(results[28])
        self.assertTrue(results[30])
        self.assertFalse(results[31])

    def test_rejects_palette_alpha_and_overflow(self):
        image = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        pixels = image.load()
        y = self.geometry["baseline"]
        for x in range(17):
            pixels[x, y] = (x, x * 2, x * 3, 255)
        pixels[20, 2] = (1, 2, 3, 128)
        pixels[0, 31] = (10, 20, 30, 255)
        ground = Image.new("L", (32, 32), 0)
        ImageDraw.Draw(ground).rectangle((0, 16, 31, 31), fill=255)
        result = HARNESS.validate_sprite(image, self.geometry, 16, ground)
        self.assertFalse(result["accepted"])
        self.assertGreater(result["palette_excess_colors"], 0)
        self.assertGreater(result["alpha_violation_pixels"], 0)
        self.assertGreater(result["tile_overflow_pixels"], 0)

    def test_finalize_three_profiles(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.png"
            candidate_path = root / "candidate.png"
            output = root / "output"
            Image.new("RGB", (64, 64), (240, 240, 240)).save(source)
            image = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
            draw = ImageDraw.Draw(image)
            draw.ellipse((36, 8, 92, 65), fill=(70, 120, 55, 255))
            draw.polygon(((42, 58), (86, 58), (78, 116), (50, 116)), fill=(100, 100, 105, 255))
            image.save(candidate_path)
            result = HARNESS.finalize(source, candidate_path, "1x1", [32, 48, 64], 1, output)
            self.assertFalse(result["accepted"])
            self.assertTrue(result["deterministic_accepted"])
            self.assertIsNone(result["output_dir"])
            staged = HARNESS.WORKSPACE / result["staged_dir"]
            self.assertTrue((staged / "manifest.json").exists())
            staged_manifest = __import__("json").loads((staged / "manifest.json").read_text())
            self.assertTrue(all(profile["validation"]["ground_coverage"]["width_ratio"] >= 0.85 for profile in staged_manifest["profiles"]))
            self.assertTrue(any(profile["actual_canvas"] > profile["requested_canvas"] for profile in staged_manifest["profiles"]))
            prompt = root / "prompt.txt"
            prompt.write_text("test projection prompt\n")
            with self.assertRaises(ValueError):
                HARNESS.approve_output(staged, prompt, 40, 30, True)
            approved = HARNESS.approve_output(staged, prompt, 45, 30, True)
            self.assertTrue(approved["accepted"])
            published = Path(approved["output_dir"])
            if not published.is_absolute():
                published = HARNESS.WORKSPACE / published
            self.assertTrue((published / "manifest.json").exists())
            run_dir = HARNESS.WORKSPACE / result["run_dir"]
            shutil.rmtree(run_dir)


if __name__ == "__main__":
    unittest.main()
