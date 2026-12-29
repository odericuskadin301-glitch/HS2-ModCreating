"""Controller tests for the Blender skin preprocessing feature (no bpy needed)."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import blender_skin


class BlenderSkinTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hs2_skin_tool_test_"))
        self.blender = self.tmp / "blender.exe"
        self.blender.write_bytes(b"fake executable for validation only")
        self.blend = self.tmp / "sample.blend"
        self.blend.write_bytes(b"original blend bytes")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def task(self, **kw):
        values = dict(blender_exe=str(self.blender), blend_file=str(self.blend), targets=["shoe"], backup=True)
        values.update(kw)
        return blender_skin.SkinTransferTask(**values)

    def test_parse_target_names(self) -> None:
        self.assertEqual(blender_skin.parse_target_names(" shoe, boot，shoe；hat\ncup "), ["shoe", "boot", "hat", "cup"])
        self.assertEqual(blender_skin.parse_target_names(["shoe", " shoe ", "boot"]), ["shoe", "boot"])
        self.assertEqual(blender_skin.parse_target_names("   "), [])

    def test_validation_rejects_missing_and_unsafe_inputs(self) -> None:
        with self.assertRaises(blender_skin.SkinToolError):
            blender_skin.validate_skin_task(self.task(blender_exe=str(self.tmp / "missing.exe")))
        with self.assertRaises(blender_skin.SkinToolError):
            blender_skin.validate_skin_task(self.task(blend_file=str(self.tmp / "missing.blend")))
        with self.assertRaises(blender_skin.SkinToolError):
            blender_skin.validate_skin_task(self.task(targets=[]))
        with self.assertRaises(blender_skin.SkinToolError):
            blender_skin.validate_skin_task(self.task(targets=["o_body_cf_0"]))
        with self.assertRaises(blender_skin.SkinToolError):
            blender_skin.validate_skin_task(self.task(max_influences=5))
        occupied = self.tmp / "occupied.blend"
        occupied.write_bytes(b"keep")
        with self.assertRaises(blender_skin.SkinToolError):
            blender_skin.validate_skin_task(self.task(output_file=str(occupied)))
        self.assertEqual(occupied.read_bytes(), b"keep")

    def test_process_stages_and_replaces_only_after_report(self) -> None:
        output = self.tmp / "fixed.blend"
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append((cmd, kwargs))
            config_path = Path(cmd[cmd.index("--") + 1])
            report_path = Path(cmd[cmd.index("--") + 2])
            cfg = json.loads(config_path.read_text("utf-8"))
            stage = Path(cfg["output_blend"])
            self.assertNotEqual(stage, self.blend)
            self.assertEqual(cfg["targets"], ["shoe", "boot"])
            self.assertEqual(cfg["max_influences"], 4)
            stage.write_bytes(b"validated staged blend")
            report = {
                "ok": True, "integrity_ok": True, "checks": {"poses_cleared": True, "matrices_unchanged": True},
                "saved_size": stage.stat().st_size, "after": {"pose": {"bone_count": 3, "nonidentity_count": 0}},
                "targets": {"shoe": {"vertices": 10, "new_group_count": 2, "influences_max": 4, "weight_sum_min": 1.0, "weight_sum_max": 1.0},
                            "boot": {"vertices": 12, "new_group_count": 2, "influences_max": 4, "weight_sum_min": 1.0, "weight_sum_max": 1.0}},
            }
            report_path.write_text(json.dumps(report), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="SKIN_INFO test worker ok\n", stderr="")

        logs = []
        with mock.patch.object(blender_skin.subprocess, "run", side_effect=fake_run):
            result = blender_skin.process_skin_task(self.task(targets=["shoe", "boot"], output_file=str(output), backup=False), log=lambda l, m: logs.append((l, m)))
        self.assertTrue(result.ok, result.error)
        self.assertEqual(output.read_bytes(), b"validated staged blend")
        self.assertEqual(self.blend.read_bytes(), b"original blend bytes")
        self.assertEqual(len(calls), 1)
        cmd, kwargs = calls[0]
        self.assertIn("--factory-startup", cmd)
        self.assertIn("--background", cmd)
        self.assertIn("--python-exit-code", cmd)
        self.assertEqual(kwargs["timeout"], 600)
        self.assertEqual(list(self.tmp.glob("*.skin_stage_*.blend")), [])
        self.assertTrue(any(level == "ok" for level, _ in logs))

    def test_failed_worker_preserves_original_and_removes_stage(self) -> None:
        def fake_fail(cmd, **kwargs):
            config_path = Path(cmd[cmd.index("--") + 1]); report_path = Path(cmd[cmd.index("--") + 2])
            cfg = json.loads(config_path.read_text("utf-8")); stage = Path(cfg["output_blend"]); stage.write_bytes(b"partial")
            report_path.write_text(json.dumps({"ok": False, "error": "simulated failure"}), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="traceback")

        with mock.patch.object(blender_skin.subprocess, "run", side_effect=fake_fail):
            result = blender_skin.process_skin_task(self.task(), log=None)
        self.assertFalse(result.ok)
        self.assertIn("simulated failure", result.error)
        self.assertEqual(self.blend.read_bytes(), b"original blend bytes")
        self.assertEqual(list(self.tmp.glob("*.skin_stage_*.blend")), [])
        self.assertEqual(len(list(self.tmp.glob("sample_bak_*.blend"))), 1)


if __name__ == "__main__":
    unittest.main()
