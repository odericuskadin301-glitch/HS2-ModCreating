"""贴图替换（Unity3D 无损重写）测试。

process/inspect 测试使用项目自带的真实高跟鞋模板 bundle（复制到临时目录操作），
需要环境安装 UnityPy 与 Pillow；缺失时自动跳过。
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path

import texture_repack as tr

try:
    import UnityPy  # noqa: F401
    from PIL import Image
    _DEPS_OK = True
except ImportError:  # pragma: no cover
    _DEPS_OK = False

_ROOT = Path(__file__).resolve().parents[1]
_REAL_BUNDLE = _ROOT / "resource" / "高跟鞋mod模板" / "abdata" / "chara" / "[fll]shoe.unity3d"
_HAVE_BUNDLE = _REAL_BUNDLE.is_file()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_png(path: Path, size: int = 64) -> None:
    img = Image.new("RGBA", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            px[x, y] = (
                (x * 4) % 256,
                (y * 4) % 256,
                (x + y) % 256,
                255 if (x + y) % 7 else 128,
            )
    img.save(path)


class TextureRepackValidationTests(unittest.TestCase):
    def test_validate_rejects_bad_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "a.unity3d"
            png = root / "b.png"
            bundle.write_bytes(b"bundle")
            png.write_bytes(b"png")
            existing = root / "exists.unity3d"
            existing.write_bytes(b"x")

            def expect_error(**kwargs) -> None:
                task = tr.TextureTask(**kwargs)
                with self.assertRaises(tr.TextureRepackError):
                    tr.validate_texture_task(task)

            expect_error(src_bundle="", src_png=str(png))
            expect_error(src_bundle=str(root / "missing.unity3d"), src_png=str(png))
            expect_error(src_bundle=str(bundle), src_png="")
            expect_error(src_bundle=str(bundle), src_png=str(root / "missing.png"))
            expect_error(src_bundle=str(bundle), src_png=str(bundle))
            expect_error(src_bundle=str(bundle), src_png=str(png), mipmap_count=0)
            expect_error(src_bundle=str(bundle), src_png=str(png), mipmap_count=17)
            expect_error(src_bundle=str(bundle), src_png=str(png), output_file=str(png))
            expect_error(src_bundle=str(bundle), src_png=str(png), output_file=str(existing))
            expect_error(src_bundle=str(bundle), src_png=str(png),
                         output_file=str(root / "no_dir" / "out.unity3d"))

            ok = tr.validate_texture_task(
                tr.TextureTask(src_bundle=str(bundle), src_png=str(png))
            )
            self.assertEqual(ok[0], bundle.resolve())
            self.assertEqual(ok[1], png.resolve())
            self.assertEqual(ok[2], bundle.resolve())
            self.assertEqual(ok[3], "")
            self.assertEqual(ok[4], tr.DEFAULT_MIPMAP_COUNT)


@unittest.skipUnless(_DEPS_OK, "需要 UnityPy 与 Pillow")
class TextureRepackUnityTests(unittest.TestCase):
    def test_inspect_bundle_lists_textures(self) -> None:
        if not _HAVE_BUNDLE:
            self.skipTest("缺少测试用模板 bundle")
        report = tr.inspect_bundle(_REAL_BUNDLE)
        self.assertEqual(report["file_count"], 1)
        self.assertGreaterEqual(len(report["textures"]), 3)
        names = [t["name"] for t in report["textures"]]
        self.assertIn("Down_D", names)
        for item in report["textures"]:
            self.assertGreater(item["width"], 0)
            self.assertGreater(item["height"], 0)
            self.assertTrue(item["format"])
        self.assertIn("Texture2D", report["objects"])

    def test_repack_to_new_file_verifies_and_preserves_source(self) -> None:
        if not _HAVE_BUNDLE:
            self.skipTest("缺少测试用模板 bundle")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "in.unity3d"
            shutil.copy2(_REAL_BUNDLE, bundle)
            png = root / "tex.png"
            _make_png(png, 64)
            out = root / "out_fixed.unity3d"
            before_hash = _sha256(bundle)

            report = tr.inspect_bundle(bundle)
            target_name = report["textures"][1]["name"]
            result = tr.process_texture_task(tr.TextureTask(
                src_bundle=str(bundle), src_png=str(png),
                output_file=str(out), texture=target_name, mipmap_count=13,
            ))
            self.assertTrue(result.ok, result.error)
            self.assertEqual(_sha256(bundle), before_hash)
            self.assertTrue(out.is_file())
            self.assertEqual(Path(result.output_file), out.resolve())
            self.assertEqual(result.report["texture"]["index"], 2)
            self.assertEqual(result.report["texture"]["name"], target_name)
            self.assertEqual(result.report["texture"]["replaced"]["format"], "RGBA32")
            self.assertEqual(result.report["texture"]["replaced"]["mipmap_count"], 5)
            self.assertTrue(all(result.report["checks"].values()))
            self.assertTrue(any("实际使用 5 层" in w for w in result.report["warnings"]))
            self.assertEqual(list(root.glob(".*repack_stage*")), [])

    def test_repack_inplace_creates_backup(self) -> None:
        if not _HAVE_BUNDLE:
            self.skipTest("缺少测试用模板 bundle")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "inplace.unity3d"
            shutil.copy2(_REAL_BUNDLE, bundle)
            png = root / "tex.png"
            _make_png(png, 64)
            before_hash = _sha256(bundle)
            before_size = bundle.stat().st_size

            result = tr.process_texture_task(tr.TextureTask(
                src_bundle=str(bundle), src_png=str(png),
                texture="#1", backup=True, mipmap_count=13,
            ))
            self.assertTrue(result.ok, result.error)
            self.assertEqual(Path(result.output_file), bundle.resolve())
            self.assertIsNotNone(result.backup_file)
            backup = Path(result.backup_file)
            self.assertTrue(backup.is_file())
            self.assertEqual(_sha256(backup), before_hash)
            self.assertNotEqual(bundle.stat().st_size, before_size)
            self.assertTrue(all(result.report["checks"].values()))
            self.assertEqual(list(root.glob(".*repack_stage*")), [])

            # 备份文件本身也能被 UnityPy 重新读取
            self.assertEqual(len(tr.inspect_bundle(backup)["textures"]), 3)

    def test_bad_texture_selector_fails_cleanly(self) -> None:
        if not _HAVE_BUNDLE:
            self.skipTest("缺少测试用模板 bundle")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "in.unity3d"
            shutil.copy2(_REAL_BUNDLE, bundle)
            png = root / "tex.png"
            _make_png(png, 32)
            before_hash = _sha256(bundle)
            result = tr.process_texture_task(tr.TextureTask(
                src_bundle=str(bundle), src_png=str(png),
                output_file=str(root / "out.unity3d"), texture="NoSuchTexture",
            ))
            self.assertFalse(result.ok)
            self.assertIn("找不到名为", result.error or "")
            self.assertEqual(_sha256(bundle), before_hash)
            self.assertFalse((root / "out.unity3d").exists())
            self.assertEqual(list(root.glob(".*repack_stage*")), [])

    def test_invalid_bundle_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "bad.unity3d"
            bundle.write_bytes(b"not a bundle")
            png = root / "tex.png"
            _make_png(png, 16)
            with self.assertRaises(tr.TextureRepackError):
                tr.inspect_bundle(bundle)
            result = tr.process_texture_task(tr.TextureTask(
                src_bundle=str(bundle), src_png=str(png),
                output_file=str(root / "out.unity3d"),
            ))
            self.assertFalse(result.ok)
            self.assertTrue(result.error)


if __name__ == "__main__":
    unittest.main()
