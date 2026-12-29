"""core 模块的单元测试。运行：python -m unittest discover -s tests -v"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

import core


class CoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hs2_mod_tool_test_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_generate_mod_id_seeded_by_datetime(self) -> None:
        seed = 1700000000123456
        first = core.generate_mod_id(seed)
        self.assertEqual(first, core.generate_mod_id(seed))
        self.assertNotEqual(first, core.generate_mod_id(seed + 1))
        self.assertTrue(10_000_000 <= first <= 99_999_999)

    def test_all_template_types(self) -> None:
        for kind in core.TEMPLATE_LABELS:
            with self.subTest(kind=kind):
                folder = core.create_sample_template(self.tmp / kind, kind)
                name = f"Test_{kind}"
                task = core.ModTask(
                    template_type=kind,
                    mod_name=name,
                    mod_address=str(folder),
                    mod_type=244 if kind in ("clothes", "bone_clothes") else None,
                    foot01="1.25" if kind == "heels" else None,
                    foot02="-0.5" if kind == "heels" else None,
                    toes01="3" if kind == "heels" else None,
                )
                result = core.process_task(task)
                self.assertTrue(result.ok, result.error)
                self.assertIsNotNone(result.mod_id)

                manifest = (folder / "manifest.xml").read_text("utf-8")
                for tag in ("guid", "name", "author"):
                    self.assertIn(f"<{tag}>{name}</{tag}>", manifest)

                csv_file = next(folder.rglob("*.csv"))
                text = csv_file.read_text("utf-8-sig")
                lines = text.splitlines()
                self.assertIn(f"{result.mod_id},{name},{name},{name},chara/{name}.unity3d", lines[-1])
                self.assertIn(f"chara/{name}.unity3d", text)
                if kind in ("clothes", "bone_clothes"):
                    self.assertTrue(lines[0].startswith("244,"))
                else:
                    self.assertTrue(lines[0].startswith("300,"))
                self.assertTrue((folder / "abdata" / "chara" / f"{name}.unity3d").exists())
                self.assertFalse((folder / "abdata" / "chara" / "template.unity3d").exists())

                if kind == "heels":
                    heels = (folder / "manifest.xml").read_text("utf-8")
                    self.assertIn('<roll vec="1.25,0,0"', heels)
                    self.assertIn('<roll vec="-0.5,0,0"', heels)
                    self.assertIn('<roll vec="3,0,0"', heels)
                    self.assertIn(f'<heel id="{result.mod_id}">', heels)
                    self.assertIn(f",{result.mod_id}", lines[-1])

    def test_real_hs2_heels_manifest(self) -> None:
        """回归测试：真实 HS2 高跟鞋模板把 <AI_HeelsData> 写在 manifest.xml 内。"""
        folder = core.create_sample_template(self.tmp / "real_heels", "heels")
        (folder / "manifest.xml").write_text(
            '<manifest schema-ver="1">\n'
            '    <guid>[fll]shoe</guid>\n'
            '    <name>[fll]shoe</name>\n'
            '    <version>1.0.0</version>\n'
            '    <author>[fll]shoe</author>\n'
            '    <description>[fll]shoe</description>\n'
            '    <AI_HeelsData>\n'
            '        <heel id="05067">\n'
            '            <root vec="0,0.4,0" />\n'
            '            <foot01>\n'
            '                <roll vec="-3,0,0" min="0,0,0" max="35,360,360" />\n'
            '                <move vec="0,0,0" />\n'
            '                <scale vec="1,1,1" />\n'
            '            </foot01>\n'
            '            <foot02>\n'
            '                <roll vec="38.0,0,0" min="0,0,0" max="35,360,360" />\n'
            '                <move vec="0,0,0" />\n'
            '                <scale vec="1,1,1" />\n'
            '            </foot02>\n'
            '            <toes01 fixed="true">\n'
            '                <roll vec="-43,0,0" />\n'
            '                <move vec="0,0,0" />\n'
            '                <scale vec="1,1,1" />\n'
            '            </toes01>\n'
            '        </heel>\n'
            '    </AI_HeelsData>\n'
            '</manifest>\n',
            encoding="utf-8",
        )
        result = core.process_task(core.ModTask(
            template_type="heels", mod_name="RealHeels", mod_address=str(folder),
            foot01="10", foot02="38.5", toes01="-43",
        ))
        self.assertTrue(result.ok, result.error)
        content = (folder / "manifest.xml").read_text("utf-8")
        self.assertIn('<guid>RealHeels</guid>', content)
        self.assertIn('<name>RealHeels</name>', content)
        self.assertIn('<author>RealHeels</author>', content)
        self.assertIn(f'<heel id="{result.mod_id}">', content)
        self.assertIn('<roll vec="10,0,0" min="0,0,0" max="35,360,360" />', content)
        self.assertIn('<roll vec="38.5,0,0" min="0,0,0" max="35,360,360" />', content)
        self.assertIn('<roll vec="-43,0,0" />', content)
        csv_text = next(folder.rglob("*.csv")).read_text("utf-8-sig")
        self.assertIn(str(result.mod_id), csv_text.splitlines()[-1])

    def test_heels_xml_variant_attributes(self) -> None:
        folder = core.create_sample_template(self.tmp / "heels_alt", "heels")
        heels_file = folder / "abdata" / "list" / "characustom" / "heels.xml"
        heels_file.write_text(
            '<root>\n'
            '  <foot01 roll vec="0.1"/>\n'
            '  <foot02><roll vec = 0.2 /></foot02>\n'
            '  <toes01><roll>-0.3</roll></toes01>\n'
            '</root>\n',
            encoding="utf-8",
        )
        result = core.process_task(core.ModTask(
            template_type="heels", mod_name="AltHeels", mod_address=str(folder),
            foot01="10", foot02="20", toes01="30",
        ))
        self.assertTrue(result.ok, result.error)
        content = heels_file.read_text("utf-8")
        self.assertIn('<foot01 roll vec="10"/>', content)
        self.assertIn('<foot02><roll vec = 20 /></foot02>', content)
        self.assertIn('<toes01><roll>30</roll></toes01>', content)

    def test_headerless_csv_with_overrides(self) -> None:
        folder = core.create_sample_template(self.tmp / "no_header", "hair")
        csv_file = next(folder.rglob("*.csv"))
        csv_file.write_text('99999,OrigName,OrigName,OrigName,chara/orig.unity3d\r\n',
                            encoding="utf-8-sig")
        result = core.process_task(core.ModTask(
            template_type="hair", mod_name="NoHeader", mod_address=str(folder),
            csv_column_overrides={"ID": 0, "Name": 1, "MainData": 2,
                                  "ThumbTex": 3, "MainAB": 4},
        ))
        self.assertTrue(result.ok, result.error)
        content = csv_file.read_text("utf-8-sig")
        self.assertIn(f"{result.mod_id},NoHeader,NoHeader,NoHeader,chara/NoHeader.unity3d", content)
        self.assertIn("\r\n", csv_file.read_bytes().decode("utf-8-sig"))

    def test_validation_errors(self) -> None:
        folder = core.create_sample_template(self.tmp / "err", "clothes")
        cases = [
            core.ModTask("clothes", "Bad/Name", str(folder), mod_type=240),
            core.ModTask("clothes", "Valid", str(self.tmp / "missing"), mod_type=240),
            core.ModTask("clothes", "Valid", str(folder), mod_type=None),
            core.ModTask("clothes", "Valid", str(folder), mod_type=999),
            core.ModTask("heels", "Valid", str(folder), foot01="abc", foot02="1", toes01="1"),
        ]
        for task in cases:
            with self.subTest(name=task.mod_name, mod_type=task.mod_type):
                result = core.process_task(task)
                self.assertFalse(result.ok)
                self.assertTrue(result.error)

    def test_existing_target_unity3d_is_not_overwritten(self) -> None:
        from unittest.mock import patch

        folder = core.create_sample_template(self.tmp / "collision", "hair")
        chara = folder / "abdata" / "chara"
        source = chara / "template.unity3d"
        blocker = chara / "Taken.unity3d"
        blocker.write_bytes(b"existing")
        manifest_before = (folder / "manifest.xml").read_text("utf-8")
        with patch.object(core, "_unity3d_targets", return_value=[(source, blocker)]):
            result = core.process_task(core.ModTask("hair", "Taken", str(folder)))
        self.assertFalse(result.ok)
        self.assertIn("目标文件已存在", result.error or "")
        self.assertEqual(blocker.read_bytes(), b"existing")
        # 预检在修改任何文件之前触发
        self.assertEqual((folder / "manifest.xml").read_text("utf-8"), manifest_before)

    def test_idempotency_and_unique_ids(self) -> None:
        folders = [core.create_sample_template(self.tmp / f"case_{i}", "hair") for i in range(3)]
        tasks = [core.ModTask("hair", f"Case{i}", str(f)) for i, f in enumerate(folders)]
        used_ids: set[int] = set()
        results = [core.process_task(t, used_ids=used_ids) for t in tasks]
        self.assertTrue(all(r.ok for r in results))
        ids = [r.mod_id for r in results]
        self.assertEqual(len(set(ids)), 3)
        # 再次运行已完成处理的模板，不应报错
        for task in tasks:
            again = core.process_task(task)
            self.assertTrue(again.ok, again.error)

    def test_backup_created(self) -> None:
        folder = core.create_sample_template(self.tmp / "backup_case", "hair")
        result = core.process_task(core.ModTask("hair", "BackedUp", str(folder), backup=True))
        self.assertTrue(result.ok, result.error)
        backups = list(self.tmp.glob("backup_case_bak_*"))
        self.assertEqual(len(backups), 1)
        self.assertTrue((backups[0] / "manifest.xml").exists())


if __name__ == "__main__":
    unittest.main()
