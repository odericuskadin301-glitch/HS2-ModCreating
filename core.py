"""HS2 mod 模板批量填写核心逻辑。

纯 Python 实现，不依赖 GUI，便于单元测试与命令行调用。
"""

from __future__ import annotations

import csv
import io
import random
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape as xml_escape

LogFn = Callable[[str, str], None]


class TemplateType(str, Enum):
    HAIR = "hair"
    ACCESSORY = "accessory"
    CLOTHES = "clothes"
    BONE_CLOTHES = "bone_clothes"
    HEELS = "heels"


TEMPLATE_LABELS: dict[str, str] = {
    TemplateType.HAIR.value: "头发 mod 模板",
    TemplateType.ACCESSORY.value: "饰品 mod 模板",
    TemplateType.CLOTHES.value: "衣服 mod 模板",
    TemplateType.BONE_CLOTHES.value: "带动骨衣服 mod 模板",
    TemplateType.HEELS.value: "高跟鞋 mod 模板",
}

CLOTHES_TYPES: dict[int, str] = {
    240: "上衣",
    241: "下衣",
    242: "内衣",
    243: "内裤",
    244: "手套",
    245: "裤袜",
    246: "袜子",
    247: "鞋子",
}

# CSV 列名别名（归一化后比较：去掉空白、下划线、连字符并转小写）
COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "ID": ("id",),
    "Name": ("name", "itemname", "modname"),
    "MainData": ("maindata", "data"),
    "ThumbTex": ("thumbtex", "thumb"),
    "MainAB": ("mainab", "ab"),
    "heelID": ("heelid", "heel"),
}

INVALID_FILENAME_CHARS = set('<>:"/\\|?*')
TEXT_ENCODINGS = ("utf-8-sig", "utf-8", "cp932", "shift_jis", "gbk", "latin-1")


class ModToolError(Exception):
    """模板处理过程中出现的、可向用户明确展示的错误。"""


@dataclass
class ModTask:
    template_type: str
    mod_name: str
    mod_address: str
    mod_type: int | None = None
    heel_id: int | None = None
    foot01: str | float | int | None = None
    foot02: str | float | int | None = None
    toes01: str | float | int | None = None
    backup: bool = False
    # 无表头 CSV 时手工指定的列索引（0 起），键为 ID/Name/MainData/ThumbTex/MainAB/heelID
    csv_column_overrides: dict[str, int] = field(default_factory=dict)


@dataclass
class ProcessResult:
    ok: bool
    mod_id: int | None = None
    lines: list[tuple[str, str]] = field(default_factory=list)
    changed_files: list[str] = field(default_factory=list)
    error: str | None = None


def _emit(log: LogFn | None, lines: list[tuple[str, str]], level: str, message: str) -> None:
    lines.append((level, message))
    if log is not None:
        log(level, message)


def generate_mod_id(seed: int | None = None) -> int:
    """以当前日期时间为种子生成 8 位随机 ID。"""
    if seed is None:
        seed = int(datetime.now().timestamp() * 1_000_000)
    return random.Random(seed).randint(10_000_000, 99_999_999)


def _unique_mod_id(used_ids: set[int] | None, prefer: int | None = None) -> int:
    if prefer is not None:
        if used_ids is None or prefer not in used_ids:
            if used_ids is not None:
                used_ids.add(prefer)
            return prefer
    counter = 0
    while True:
        value = generate_mod_id(int(datetime.now().timestamp() * 1_000_000) + counter * 7919)
        if used_ids is None or value not in used_ids:
            if used_ids is not None:
                used_ids.add(value)
            return value
        counter += 1


def read_text_keep_encoding(path: Path) -> tuple[str, str]:
    """读取文本并尽可能保留原编码与 BOM。"""
    raw = path.read_bytes()
    for encoding in TEXT_ENCODINGS:
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


def write_text_keep_encoding(path: Path, text: str, encoding: str) -> None:
    """按原编码写回文本，保持原始换行符。"""
    path.write_bytes(text.encode(encoding))


def _normalize_header(cell: str) -> str:
    return re.sub(r"[\s_\-]", "", cell.strip().lower())


def _detect_delimiter(text: str) -> str:
    sample = "\n".join(text.splitlines()[:8])
    if not sample.strip():
        return ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        return dialect.delimiter
    except csv.Error:
        return ","


def _find_header(rows: list[list[str]]) -> tuple[int, dict[str, int]] | None:
    """在前若干行中寻找包含 ID/Name 等列名的表头行。"""
    best: tuple[int, dict[str, int]] | None = None
    best_score = 0
    for index, row in enumerate(rows[:12]):
        normalized = [_normalize_header(cell) for cell in row]
        mapping: dict[str, int] = {}
        for key, aliases in COLUMN_ALIASES.items():
            for col, cell in enumerate(normalized):
                if cell in aliases:
                    mapping[key] = col
                    break
        score = len(mapping)
        if "ID" in mapping or "Name" in mapping:
            score += 1
        if score >= 3 and score > best_score:
            best_score = score
            best = (index, mapping)
    return best


def _set_cell(row: list[str], col: int, value: str) -> None:
    if col >= len(row):
        row.extend([""] * (col + 1 - len(row)))
    row[col] = value


def update_manifest(path: Path, mod_name: str, log: LogFn | None,
                    lines: list[tuple[str, str]], changed: list[str]) -> int:
    """替换 manifest.xml 中 <guid>/<name>/<author> 的内容。"""
    text, encoding = read_text_keep_encoding(path)
    safe_name = xml_escape(mod_name)
    counts: dict[str, int] = {}

    def repl(match: re.Match[str]) -> str:
        tag = match.group("tag")
        counts[tag] = counts.get(tag, 0) + 1
        return match.group("open") + safe_name + match.group("close")

    pattern = re.compile(
        r"(?P<open><(?P<tag>guid|name|author)\b[^>]*>)"
        r"(?P<body>.*?)"
        r"(?P<close></(?P=tag)\s*>)",
        re.IGNORECASE | re.DOTALL,
    )
    new_text = pattern.sub(repl, text)
    for tag in ("guid", "name", "author"):
        if not counts.get(tag):
            _emit(log, lines, "warn", f"{path.name}: 未找到 <{tag}> 标签，已跳过")
        else:
            _emit(log, lines, "info", f"{path.name}: <{tag}> 已写入 {mod_name}（{counts[tag]} 处）")
    if new_text != text:
        write_text_keep_encoding(path, new_text, encoding)
        changed.append(str(path))
    return sum(counts.values())


def update_csv(
    path: Path,
    mod_name: str,
    mod_id: int,
    mod_type: int | None,
    log: LogFn | None,
    lines: list[tuple[str, str]],
    changed: list[str],
    column_overrides: dict[str, int] | None = None,
    heel_id: int | None = None,
) -> bool:
    """修改 csv 的 A1 分类及 ID/Name/MainData/ThumbTex/MainAB 列。"""
    text, encoding = read_text_keep_encoding(path)
    delimiter = _detect_delimiter(text)
    newline = "\r\n" if "\r\n" in text else "\n"
    trailing_newline = text.endswith(("\r", "\n"))

    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
    if not rows:
        _emit(log, lines, "warn", f"{path.name}: 空文件，已跳过")
        return False

    header = _find_header(rows)
    column_map: dict[str, int] = {}
    data_start = 0
    if header is not None:
        header_idx, column_map = header
        data_start = header_idx + 1
        _emit(log, lines, "info",
              f"{path.name}: 检测到表头（第 {header_idx + 1} 行），列映射 {column_map}")
    else:
        _emit(log, lines, "warn", f"{path.name}: 未检测到表头(ID/Name/...)，将使用手工列映射")

    overrides = column_overrides or {}
    for key, col in overrides.items():
        column_map[key] = col
    if overrides:
        _emit(log, lines, "info", f"{path.name}: 使用手工列映射 {overrides}")

    if not column_map:
        _emit(log, lines, "error",
              f"{path.name}: 无法定位 ID/Name 等列，请在“CSV 列设置”中指定列序号")
        return False

    # A1 位置的分类数字（仅衣服/带动骨衣服模板写入 modType）
    if mod_type is not None:
        first_cell = rows[0][0].strip() if rows[0] else ""
        if re.fullmatch(r"\d+", first_cell):
            rows[0][0] = str(mod_type)
            _emit(log, lines, "info", f"{path.name}: A1 分类 {first_cell} -> {mod_type}")
        else:
            _emit(log, lines, "warn",
                  f"{path.name}: A1 为“{first_cell or '空'}”而非数字，无法写入服装类型 {mod_type}")

    updated_rows = 0
    for row_idx in range(data_start, len(rows)):
        row = rows[row_idx]
        if not any(cell.strip() for cell in row):
            continue
        if "ID" in column_map:
            _set_cell(row, column_map["ID"], str(heel_id if heel_id is not None else mod_id))
        for key in ("Name", "MainData", "ThumbTex"):
            if key in column_map:
                _set_cell(row, column_map[key], mod_name)
        if "MainAB" in column_map:
            _set_cell(row, column_map["MainAB"], f"chara/{mod_name}.unity3d")
        if heel_id is not None and "heelID" in column_map:
            _set_cell(row, column_map["heelID"], str(heel_id))
        updated_rows += 1

    if updated_rows == 0:
        _emit(log, lines, "warn", f"{path.name}: 未找到数据行")
        return False

    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=delimiter, lineterminator=newline,
                        quoting=csv.QUOTE_MINIMAL)
    writer.writerows(rows)
    new_text = output.getvalue()
    if not trailing_newline and new_text.endswith(("\r\n", "\n")):
        new_text = new_text.rstrip("\r\n")

    _emit(log, lines, "info",
          f"{path.name}: 已更新 {updated_rows} 行数据（ID={heel_id if heel_id is not None else mod_id}，"
          f"MainAB=chara/{mod_name}.unity3d）")
    if new_text != text:
        write_text_keep_encoding(path, new_text, encoding)
        changed.append(str(path))
    return True


_FOOT_TAGS = ("foot01", "foot02", "toes01")


def _apply_roll_value(old_value: str, value: str) -> str:
    """单个数字替换 vec 的第一个分量，保留其余分量；输入含逗号时视为完整向量。"""
    if "," in value:
        return value.strip()
    parts = [part.strip() for part in old_value.split(",")]
    parts[0] = value.strip()
    return ",".join(parts)


def _replace_roll_vec(block: str, value: str) -> tuple[str, bool]:
    """在单个 <footXX>...</footXX> 区块中替换 roll vec 的值。"""
    def apply(old: str) -> str:
        return _apply_roll_value(old, value)

    patterns = [
        # roll vec="..." / roll vec='...'
        (r"(\broll\s+vec\s*=\s*)([\"'])(.*?)\2",
         lambda m: m.group(1) + m.group(2) + apply(m.group(3)) + m.group(2)),
        # roll vec=0.0（无引号）
        (r"(\broll\s+vec\s*=\s*)([^\s>\"']+)",
         lambda m: m.group(1) + apply(m.group(2))),
        # <roll vec="..."/>
        (r"(<\s*roll\b[^>]*\bvec\s*=\s*)([\"'])(.*?)\2",
         lambda m: m.group(1) + m.group(2) + apply(m.group(3)) + m.group(2)),
        # <roll>0.0</roll>
        (r"(<\s*roll\b[^>]*>)(.*?)(<\s*/\s*roll\s*>)",
         lambda m: m.group(1) + apply(m.group(2)) + m.group(3)),
        # 区块内任意 vec="..."
        (r"(\bvec\s*=\s*)([\"'])(.*?)\2",
         lambda m: m.group(1) + m.group(2) + apply(m.group(3)) + m.group(2)),
        # 兜底：roll="..."
        (r"(\broll\s*=\s*)([\"'])(.*?)\2",
         lambda m: m.group(1) + m.group(2) + apply(m.group(3)) + m.group(2)),
    ]
    for pattern, builder in patterns:
        new_block, count = re.subn(pattern, builder, block, count=1,
                                   flags=re.IGNORECASE | re.DOTALL)
        if count:
            return new_block, True
    return block, False


def _format_number(value: str | float | int) -> str:
    """校验并归一化数字或逗号分隔向量。"""
    text = str(value).strip()
    parts = [part.strip() for part in text.split(",")]
    for part in parts:
        try:
            float(part)
        except ValueError as exc:
            raise ModToolError(f"参数必须为数字或逗号分隔向量: {value!r}") from exc
    return ",".join(parts)


def update_heels_xml(
    xml_paths: list[Path],
    foot01: str | float | int,
    foot02: str | float | int,
    toes01: str | float | int,
    heel_id: int,
    log: LogFn | None,
    lines: list[tuple[str, str]],
    changed: list[str],
) -> bool:
    """修改高跟鞋 xml 中 <foot01>/<foot02>/<toes01> 下的 roll vec。"""
    values = {
        "foot01": _format_number(foot01),
        "foot02": _format_number(foot02),
        "toes01": _format_number(toes01),
    }
    any_updated = False
    for path in xml_paths:
        text, encoding = read_text_keep_encoding(path)
        if not any(f"<{tag}" in text.lower() for tag in _FOOT_TAGS):
            continue
        new_text = text
        for tag, value in values.items():
            block_pattern = re.compile(
                rf"(<\s*{tag}\b[^>]*(?:/>|>.*?</\s*{tag}\s*>))",
                re.IGNORECASE | re.DOTALL,
            )
            found = False
            matched_roll = False

            def repl(m: re.Match[str]) -> str:
                nonlocal found, matched_roll
                found = True
                updated, ok = _replace_roll_vec(m.group(1), value)
                matched_roll = matched_roll or ok
                return updated

            new_text = block_pattern.sub(repl, new_text)
            if not found:
                _emit(log, lines, "warn", f"{path.name}: 未找到 <{tag}> 标签")
            elif not matched_roll:
                _emit(log, lines, "warn", f"{path.name}: <{tag}> 中未找到 roll vec，请手动检查")
            else:
                _emit(log, lines, "info", f"{path.name}: <{tag}> 的 roll vec -> {value}")

        # 同步 heelID：兼容 <heelID>...</heelID> 与 <heel id="..."/> 两种写法
        heel_pattern = re.compile(
            r"(<(?:heelid|heel_id)\b[^>]*>)(.*?)(</(?:heelid|heel_id)\s*>)",
            re.IGNORECASE | re.DOTALL,
        )
        new_text, heel_count = heel_pattern.subn(
            lambda m: m.group(1) + str(heel_id) + m.group(3), new_text
        )
        heel_attr = re.compile(
            r"(<\s*heel\b[^>]*\bid\s*=\s*)([\"'])(.*?)\2",
            re.IGNORECASE,
        )
        new_text, attr_count = heel_attr.subn(
            lambda m: m.group(1) + m.group(2) + str(heel_id) + m.group(2), new_text
        )
        if heel_count or attr_count:
            _emit(log, lines, "info",
                  f"{path.name}: heelID -> {heel_id}（{heel_count + attr_count} 处）")

        if new_text != text:
            write_text_keep_encoding(path, new_text, encoding)
            changed.append(str(path))
            any_updated = True
    return any_updated


def _unity3d_targets(unity_paths: list[Path], mod_name: str) -> list[tuple[Path, Path]]:
    """计算各 .unity3d 文件的目标路径。"""
    pairs: list[tuple[Path, Path]] = []
    for index, path in enumerate(unity_paths):
        suffix = "" if index == 0 else f"_{index + 1}"
        pairs.append((path, path.with_name(f"{mod_name}{suffix}.unity3d")))
    return pairs


def rename_unity3d(
    unity_paths: list[Path],
    mod_name: str,
    log: LogFn | None,
    lines: list[tuple[str, str]],
    changed: list[str],
) -> None:
    """将 .unity3d 文件重命名为 {modName}.unity3d。"""
    for index, (path, target) in enumerate(_unity3d_targets(unity_paths, mod_name)):
        if path == target:
            _emit(log, lines, "info", f"{path.name}: 名称已是目标名称，无需修改")
            continue
        if target.exists():
            raise ModToolError(f"目标文件已存在，未覆盖：{target}")
        path.rename(target)
        changed.append(str(target))
        _emit(log, lines, "info", f"{path.name} -> {target.name}")
        if index > 0:
            _emit(log, lines, "warn", f"发现多个 .unity3d 文件，第 {index + 1} 个命名为 {target.name}")


def locate_files(root: Path) -> dict[str, list[Path]]:
    all_files = sorted(p for p in root.rglob("*") if p.is_file())
    manifests = [p for p in all_files if p.name.lower() in ("manifest.xml", "manifast.xml")]
    return {
        "manifest": manifests,
        "csv": [p for p in all_files if p.suffix.lower() == ".csv"],
        "unity3d": [p for p in all_files if p.suffix.lower() == ".unity3d"],
        # 含 manifest.xml：HS2 高跟鞋模板的 <AI_HeelsData> 通常就写在 manifest.xml 内
        "xml": [p for p in all_files if p.suffix.lower() == ".xml"],
    }


def _validate_task(task: ModTask) -> Path:
    if task.template_type not in TEMPLATE_LABELS:
        raise ModToolError(f"未知模板类型：{task.template_type}")
    name = task.mod_name.strip()
    if not name:
        raise ModToolError("mod 名称不能为空")
    bad = sorted(set(name) & INVALID_FILENAME_CHARS)
    if bad:
        raise ModToolError(f"mod 名称包含非法文件名字符：{''.join(bad)}")
    if not task.mod_address.strip():
        raise ModToolError("模板地址不能为空")
    root = Path(task.mod_address.strip())
    if not root.is_dir():
        raise ModToolError(f"模板文件夹不存在：{root}")

    needs_mod_type = task.template_type in (TemplateType.CLOTHES.value,
                                            TemplateType.BONE_CLOTHES.value)
    if needs_mod_type and (task.mod_type is None or int(task.mod_type) not in CLOTHES_TYPES):
        raise ModToolError("衣服/带动骨衣服模板必须选择有效的服装类型（240-247）")

    if task.template_type == TemplateType.HEELS.value:
        for key in ("foot01", "foot02", "toes01"):
            val = getattr(task, key)
            if val is None or str(val).strip() == "":
                raise ModToolError(f"高跟鞋模板缺少参数 {key}")
            _format_number(val)
        if task.heel_id is not None:
            try:
                int(task.heel_id)
            except (TypeError, ValueError) as exc:
                raise ModToolError(f"heelID 必须为整数：{task.heel_id}") from exc
    return root


def process_task(
    task: ModTask,
    log: LogFn | None = None,
    used_ids: set[int] | None = None,
) -> ProcessResult:
    """执行单个 mod 模板的填写。"""
    lines: list[tuple[str, str]] = []
    changed: list[str] = []
    result = ProcessResult(ok=False, lines=lines, changed_files=changed)

    def emit(level: str, message: str) -> None:
        _emit(log, lines, level, message)

    try:
        root = _validate_task(task)
        files = locate_files(root)
        missing = [label for label in ("manifest", "csv", "unity3d") if not files[label]]
        if missing:
            raise ModToolError(f"模板文件夹缺少文件：{', '.join(missing)}")

        is_heels = task.template_type == TemplateType.HEELS.value
        if is_heels and not any("<foot01" in read_text_keep_encoding(p)[0].lower()
                                for p in files["xml"]):
            raise ModToolError("高跟鞋模板中未找到包含 <foot01> 的 xml 文件")

        # 提前检查重命名目标是否已存在，避免只改了一半文件才失败
        for source, target in _unity3d_targets(files["unity3d"], task.mod_name.strip()):
            if source != target and target.exists():
                raise ModToolError(f"目标文件已存在，未覆盖：{target}")

        if task.backup:
            bak = root.with_name(f"{root.name}_bak_{datetime.now():%Y%m%d_%H%M%S}")
            shutil.copytree(root, bak)
            emit("info", f"已创建备份：{bak}")

        prefer_id = int(task.heel_id) if (is_heels and task.heel_id is not None) else None
        mod_id = _unique_mod_id(used_ids, prefer_id)
        result.mod_id = mod_id
        emit("info", f"开始处理 [{TEMPLATE_LABELS[task.template_type]}] {task.mod_name} -> {root}")
        emit("info", f"本次随机 ID（日期时间种子）：{mod_id}")

        mod_type = int(task.mod_type) if task.mod_type is not None else None
        for manifest in files["manifest"]:
            update_manifest(manifest, task.mod_name, log, lines, changed)
        for csv_file in files["csv"]:
            update_csv(csv_file, task.mod_name, mod_id, mod_type, log, lines, changed,
                       column_overrides=task.csv_column_overrides,
                       heel_id=mod_id if is_heels else None)
        if is_heels:
            assert task.foot01 is not None and task.foot02 is not None and task.toes01 is not None
            update_heels_xml(files["xml"], task.foot01, task.foot02, task.toes01,
                             mod_id, log, lines, changed)
        rename_unity3d(files["unity3d"], task.mod_name, log, lines, changed)

        emit("ok", f"完成：{task.mod_name}（改动 {len(changed)} 个文件）")
        result.ok = True
    except ModToolError as exc:
        result.error = str(exc)
        emit("error", f"失败：{exc}")
    except OSError as exc:
        result.error = f"文件操作失败：{exc}"
        emit("error", result.error)
    return result


def create_sample_template(dest: str | Path, template_type: str = TemplateType.HEELS.value) -> Path:
    """在 dest 处生成一个可用于演示/测试的示例模板文件夹。"""
    root = Path(dest)
    root.mkdir(parents=True, exist_ok=True)
    list_dir = root / "abdata" / "list" / "characustom"
    chara_dir = root / "abdata" / "chara"
    list_dir.mkdir(parents=True, exist_ok=True)
    chara_dir.mkdir(parents=True, exist_ok=True)

    heels_block = (
        '  <AI_HeelsData>\n'
        '    <heel id="05067">\n'
        '      <root vec="0,0.4,0" />\n'
        '      <foot01>\n'
        '        <roll vec="-3,0,0" min="0,0,0" max="35,360,360" />\n'
        '        <move vec="0,0,0" />\n'
        '        <scale vec="1,1,1" />\n'
        '      </foot01>\n'
        '      <foot02>\n'
        '        <roll vec="38.0,0,0" min="0,0,0" max="35,360,360" />\n'
        '        <move vec="0,0,0" />\n'
        '        <scale vec="1,1,1" />\n'
        '      </foot02>\n'
        '      <toes01 fixed="true">\n'
        '        <roll vec="-43,0,0" />\n'
        '        <move vec="0,0,0" />\n'
        '        <scale vec="1,1,1" />\n'
        '      </toes01>\n'
        '    </heel>\n'
        '  </AI_HeelsData>\n'
    ) if template_type == TemplateType.HEELS.value else ""
    (root / "manifest.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<manifest schema-ver="1">\n'
        '  <guid>template_guid</guid>\n'
        '  <name>template_name</name>\n'
        '  <version>1.0.0</version>\n'
        '  <author>template_author</author>\n'
        f'{heels_block}'
        '</manifest>\n',
        encoding="utf-8",
    )
    first_cell = "240" if template_type in (TemplateType.CLOTHES.value,
                                            TemplateType.BONE_CLOTHES.value) else "300"
    heel_col = ",heelID" if template_type == TemplateType.HEELS.value else ""
    heel_val = ",0" if template_type == TemplateType.HEELS.value else ""
    (list_dir / "sample.csv").write_text(
        f"{first_cell},,,,,\n"
        "0,,,,,\n"
        "abdata/list/characustom/sample.csv,,,,,\n"
        f"ID,Name,MainData,ThumbTex,MainAB{heel_col}\n"
        f"10000001,template_name,template_name,template_name,chara/template.unity3d{heel_val}\n",
        encoding="utf-8-sig",
    )
    (chara_dir / "template.unity3d").write_bytes(b"HS2 sample unity3d placeholder\n")

    return root
