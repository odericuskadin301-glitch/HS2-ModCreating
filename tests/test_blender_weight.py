"""权重处理控制器单元测试（纯 Python，不导入 bpy）。"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import blender_weight as bw


class BlenderWeightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hs2_weight_tool_test_"))
        self.blender = self.tmp / "blender.exe"
        self.blender.write_bytes(b"fake executable for validation only")
        self.blend = self.tmp / "sample.blend"
        self.blend.write_bytes(b"original blend bytes")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def task(self, **kw):
        values = dict(blender_exe=str(self.blender), blend_file=str(self.blend), backup=True)
        values.update(kw)
        return bw.WeightTask(**values)

    def test_validation_rejects_bad_inputs(self) -> None:
        with self.assertRaises(bw.WeightToolError):
            bw.validate_weight_task(self.task(blender_exe=str(self.tmp / "no.exe"), heel_model="shoe"))
        with self.assertRaises(bw.WeightToolError):
            bw.validate_weight_task(self.task(blend_file=str(self.tmp / "no.blend"), heel_model="shoe"))
        with self.assertRaises(bw.WeightToolError):
            bw.validate_weight_task(self.task())  # 普通与高跟鞋都为空
        with self.assertRaises(bw.WeightToolError):
            bw.validate_weight_task(self.task(normal_models=["top"], heel_model="top"))  # 重叠
        with self.assertRaises(bw.WeightToolError):
            bw.validate_weight_task(self.task(normal_models=["o_body_cf_0"]))  # 与人体源同名
        with self.assertRaises(bw.WeightToolError):
            bw.validate_weight_task(self.task(normal_models=["top"], max_influences=5))
        occupied = self.tmp / "occupied.blend"
        occupied.write_bytes(b"keep")
        with self.assertRaises(bw.WeightToolError):
            bw.validate_weight_task(self.task(normal_models=["top"], output_file=str(occupied)))
        self.assertEqual(occupied.read_bytes(), b"keep")

    def test_heel_and_normal_route_config(self) -> None:
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            idx = cmd.index("--")
            cfg = Path(cmd[idx + 1])
            report_path = Path(cmd[idx + 2])
            config = json.loads(cfg.read_text("utf-8"))
            self.assertEqual(config["heel_model"], "shoe")
            self.assertEqual(config["normal_models"], ["top", "glove"])
            self.assertEqual(config["max_influences"], 4)
            stage = Path(config["output_blend"])
            self.assertNotEqual(stage, self.blend)
            stage.write_bytes(b"validated staged blend")
            report = {
                "ok": True, "integrity_ok": True,
                "checks": {"bones_resolved": True, "heel_pose_reproduction_ok": True},
                "saved_size": stage.stat().st_size,
                "angles_deg": {"foot01": -3.0, "foot02": 26.0, "toes01": -37.0},
                "manifest_fields": {"foot01": "-3", "foot02": "26", "toes01": "-37"},
                "resolved_bones": {"foot01_L": {"actual": "cf_J_Foot01_L", "match": "exact", "score": 1.0}},
                "warnings": [],
                "target": {"shoe": {"vertices": 10, "influences_min": 1, "influences_max": 4,
                                   "weight_sum_min": 1.0, "weight_sum_max": 1.0,
                                   "heel_pose_reproduction_delta": 0.001}},
                "normal_targets": {"top": {"vertices": 8, "influences_min": 1, "influences_max": 4,
                                           "weight_sum_min": 1.0, "weight_sum_max": 1.0}},
            }
            report_path.write_text(json.dumps(report), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="WEIGHT_INFO ok\n", stderr="")

        logs = []
        with mock.patch.object(bw.subprocess, "run", side_effect=fake_run):
            result = bw.process_weight_task(
                self.task(normal_models=["top", "glove"], heel_model="shoe", backup=False),
                log=lambda l, m: logs.append((l, m)),
            )
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.manifest_fields, {"foot01": "-3", "foot02": "26", "toes01": "-37"})
        self.assertEqual(self.blend.read_bytes(), b"validated staged blend")
        self.assertEqual(len(calls), 1)
        self.assertEqual(list(self.tmp.glob("*.weight_stage_*.blend")), [])
        self.assertTrue(any(l == "ok" for l, _ in logs))

    def test_normal_only_routes_without_heel(self) -> None:
        def fake_run(cmd, **kwargs):
            idx = cmd.index("--")
            config = json.loads(Path(cmd[idx + 1]).read_text("utf-8"))
            report_path = Path(cmd[idx + 2])
            self.assertIsNone(config["heel_model"])
            self.assertEqual(config["normal_models"], ["top"])
            stage = Path(config["output_blend"])
            stage.write_bytes(b"normal only")
            report = {"ok": True, "integrity_ok": True, "checks": {"normal_top_normalized": True},
                      "saved_size": stage.stat().st_size, "angles_deg": {}, "manifest_fields": {},
                      "warnings": [], "target": {}, "normal_targets": {"top": {"vertices": 5, "influences_min": 1,
                      "influences_max": 4, "weight_sum_min": 1.0, "weight_sum_max": 1.0}}}
            report_path.write_text(json.dumps(report), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with mock.patch.object(bw.subprocess, "run", side_effect=fake_run):
            result = bw.process_weight_task(self.task(normal_models=["top"]))
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.manifest_fields, {})

    def test_failed_worker_preserves_original_and_removes_stage(self) -> None:
        def fake_fail(cmd, **kwargs):
            idx = cmd.index("--")
            config = json.loads(Path(cmd[idx + 1]).read_text("utf-8"))
            Path(config["output_blend"]).write_bytes(b"partial")
            Path(cmd[idx + 2]).write_text(json.dumps({"ok": False, "error": "simulated failure"}), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="traceback")

        with mock.patch.object(bw.subprocess, "run", side_effect=fake_fail):
            result = bw.process_weight_task(self.task(heel_model="shoe"))
        self.assertFalse(result.ok)
        self.assertIn("simulated failure", result.error)
        self.assertEqual(self.blend.read_bytes(), b"original blend bytes")
        self.assertEqual(list(self.tmp.glob("*.weight_stage_*.blend")), [])
        self.assertEqual(len(list(self.tmp.glob("sample_bak_*.blend"))), 1)

    def test_analyze_mode(self) -> None:
        def fake_analyze(cmd, **kwargs):
            idx = cmd.index("--")
            config = json.loads(Path(cmd[idx + 1]).read_text("utf-8"))
            self.assertTrue(config["analyze_only"])
            Path(cmd[idx + 2]).write_text(json.dumps({
                "ok": True, "mode": "analyze",
                "resolved_bones": {"foot01_L": {"actual": "cf_J_Foot01_L", "match": "exact", "score": 1.0}},
                "armature_bones": ["cf_J_Foot01_L"],
                "manifest_fields": {"foot01": "-3", "foot02": "26", "toes01": "-37"},
                "warnings": [],
            }), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with mock.patch.object(bw.subprocess, "run", side_effect=fake_analyze):
            report = bw.analyze_weight(self.task(heel_model="shoe"))
        self.assertEqual(report["manifest_fields"]["foot01"], "-3")
        self.assertEqual(self.blend.read_bytes(), b"original blend bytes")
        self.assertEqual(list(self.tmp.glob("*.analyze_only.blend")), [])


if __name__ == "__main__":
    unittest.main()
