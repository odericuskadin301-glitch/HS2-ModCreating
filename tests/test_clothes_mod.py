"""无额外骨骼单材质衣物 mod 生成模块测试。"""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

import blend_extract
import blender_skin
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


def _sample_blend() -> Path | None:
    candidates = [
        TOOL_DIR.parent.parent / "ModWork" / "blendModel" / "莉音" / "模板1.blend",
        TOOL_DIR.parent.parent / "ModWork" / "blendModel" / "莉音" / "模板.blend",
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
            "animatorEditor0.AlignMeshWithSkinnedMeshRenderer(meshId=meshId)",
            "animatorEditor0.AddMaterialToEditor(unityEditor0.Parser.Cabinet.Components[27])",
            "animatorEditor0.SetSubMeshMaterial(meshId=meshId, subMeshId=0, material=0)",
            'image0 = ImportTexture(path="D:\\work\\M.png")',
            "animatorEditor0.AddTexture(image=image0)",
            "animatorEditor0.SetMaterialTexture(id=0, index=7, editor=unityEditor0, texIndex=0)",
            "unityEditor0.SaveUnity3d(keepBackup=False, backupExtension=\".unit-y3d\", background=False, clearMainAsset=True, pathIDsMode=-1)",
        ):
            self.assertIn(needle, script)

    def test_blend_mode_requires_garment_name(self) -> None:
        sb3u = clothes_mod.find_default_sb3u()
        if not sb3u:
            self.skipTest("本机缺少 SB3U")
        with tempfile.TemporaryDirectory() as tmp:
            fake_blend = Path(tmp) / "demo.blend"
            fake_blend.write_bytes(b"")
            task = clothes_mod.ClothesModTask(
                mod_name="Demo", output_dir=str(Path(tmp) / "out"), sb3u_exe=sb3u, mod_type=244,
                blend_file=str(fake_blend), garment_name="",
                blender_exe=blender_skin.find_default_blender(),
            )
            with self.assertRaises(clothes_mod.ClothesModError) as ctx:
                clothes_mod.validate_clothes_task(task)
            self.assertIn("衣物名称", str(ctx.exception))

    def test_blend_extract_resolve_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(blend_extract.BlendExtractError):
                blend_extract.resolve_blend_file(str(Path(tmp) / "missing.blend"))
            with self.assertRaises(blend_extract.BlendExtractError):
                blend_extract.resolve_blender_exe(str(Path(tmp) / "missing_blender.exe"))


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
            # AssetBundle 内部名保持模板值（与正常显示的同款 mod 一致）
            self.assertEqual(report["assetbundle_name"], "list/characustom/09.unity3d")
            self.assertEqual(report["root_name"], "TestClothesE2E")
            self.assertIn("Armature", report["root_children"])
            self.assertEqual(report["renderer"]["type"], "SkinnedMeshRenderer")
            self.assertGreater(report["renderer"]["bones"], 0)
            self.assertEqual(report["material"]["name"], "AIT cloth")
            self.assertEqual(report["texture"]["name"], "TestClothesE2E_tex")
            self.assertEqual(report["cmpclothes"]["rendCheckVisible"], [report["renderer"]["path_id"]])
            self.assertEqual(report["cmpclothes"]["rendNormal01"], [])
            self.assertEqual(report["mesh"]["submeshes"], 1)
            self.assertEqual(report["counts"].get("Material"), 1)
            self.assertEqual(report["counts"].get("Texture2D"), 1)
            # AssetBundle 预加载表必须包含挂回的 CmpClothes 与 MonoScript，容器不能有同名条目
            # （否则游戏日志报 referenced script (Unknown) is missing，衣物不显示）
            self.assertTrue(report.get("preload_has_cmpclothes"))
            self.assertTrue(report.get("preload_has_scripts"))
            keys = report.get("container_keys", [])
            self.assertEqual(len(keys), len(set(keys)), "AssetBundle 容器存在同名条目")
            # SB3U 写入 AssetBundle 容器时会把资源名转小写
            self.assertIn("testclothese2e", keys)
            self.assertIn("testclothese2e_tex", keys)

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


@unittest.skipUnless(
    clothes_mod.find_default_sb3u() and blender_skin.find_default_blender() and _sample_blend(),
    "本机缺少 SB3U、Blender 或莉音 .blend 样本",
)
class ClothesModBlendExtractTests(unittest.TestCase):
    def test_scan_garments(self) -> None:
        blend = _sample_blend()
        self.assertIsNotNone(blend)
        report = blend_extract.scan_garments(str(blend), blender_skin.find_default_blender())
        names = [c["name"] for c in report.get("candidates", [])]
        self.assertIn("glove", names)
        glove = next(c for c in report["candidates"] if c["name"] == "glove")
        self.assertEqual(glove.get("armature"), "Armature")
        self.assertTrue(glove.get("materials_used"))

    def test_generate_from_blend(self) -> None:
        blend = _sample_blend()
        blender = blender_skin.find_default_blender()
        sb3u = clothes_mod.find_default_sb3u()
        self.assertTrue(blend and blender and sb3u)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            task = clothes_mod.ClothesModTask(
                mod_name="TestBlendGlove", output_dir=str(out), preview_image="",
                sb3u_exe=sb3u, mod_type=244,
                blend_file=str(blend), garment_name="glove", blender_exe=blender,
            )
            result = clothes_mod.generate_clothes_mod(task)
            self.assertTrue(result.ok, result.error)
            rep = result.report
            be = rep.get("blender_extract") or {}
            self.assertEqual(be.get("object"), "glove")
            self.assertEqual(be.get("texture_method"), "copied_source")
            self.assertTrue(be.get("fbx_file"))
            self.assertTrue(be.get("texture_file"))
            self.assertEqual(rep["renderer"]["type"], "SkinnedMeshRenderer")
            self.assertGreater(rep["renderer"]["bones"], 0)
            self.assertEqual(rep["mesh"]["submeshes"], 1)
            self.assertGreater(rep["mesh"]["vertices"], 0)
            self.assertGreater(rep["texture"]["width"], 0)
            self.assertEqual(rep["cmpclothes"]["rendCheckVisible"], [rep["renderer"]["path_id"]])
            self.assertEqual(rep["cmpclothes"]["rendNormal01"], [])
            self.assertTrue(rep.get("preload_has_cmpclothes"))
            self.assertTrue(rep.get("preload_has_scripts"))
            self.assertTrue((out / "TestBlendGlove.zipmod").is_file())
            preview = out / "abdata" / "chara" / "TestBlendGlove.png"
            self.assertTrue(preview.is_file())
            from PIL import Image
            with Image.open(preview) as im:
                self.assertLessEqual(max(im.size), 512)


if __name__ == "__main__":
    unittest.main()
