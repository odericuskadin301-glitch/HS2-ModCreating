"""HS2 高跟鞋六根脚骨的柔性匹配（纯 Python，不依赖 bpy）。

六个语义槽位：foot01_L/R、foot02_L/R、toes01_L/R，标准名：
    cf_J_Foot01_L/R、cf_J_Foot02_L/R、cf_J_Toes01_L/R

分级匹配：
    0 级  用户手工指定（heel_bones 覆盖）
    1 级  严格同名
    2 级  规范化同名（全角/大小写/分隔符/左右后缀统一）
    3 级  角色词 + 序号 + 左右 + 骨架层级 + 左右镜像联合打分
    4 级  序列相似度（仅作辅助分，不单独决定）

任一槽位无法可靠匹配，或最高分与第二候选差距不足，均抛出 HeelBoneMatchError
并附带候选与分数，交由界面让用户手工确认。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

SLOTS: tuple[str, ...] = (
    "foot01_L", "foot02_L", "toes01_L",
    "foot01_R", "foot02_R", "toes01_R",
)

CANONICAL: dict[str, str] = {
    "foot01_L": "cf_J_Foot01_L", "foot01_R": "cf_J_Foot01_R",
    "foot02_L": "cf_J_Foot02_L", "foot02_R": "cf_J_Foot02_R",
    "toes01_L": "cf_J_Toes01_L", "toes01_R": "cf_J_Toes01_R",
}

# 每个槽位的语义特征
SLOT_FEATURES: dict[str, dict[str, object]] = {
    "foot01_L": {"roles": ("foot", "ankle", "足首"), "index": ("01", "1"), "side": "L"},
    "foot01_R": {"roles": ("foot", "ankle", "足首"), "index": ("01", "1"), "side": "R"},
    "foot02_L": {"roles": ("foot", "ankle", "足首"), "index": ("02", "2"), "side": "L"},
    "foot02_R": {"roles": ("foot", "ankle", "足首"), "index": ("02", "2"), "side": "R"},
    "toes01_L": {"roles": ("toes", "toe", "足先", "つま先"), "index": ("01", "1"), "side": "L"},
    "toes01_R": {"roles": ("toes", "toe", "足先", "つま先"), "index": ("01", "1"), "side": "R"},
}

_PREFIX_TOKENS = ("cf", "j", "bone", "b", "def", "org", "mmd", "hs2", "cf_j")
_SIDE_LEFT = ("l", "left", "左")
_SIDE_RIGHT = ("r", "right", "右")
_ROLE_TOKEN_RE = re.compile(r"(foot|ankle|toes|toe|足首|足先|つま先)")
_INDEX_RE = re.compile(r"(?<!\d)(0?[123])(?!\d)")


class HeelBoneMatchError(Exception):
    """脚骨匹配失败或存在歧义，需要用户手工确认。"""

    def __init__(self, message: str, candidates: dict[str, list[tuple[str, float]]] | None = None):
        super().__init__(message)
        self.candidates = candidates or {}


@dataclass
class BoneInfo:
    name: str
    parent: str | None = None
    head: tuple[float, float, float] = (0.0, 0.0, 0.0)
    tail: tuple[float, float, float] = (0.0, 0.0, 0.0)


@dataclass
class BoneMatch:
    actual: str
    match: str  # manual | exact | normalized | feature
    score: float

    def to_dict(self) -> dict[str, object]:
        return {"actual": self.actual, "match": self.match, "score": round(self.score, 4)}


def normalize_bone_name(name: str) -> str:
    """全角转半角、大小写统一、分隔符归一、左右后缀统一。"""
    text = unicodedata.normalize("NFKC", str(name)).strip().lower()
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[-.·・]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_")
    parts = text.split("_")
    # 统一左右后缀
    if parts and parts[-1] in _SIDE_LEFT:
        parts[-1] = "l"
    elif parts and parts[-1] in _SIDE_RIGHT:
        parts[-1] = "r"
    text = "_".join(parts)
    # 合并 foot_01 -> foot01（数字后可能紧跟 _l/_r，不能用 \b）
    text = re.sub(r"(foot|toes|toe)_(0?[123])(?!\d)", r"\1\2", text)
    return text


def normalized_core(name: str) -> str:
    """去掉常见前缀后得到的核心归一化名，例如 cf_J_Foot01_L -> foot01_l。"""
    norm = normalize_bone_name(name)
    parts = norm.split("_")
    while len(parts) > 2 and parts[0] in _PREFIX_TOKENS:
        parts.pop(0)
    # 前缀剥离后可能暴露出 foot_01 形式，再合并一次
    return re.sub(r"(foot|toes|toe)_(0?[123])(?!\d)", r"\1\2", "_".join(parts))


def parse_side(name: str) -> str | None:
    parts = normalize_bone_name(name).split("_")
    if parts and parts[-1] in ("l", "left", "左"):
        return "L"
    if parts and parts[-1] in ("r", "right", "右"):
        return "R"
    # 部分命名把左右放在中间，如 L_Foot01
    for part in parts[:-1]:
        if part in ("l", "left", "左"):
            return "L"
        if part in ("r", "right", "右"):
            return "R"
    return None


def is_mirror_s_bone(name: str) -> bool:
    """判断是否为 _s 镜像骨骼（如 cf_J_Foot02_s_L）。"""
    parts = normalize_bone_name(name).split("_")
    return "_s" in parts or parts.count("s") > 0 and parts[-2:-1] == ["s"]


def _sequence_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def _is_descendant(bone_name: str, ancestor_name: str, by_name: dict[str, BoneInfo]) -> bool:
    seen: set[str] = set()
    cur = bone_name
    while cur and cur not in seen:
        seen.add(cur)
        info = by_name.get(cur)
        if info is None:
            return False
        if info.parent == ancestor_name:
            return True
        cur = info.parent or ""
    return False


def _mirror_score(left: BoneInfo, right: BoneInfo) -> float:
    """Rest 头尾位置是否左右镜像（X 取反，Y/Z 接近）。"""
    pairs = ((left.head, right.head), (left.tail, right.tail))
    diffs = []
    for a, b in pairs:
        diffs.append(abs(a[0] + b[0]))
        diffs.append(abs(a[1] - b[1]))
        diffs.append(abs(a[2] - b[2]))
    scale = max(1e-6, max(abs(v) for p in pairs for a in (p[0], p[1]) for v in a))
    max_diff = max(diffs)
    if max_diff <= 0.02 * scale:
        return 1.0
    if max_diff <= 0.10 * scale:
        return 0.5
    return 0.0


def _slot_candidates(slot: str, bones: list[BoneInfo], by_name: dict[str, BoneInfo]) -> list[BoneMatch]:
    feat = SLOT_FEATURES[slot]
    want_side = str(feat["side"])
    want_roles = tuple(str(x) for x in feat["roles"])
    want_index = tuple(str(x) for x in feat["index"])
    canonical = CANONICAL[slot]
    canonical_core = normalized_core(canonical)
    slot_role = slot.split("_")[0]

    scored: list[BoneMatch] = []
    for bone in bones:
        side = parse_side(bone.name)
        if side is not None and side != want_side:
            # 左右语义不能混
            continue
        norm = normalize_bone_name(bone.name)
        core = normalized_core(bone.name)

        # 1/2 级：严格同名与规范化同名
        if bone.name == canonical:
            scored.append(BoneMatch(bone.name, "exact", 1.0))
            continue
        if core == canonical_core or norm == normalize_bone_name(canonical):
            base = 0.98 if not is_mirror_s_bone(bone.name) else 0.72
            scored.append(BoneMatch(bone.name, "normalized", base))
            continue

        # 3 级：角色词 + 序号 + 左右 + 层级 + 镜像 + 相似度
        has_role = any(role in norm for role in want_roles)
        if not has_role:
            continue
        numbers = _INDEX_RE.findall(core)
        if numbers:
            if not any(num.lstrip("0") == idx.lstrip("0") for num in numbers for idx in want_index):
                # 明确带错序号（如把 Foot02 匹配给 Foot01）直接排除
                continue
            index_score = 0.25
        else:
            index_score = 0.08

        score = 0.30 + index_score  # 角色 + 序号
        score += 0.15 if side == want_side else 0.0

        # _s 镜像骨降权；只有候选本身带 _s 或用户指定时才接受
        if is_mirror_s_bone(bone.name):
            score -= 0.35

        # 相似度辅助分（不单独决定）
        score += min(0.08, 0.08 * _sequence_similarity(core, canonical_core))

        # 层级与镜像校验作为得分加成，而非硬性过滤（骨架可能命名体系不同）
        other_slot = {"foot01": "foot02", "foot02": "foot01", "toes01": "foot02"}.get(slot_role)
        # 记录候选以便后续层级评估
        scored.append(BoneMatch(bone.name, "feature", round(score, 4)))

    # 层级与左右成对、镜像校验：对 feature 级候选做加成
    for item in scored:
        if item.match != "feature":
            continue
        bone = by_name[item.actual]
        bonus = 0.0
        if slot_role == "foot02":
            candidates_f1 = _best_for_role("foot01", want_side, scored, by_name)
            if candidates_f1 and _is_descendant(item.actual, candidates_f1, by_name):
                bonus += 0.10
        elif slot_role == "toes01":
            candidates_f1 = _best_for_role("foot01", want_side, scored, by_name)
            if candidates_f1 and _is_descendant(item.actual, candidates_f1, by_name):
                bonus += 0.08
        # 左右成对 + Rest 镜像
        opposite = "R" if want_side == "L" else "L"
        pair_candidates = [b for b in bones if parse_side(b.name) == opposite
                           and normalized_core(b.name).replace("_l", "").replace("_r", "")
                           == normalized_core(item.actual).replace("_l", "").replace("_r", "")]
        if pair_candidates:
            bonus += 0.04
            bonus += 0.04 * _mirror_score(bone, pair_candidates[0])
        item.score = round(min(1.0, item.score + bonus), 4)

    scored.sort(key=lambda x: -x.score)
    return scored


def _best_for_role(role: str, side: str, _scored: list[BoneMatch], by_name: dict[str, BoneInfo]) -> str | None:
    """找同侧、角色匹配的 foot01/foot02 骨骼（用于层级校验）。"""
    best: tuple[float, str] | None = None
    for name, info in by_name.items():
        if parse_side(name) != side:
            continue
        norm = normalize_bone_name(name)
        if role not in norm:
            continue
        score = _sequence_similarity(normalized_core(name), f"foot01_{side.lower()}")
        if best is None or score > best[0]:
            best = (score, name)
    return best[1] if best else None


def resolve_foot_bones(
    bones: list[BoneInfo],
    overrides: dict[str, str] | None = None,
    threshold: float = 0.68,
    gap: float = 0.05,
) -> dict[str, BoneMatch]:
    """解析六个脚骨槽位，返回 {slot: BoneMatch}。失败时抛 HeelBoneMatchError。

    overrides: 例如 {"foot01_L": "cf_J_Foot01_L"}，0 级优先级最高。
    """
    by_name = {b.name: b for b in bones}
    overrides = overrides or {}
    unknown = {k: v for k, v in overrides.items() if k in SLOTS and v not in by_name}
    if unknown:
        raise HeelBoneMatchError(f"手工指定的脚骨在骨架中不存在：{unknown}")

    result: dict[str, BoneMatch] = {}
    used: set[str] = set()
    all_candidates: dict[str, list[tuple[str, float]]] = {}

    for slot in SLOTS:
        if slot in overrides and overrides[slot]:
            name = overrides[slot]
            if name in used:
                raise HeelBoneMatchError(f"手工指定的脚骨被重复分配到多个槽位：{name}")
            result[slot] = BoneMatch(name, "manual", 1.0)
            used.add(name)
            all_candidates[slot] = [(name, 1.0)]
            continue

        candidates = _slot_candidates(slot, bones, by_name)
        candidates = [c for c in candidates if c.actual not in used]
        all_candidates[slot] = [(c.actual, c.score) for c in candidates[:5]]
        if not candidates:
            raise HeelBoneMatchError(f"找不到 {slot} 的候选脚骨", all_candidates)
        best, second = candidates[0], candidates[1] if len(candidates) > 1 else None
        if best.score < threshold:
            raise HeelBoneMatchError(
                f"{slot} 匹配分数过低（{best.actual}，{best.score:.2f} < {threshold:.2f}），请手工确认",
                all_candidates,
            )
        if second is not None and (best.score - second.score) < gap:
            lines = "\n".join(f"   {c.actual}（{c.score:.2f}）" for c in candidates[:3])
            raise HeelBoneMatchError(
                f"{slot} 匹配结果不唯一：\n{lines}\n请手工确认", all_candidates
            )
        result[slot] = best
        used.add(best.actual)

    return result


def format_ambiguity_report(error: HeelBoneMatchError) -> str:
    """把匹配歧义转成便于界面显示的候选清单。"""
    parts = [str(error)]
    for slot, candidates in error.candidates.items():
        if candidates:
            parts.append(f"{slot}: " + ", ".join(f"{name}({score:.2f})" for name, score in candidates))
    return "\n".join(parts)
