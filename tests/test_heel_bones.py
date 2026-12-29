"""heel_bones 柔性脚骨匹配单元测试（纯 Python，无需 bpy）。"""

from __future__ import annotations

import unittest

import heel_bones as hb


def make_bones(names: list[str]) -> list[hb.BoneInfo]:
    return [hb.BoneInfo(n) for n in names]


class HeelBonesTests(unittest.TestCase):
    def test_normalize_and_core(self) -> None:
        self.assertEqual(hb.normalize_bone_name("cf_J_Foot01.l"), "cf_j_foot01_l")
        self.assertEqual(hb.normalize_bone_name("cf-J-Foot01-L"), "cf_j_foot01_l")
        self.assertEqual(hb.normalize_bone_name("CF_J_FOOT01_L"), "cf_j_foot01_l")
        self.assertEqual(hb.normalize_bone_name("足首.L"), "足首_l")
        self.assertEqual(hb.normalized_core("cf_J_Foot01_L"), "foot01_l")
        self.assertEqual(hb.normalized_core("J_Foot_01_R"), "foot01_r")
        self.assertEqual(hb.parse_side("cf_J_Foot01.L"), "L")
        self.assertEqual(hb.parse_side("足先.R"), "R")

    def test_canonical_exact_match(self) -> None:
        names = list(hb.CANONICAL.values()) + ["cf_J_Foot02_s_L", "root", "cf_J_Spine02"]
        resolved = hb.resolve_foot_bones(make_bones(names))
        self.assertEqual(set(resolved), set(hb.SLOTS))
        for slot, match in resolved.items():
            self.assertEqual(match.actual, hb.CANONICAL[slot])
            self.assertEqual(match.match, "exact")
            self.assertEqual(match.score, 1.0)

    def test_normalized_variants(self) -> None:
        for names in (
            ["cf_J_Foot01.l", "cf_J_Foot02.l", "cf_J_Toes01.l",
             "cf_J_Foot01_R", "cf_J_Foot02_R", "cf_J_Toes01_R"],
            ["cf-J-Foot01-L", "cf-J-Foot02-L", "cf-J-Toes01-L",
             "cf-J-Foot01-R", "cf-J-Foot02-R", "cf-J-Toes01-R"],
            ["CF_J_FOOT01_L", "CF_J_FOOT02_L", "CF_J_TOES01_L",
             "CF_J_FOOT01_R", "CF_J_FOOT02_R", "CF_J_TOES01_R"],
        ):
            with self.subTest(first=names[0]):
                resolved = hb.resolve_foot_bones(make_bones(names))
                self.assertEqual(resolved["foot01_L"].actual, names[0])
                self.assertEqual(resolved["foot01_L"].match, "normalized")

    def test_feature_matching_different_scheme(self) -> None:
        # 角色词+序号用下划线分隔、且无 cf 前缀：归一化后即与规范名等价
        names = ["J_Foot_01_L", "J_Foot_02_L", "J_Toes_01_L",
                 "J_Foot_01_R", "J_Foot_02_R", "J_Toes_01_R"]
        resolved = hb.resolve_foot_bones(make_bones(names))
        self.assertEqual(resolved["foot01_L"].actual, "J_Foot_01_L")
        self.assertEqual(resolved["foot02_L"].actual, "J_Foot_02_L")
        self.assertEqual(resolved["toes01_L"].actual, "J_Toes_01_L")
        self.assertEqual(resolved["foot01_L"].match, "normalized")

        # 角色词不同（Ankle 代替 Foot）：需走特征打分路径
        ankle_names = ["cf_J_Ankle01_L", "cf_J_Ankle02_L", "cf_J_Toes01_L",
                       "cf_J_Ankle01_R", "cf_J_Ankle02_R", "cf_J_Toes01_R"]
        resolved2 = hb.resolve_foot_bones(make_bones(ankle_names))
        self.assertEqual(resolved2["foot01_L"].actual, "cf_J_Ankle01_L")
        self.assertEqual(resolved2["foot02_L"].actual, "cf_J_Ankle02_L")
        self.assertEqual(resolved2["foot01_L"].match, "feature")

    def test_mirror_s_bone_is_penalized(self) -> None:
        names = [
            "cf_J_Foot01_L", "cf_J_Foot02_L", "cf_J_Foot02_s_L", "cf_J_Toes01_L",
            "cf_J_Foot01_R", "cf_J_Foot02_R", "cf_J_Toes01_R",
        ]
        resolved = hb.resolve_foot_bones(make_bones(names))
        self.assertEqual(resolved["foot02_L"].actual, "cf_J_Foot02_L")

    def test_manual_override(self) -> None:
        names = list(hb.CANONICAL.values()) + ["CustomFoot_L"]
        resolved = hb.resolve_foot_bones(make_bones(names), {"foot01_L": "CustomFoot_L"})
        self.assertEqual(resolved["foot01_L"].actual, "CustomFoot_L")
        self.assertEqual(resolved["foot01_L"].match, "manual")

    def test_manual_override_missing_raises(self) -> None:
        with self.assertRaises(hb.HeelBoneMatchError):
            hb.resolve_foot_bones(make_bones(list(hb.CANONICAL.values())),
                                  {"foot01_L": "NoSuchBone"})

    def test_ambiguity_reports_candidates(self) -> None:
        names = ["cf_J_Foot01.l", "cf-J-Foot01-L", "CF_J_FOOT01_L"] + list(hb.CANONICAL.values())[1:]
        with self.assertRaises(hb.HeelBoneMatchError) as ctx:
            hb.resolve_foot_bones(make_bones(names))
        report = hb.format_ambiguity_report(ctx.exception)
        self.assertIn("不唯一", report)
        self.assertIn("cf_J_Foot01.l", report)

    def test_foot01_never_matches_foot02(self) -> None:
        names = ["cf_J_Foot02_L", "cf_J_Foot01_R", "cf_J_Foot02_R",
                 "cf_J_Toes01_L", "cf_J_Toes01_R"]
        with self.assertRaises(hb.HeelBoneMatchError):
            hb.resolve_foot_bones(make_bones(names))

    def test_hierarchy_bonus(self) -> None:
        # foot01 -> foot02 -> toes01 父子链，规范名之外的角色命名也应解析正确
        bones = [
            hb.BoneInfo("Ankle_L", None, (0.1, 0, 0), (0.1, 0, 0.1)),
            hb.BoneInfo("FootMid_L", "Ankle_L", (0.1, 0, 0.1), (0.1, 0, 0.2)),
            hb.BoneInfo("ToeTip_L", "FootMid_L", (0.1, 0, 0.2), (0.1, 0, 0.3)),
            hb.BoneInfo("Ankle_R", None, (-0.1, 0, 0), (-0.1, 0, 0.1)),
            hb.BoneInfo("FootMid_R", "Ankle_R", (-0.1, 0, 0.1), (-0.1, 0, 0.2)),
            hb.BoneInfo("ToeTip_R", "FootMid_R", (-0.1, 0, 0.2), (-0.1, 0, 0.3)),
        ]
        with self.assertRaises(hb.HeelBoneMatchError):
            # 无角色关键词，应要求手工确认
            hb.resolve_foot_bones(bones)
        resolved = hb.resolve_foot_bones(
            bones, {"foot01_L": "Ankle_L", "foot02_L": "FootMid_L", "toes01_L": "ToeTip_L",
                    "foot01_R": "Ankle_R", "foot02_R": "FootMid_R", "toes01_R": "ToeTip_R"}
        )
        self.assertEqual(resolved["foot02_L"].actual, "FootMid_L")


if __name__ == "__main__":
    unittest.main()
