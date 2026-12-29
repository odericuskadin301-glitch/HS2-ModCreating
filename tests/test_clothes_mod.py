"""无额外骨骼单材质衣物 mod 生成模块测试。"""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

import clothes_mod


TOOL_DIR = Path(__file__).resolve().parent.parent


def _sample_fbx() -> Path | None:
    candidates = [
        TOOL_DIR.parent.parent / "ModWork" / "FBXModel" / "Kei" / "neiyi.fbx",
        TOOL_DIR.parent.parent / "ModWork" / "blendModel" / "简" / "top.fbx",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


class ClothesModUnitTests(unittest.TestCase):
    def test_validation_rejects_nonempty_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            out.mkdir()
            (out / "keep.txt").write_text("x", encoding="utf-8")
            task = clothes_mod.ClothesModTask(mod_name="Demo", output_dir=str(out))
            with self.assertRaises(clothes_mod.ClothesModError) as ctx:
                clothes_mod.validate_clothes_task(task)
            self.assertIn("非空", str(ctx.exception))

    def test_validation_rejects_bad_mod_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            task = clothes_mod.ClothesModTask(mod_name="bad/name", output_dir=str(Path(tmp) / "out"))
            with self.assertRaises(clothes_mod.ClothesModError):
                clothes_mod.validate_clothes_task(task)

    def test_build_sb3u_script_uses_expected_calls(self) -> None:
        script = clothes_mod.build_sb3u_script(
            Path(r"D:\out\abdata\chara\M.unity3d"),
            Path(r"D:\in\model.fbx"),
            Path(r"D:\work\M.png"),
            27,
        )
        for needle in (
            'OpenUnity3d(path="D:\\out\\abdata\\chara\\M.unity3d")',
            'OpenVirtualAnimator(componentIndex=1)',
            'frameId = animatorEditor0.GetFrameId("1")',
            'ImportFbx(path="D:\\in\\model.fbx", averageNormals=True, negateQuaternionFlips=True, forceTypeSampled=True)',
            "armature0 = imported0.Frames[0]",
            "animatorEditor0.MergeFrame(srcFrame=armature0, destParentId=0)",
            "animatorEditor0.ReplaceMeshRenderer(mesh=imported0.Meshes[0], frameId=frameId, merge=True, normals=\"Replace\", bones=\"Replace\", targetFullMesh=False)",
            "animatorEditor0.AddMaterialToEditor(unityEditor0.Parser.Cabinet.Components[27])",
            "animatorEditor0.SetSubMeshMaterial(meshId=meshId, subMeshId=0, material=0)",
            'image0 = ImportTexture(path="D:\\work\\M.png")',
            "animatorEditor0.AddTexture(image=image0)",
            "animatorEditor0.SetMaterialTexture(id=0, index=7, editor=unityEditor0, texIndex=0)",
            "unityEditor0.SaveUnity3d(keepBackup=False, backupExtension=\".unit-y3d\", background=False, clearMainAsset=True, pathIDsMode=-1)",
        ):
            self.assertIn(needle, script)


@unittest.skipUnless(
    clothes_mod.find_default_sb3u() and _sample_fbx(),
    "本机缺少 SB3U 22.3.5 或测试 FBX 样本",
)
class ClothesModEndToEndTests(unittest.TestCase):
    def test_generate_clothes_mod(self) -> None:
        sb3u = clothes_mod.find_default_sb3u()
        fbx = _sample_fbx()
        preview = TOOL_DIR / "resource" / "衣服mod模板" / "abdata" / "chara" / "qx.png"
        self.assertTrue(sb3u and fbx and preview.is_file())
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            task = clothes_mod.ClothesModTask(
                mod_name="TestClothesE2E",
                output_dir=str(out),
                preview_image=str(preview),
                fbx_file=str(fbx),
                texture_file=str(preview),
                sb3u_exe=sb3u,
                mod_type=240,
            )
            result = clothes_mod.generate_clothes_mod(task)
            self.assertTrue(result.ok, result.error)
            report = result.report
            self.assertEqual(report["assetbundle_name"], "TestClothesE2E")
            self.assertEqual(report["root_name"], "TestClothesE2E")
            self.assertIn("Armature", report["root_children"])
            self.assertEqual(report["renderer"]["type"], "SkinnedMeshRenderer")
            self.assertGreater(report["renderer"]["bones"], 0)
            self.assertEqual(report["material"]["name"], "AIT cloth")
            self.assertEqual(report["texture"]["name"], "TestClothesE2E")
            self.assertEqual(report["cmpclothes"]["rendCheckVisible"], [report["renderer"]["path_id"]])
            self.assertEqual(report["mesh"]["submeshes"], 1)
            self.assertEqual(report["counts"].get("Material"), 1)
            self.assertEqual(report["counts"].get("Texture2D"), 1)

            zip_path = out / "TestClothesE2E.zipmod"
            self.assertTrue(zip_path.is_file())
            self.assertEqual(result.zipmod_path, str(zip_path))
            with zipfile.ZipFile(zip_path) as zf:
                infos = zf.infolist()
                names = [i.filename for i in infos]
                self.assertEqual(
                    set(names),
                    {"manifest.xml", "abdata/chara/TestClothesE2E.png",
                     "abdata/chara/TestClothesE2E.unity3d",
                     "abdata/list/characustom/[qx]clothes.csv"},
                )
                self.assertTrue(all(i.compress_type == zipfile.ZIP_STORED for i in infos))

            self.assertTrue((out / "manifest.xml").is_file())
            self.assertTrue((out / "abdata" / "chara" / "TestClothesE2E.png").is_file())
            self.assertTrue((out / "abdata" / "chara" / "TestClothesE2E.unity3d").is_file())
            self.assertFalse((out / "abdata" / "chara" / "qx.png").exists())
            self.assertEqual([p.name for p in (out / "abdata" / "chara").glob("*.png")],
                             ["TestClothesE2E.png"])
            self.assertFalse((out / ".work").exists())

            # manifest / CSV 写入
            manifest = (out / "manifest.xml").read_text(encoding="utf-8")
            for tag in ("guid", "name", "author"):
                self.assertIn(f"<{tag}>TestClothesE2E</{tag}>", manifest)

            # 再次生成到同一非空目录必须失败且不破坏已有结果
            before = zip_path.read_bytes()
            again = clothes_mod.generate_clothes_mod(task)
            self.assertFalse(again.ok)
            self.assertIn("非空", again.error or "")
            self.assertEqual(zip_path.read_bytes(), before)

            # 模板本身保持不变
            tmpl = TOOL_DIR / "resource" / "衣服mod模板"
            self.assertTrue((tmpl / "abdata" / "chara" / "qx.png").is_file())
            self.assertTrue((tmpl / "abdata" / "chara" / "[qx]clothes.unity3d").is_file())
            self.assertIn("[qx]clothes", (tmpl / "manifest.xml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
