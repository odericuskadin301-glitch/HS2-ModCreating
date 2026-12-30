# HS2 Mod 工具集

带初始界面的整合工具（Python + PySide6 + UnityPy + PyInstaller）：启动后进入初始界面，包含「HS2 Mod 模板填写」「Blender 蒙皮预处理」「权重处理（普通/高跟鞋）」「贴图替换（Unity3D）」「衣物 Mod 生成（无额外骨骼/多材质）」等功能页，可通过功能卡片、顶部导航或“工具”菜单切换，所有操作均在同一窗口内完成。

## 运行

```bash
pip install -r requirements.txt
python main.py
```

## 打包为 exe

```bash
pyinstaller build.spec --noconfirm
```

生成结果位于 `dist/HS2ModTool/HS2ModTool.exe`。

## 支持的模板

| 模板 | 额外输入 |
| --- | --- |
| 头发 / 饰品 | 无 |
| 衣服 / 带动骨衣服 | 服装类型：上衣 240 / 下衣 241 / 内衣 242 / 内裤 243 / 手套 244 / 裤袜 245 / 袜子 246 / 鞋子 247 |
| 高跟鞋 | heelID（日期时间种子随机数，与 CSV 的 ID 及 `<heel id>` 相同）、foot01、foot02、toes01 |

## 无额外骨骼多材质衣物 Mod 生成（最多 5 个材质，兼容单材质）

初始界面点击「衣物 Mod 生成（无额外骨骼/多材质）」卡片、顶部导航「衣物 Mod 生成」或菜单「工具 → 衣物 Mod 生成（无额外骨骼/多材质）」：

**输入**：mod 名称、空输出目录、预览图（Blender 模式下可留空，自动用第一张提取贴图生成缩略图）、服装类型（240-247），以及衣物来源二选一：

- **直接指定 FBX 与贴图**：选择已导出的 FBX 与 1-5 张贴图（多张用 `;` 分隔，按 FBX 的 `ImportedMesh` 顺序对应 B/1、B/2…；只填 1 张贴图时复用到全部网格）。FBX 可含 1-5 个单材质网格，单个网格/单个材质保持兼容。
- **从 Blender 工程自动提取**：选择 `.blend`、衣物名称（网格对象名，如 `glove`、`top`；可点「扫描候选」列出带骨架的网格对象并选择）与 Blender 程序（默认自动查找 `blender.exe`）。

所有地址输入兼容正斜杠 `/` 与反斜杠 `\`（如 `D:/HS2Mod/ModWork/...`），支持引号、环境变量和相对路径；相对路径依次在当前目录、工具目录与工作区根目录查找。

SB3U 工具地址在「工具 → SB3U 工具地址设置...」或功能页的「设置...」中选择并记住（QSettings 键 `sb3u_path`，选择发行包里的 `SB3UtilityScript.exe`）；未保存设置时会在 `工具软件/SB3Utility*`、`SB3Utility*` 等常见位置自动查找，仅显示/使用，不自动写入设置。

**从 Blender 工程自动提取**（`blend_extract.py` 调度、`blender_extract_worker.py` 在 Blender 内运行）：

- 以 `blender -b <blend> --factory-startup --python workers/blender_extract_worker.py -- <job.json>` 只读打开工程（不保存、不改动 `.blend`）。
- 「扫描候选」只读列出带 Armature 修改器/父级骨架的网格对象（名称、顶点数、骨架、实际使用的材质），填入可编辑的「衣物名称」下拉框。
- 按衣物名称定位网格（精确名 > 忽略大小写 > 唯一片段；多个匹配会报错列候选），按多边形 `material_index` 统计**实际使用的材质槽**；支持实际使用 1-5 个材质，超过 5 个会报错并列出材质名与面数。多材质对象在内存中按材质拆成多个单材质网格（不保存 `.blend`），按面数从多到少依次对应 B/1、B/2…。
- 贴图选择：优先 Principled BSDF 的 Base Color 直连图片；MMD 等节点结构按节点名/标签/图片名（base/diffuse/albedo/color 加权，toon/normal/mask 等降权）与尺寸打分挑选，且优先 `Mmd Base Tex` 类节点。图片原文件存在则直接复制（保留像素/颜色），否则由 Blender 写出 PNG。莉音工程 `glove` 实际只使用材质 `yf.006`，提取到 `Ucupaint yf Color.png`。
- FBX 导出：单材质对象直接导出原网格；多材质对象先按材质拆分为 `{对象}__mat01`、`{对象}__mat02`…，再与 Armature 一起导出。仅选中这些网格与其 Armature，`apply_scale_options='FBX_SCALE_NONE'`、`axis_forward='-Z'`、`axis_up='Y'`、`add_leaf_bones=True`、`bake_anim=False`、`use_mesh_modifiers=False`；SB3U 导入后为 Armature 骨骼层级与 N 个单材质网格（单材质 `glove` 仍为 1 个网格，与正常显示的同款 `glove.fbx` 一致）。
- 每个实际使用的材质各选一张基础颜色贴图并复制/写出到 `.work/blender/`（多材质命名含 `__mat01`、`__mat02`…）；`ImportedEditor.Meshes` 顺序与贴图顺序一致。随后沿用与「直接指定」模式完全相同的 UnityPy + SB3U 流程；报告 `blender_extract` 的 `textures`、`meshes` 记录每个材质、网格与贴图来源，预览图留空时用第一张贴图生成缩略图。

**处理流程**（核心在 `clothes_mod.py`，界面在 `clothes_mod_ui.py`）：

1. 复制 `resource/衣服mod模板` 到输出目录同级的暂存目录，复用 `core.process_task` 填写 manifest.xml/CSV（A1 服装类型、随机 ID、Name、MainData、ThumbTex、MainAB），并把模板 `.unity3d` 重命名为 `{mod名}.unity3d`。
2. 删除 `abdata/chara` 下模板自带 PNG，把预览图转为 PNG 写入 `abdata/chara/{mod名}.png`。
   若选择 Blender 模式：先由 Blender 后台按材质拆分并提取衣物 FBX 与各材质基础颜色贴图到 `.work/blender/`，用提取结果替代 FBX/贴图输入；预览图留空时用第一张提取贴图生成 ≤512px 的 PNG 缩略图作为预览。直接指定 FBX 模式会先用 SB3U 只读探测 `ImportedMesh` 数量和每个网格的子网格数，确保每个网格只含 1 个材质；贴图数量为 N 或 1 张（复用）。
3. UnityPy：把根 GameObject（prefab）名称设为 mod 名；AssetBundle 内部 `m_Name` 保持模板值（例如 `list/characustom/09.unity3d`，与正常显示的同款 mod 一致，mod 名由 `.unity3d` 文件名、根 prefab 与 CSV 承担）。由于 SB3U 22.3.5 无法解析该模板的 `CmpClothes` 脚本（`OpenMonoBehaviour` 返回 `NotLoaded`，层级变更后保存会抛 `InvalidCastException`），先把该组件原始数据暂存到 `.work` 并临时从 bundle 摘下，待 SB3U 完成后再挂回。
4. 生成 SB3U 脚本（`build_sb3u_script`），通过 `sb3u/runner.ps1` + `sb3u/lib.ps1` 加载所配置工具目录的 `SB3Utility.dll` 与 `plugins/`（该版本的 `SB3UtilityScript.exe` 自身不加载插件），以 `ScriptMain` 执行脚本：
   - `ImportFbx` 后取 `ImportedEditor.Frames[0]`（必须是 Armature 根），`MergeFrame` 到 AssetBundle 根（root）下；
   - 对每个 `ImportedEditor.Meshes[i]` 调用 `ReplaceMeshRenderer` 放到对应的 `B/{i+1}/` 并绑定同名骨骼（`normals="Replace", bones="Replace"`）；
   - 每个网格都调用 `AlignMeshWithSkinnedMeshRenderer(meshId=meshIdN)` 对齐网格与渲染器，修正 FBX 导入后的 BindPose 尺度/朝向（缺少该步时 bindpose 尺度会从约 `0.1` 变成 `10` 且带旋转，蒙皮后服装被甩出画面；加上后与正常版 45/45 条 BindPose 逐元素一致）；
   - `AddMaterialToEditor` 使用模板的 `AIT cloth`；其余 N-1 份用 `CopyMaterial(0)` 复制并命名为 `AIT cloth_1`、`AIT cloth_2`…；`SetSubMeshMaterial(meshId=meshIdN, subMeshId=0, material=N-1)` 把每个网格绑到各自的独立材质；逐张 `ImportTexture` + `AddTexture`，并用 `SetMaterialTexture(id=N-1, index=7, editor=unityEditor0, texIndex=N-1)` 设置各自 `_MainTex`；
   - `SaveUnity3d` 保存整个 `.unity3d`。
5. UnityPy：把 `CmpClothes` 挂回根 GameObject，将 `rendCheckVisible` 设为 `[B/1、B/2…B/N 下的全部 SkinnedMeshRenderer 引用]`，并把 `rendNormal01` 清空为 `[]`（正常 mod 均为空数组；模板中的空引用占位会让 `CmpClothes` 逻辑访问 null）；同时把新 MB 与该 bundle 的全部 `MonoScript` 补进 `AssetBundle.m_PreloadTable`，并把主 GameObject 容器条目的 `preloadSize` 扩到覆盖表尾（否则游戏报 `referenced script (Unknown) is missing`，衣物不显示）；AssetBundle 内部 `m_Name` 保持模板值。
6. 回读校验：根/Armature/B/1..B/N 层级连续且每级 1 个 SkinnedMeshRenderer、每个网格仅 1 个子网格；每个网格使用独立的 `AIT cloth` 或复制材质且 `_MainTex` 指向对应导入贴图；SkinnedMeshRenderer 的 RootBone 为 Armature、`BindPose` 数量与骨骼数一致；`rendCheckVisible` 数组与 N 个 Renderer 一一对应、`rendNormal01` 为空；材质/贴图/网格/Renderer 数量均为 N（N≤5）；`m_PreloadTable` 与容器唯一性、CSV/manifest、预览图。全部通过后在暂存目录打包 `manifest.xml` + `abdata/**` 为 `{mod名}.zipmod`（`ZIP_STORED` 仅存储），最后整体移入输出目录。

**约束与行为**：

- 输出目录需为空（或尚不存在）。先在暂存目录完成并校验，失败时清理暂存，不改动已有输出；成功后输出目录仅含 `abdata/`、`manifest.xml`、`{mod名}.zipmod`。
- FBX 的 `ImportedFrame` 首项须为 `Armature`（标准骨架层级），`ImportedMesh` 可为 1-5 个单材质网格；每个网格须只有 1 个子网格（一个材质），超过 5 个网格或存在多子网格/无骨骼权重会在探测或校验阶段报错。直接指定 FBX 时贴图按 `ImportedMesh` 顺序对应，提供 1 张贴图时复用到全部网格。
- 预览图/贴图支持 Pillow 可读格式，统一转 RGBA PNG（预览图命名为 `{mod名}.png`；贴图导入名与 Texture2D 名：N=1 时为 `{mod名}_tex`，N>1 时为 `{mod名}_tex1`、`{mod名}_tex2`…，避免与主 prefab 同名导致 AssetBundle 容器出现同名条目）。
- 回读校验包含：`m_PreloadTable` 含挂回的 MB 与全部 MonoScript、主 GameObject 容器条目的预加载范围覆盖这些对象、容器条目名唯一；生成缺少任何一项都会在写 zipmod 前报错。
- Blender 模式要求衣物网格对象带 Armature（修改器或父级）且实际使用 1-5 个材质；超过 5 个会在提取阶段报错并列出实际使用的材质与面数。多材质对象在内存中按材质拆分导出（不保存原工程）。`Blender 程序` 默认用 `blender_skin.find_default_blender()` 自动查找。
- 与正常显示的同款 mod 对齐的要点：每个网格导入后执行 `AlignMeshWithSkinnedMeshRenderer`（BindPose 正确，否则服装蒙皮后不可见）、`rendNormal01` 清空为 `[]`、AssetBundle 内部 `m_Name` 保持模板值；单材质贴图名为 `{mod名}_tex`，多材质为 `{mod名}_tex1..N`，各材质贴图名唯一。
- SB3U 目录需具备发行包结构（`SB3Utility.dll` 与 `plugins/`）；模块需要 Windows PowerShell（.NET Framework 宿主）来运行 `ScriptMain`。
- 单元测试：`tests/test_clothes_mod.py`；本机缺少 SB3U 或测试 FBX 样本时，端到端用例自动跳过。

## Blender 蒙皮预处理

初始界面点击「Blender 蒙皮预处理」卡片或顶部导航（也可通过菜单「工具 → Blender 蒙皮预处理」）进入该功能页：

1. 清空指定 `Armature` 所有骨骼的 Pose（等价于「姿态 → 清空变换 → 全部」），不改 Rest、对象级旋转或缩放。
2. 将人体源网格（默认 `o_body_cf_0`）的表面权重重心插值传给目标网格（默认 `shoe`，支持多个、逗号分隔）。
3. 两套网格都在世界坐标中匹配；不会修改目标的顶点、UV、法线、对象矩阵、父逆矩阵或修改器。
4. 每个顶点保留最强的 1～4 个真实 Armature 骨骼权重并归一化，替换原有无用/旧命名顶点组。
5. 后台保存暂存工程；只有姿态、矩阵、顶点、源权重、修改器与归一化检查通过后才原子写回。覆盖原文件前默认创建备份。

该功能需要本机安装 Blender（建议 4.5 LTS）。界面默认自动寻找 `BLENDER_EXE`、常见便携版路径或 PATH 中的 `blender`，也可手动选择 `blender.exe`。请在处理前关闭 Blender GUI 中打开的同一工程。主程序通过 `blender_skin.py` 启动后台 Blender 执行 `blender_skin_worker.py`，自身不直接导入 `bpy`。

## 权重处理（普通模型 / 高跟鞋）

初始界面点击「权重处理」卡片或顶部导航进入该功能页：

- **任务分流**：`高跟鞋模型` 留空时，`普通权重模型` 全部走上面的清姿态 + 直接传递 `o_body_cf_0` 权重；`高跟鞋模型` 非空时，普通模型走普通流程、高跟鞋模型单独走高跟鞋专用流程，两者不能重叠。
- **高跟鞋流程**：先在原始 Armature 上记录六根脚骨（foot01/foot02/toes01 左右）的本地 X 转角并检查 Y/Z 与左右一致性；再在副本上完成 Pose→Rest→反向旋转→世界空间 BVH 权重采样→烘回普通 Rest 形态，最后显式恢复原 Armature 的父级、父逆、世界矩阵与修改器目标，清空原 Pose。
- **柔性脚骨匹配**（`heel_bones.py`）：手工指定 > 严格同名 > 规范化同名（全角/大小写/分隔符/左右后缀）> 角色词+序号+左右+层级+镜像打分 > 序列相似度辅助；默认优先普通控制骨、不优先 `_s` 镜像骨，歧义时报错列出候选分数供手工确认。Armature 留空时在 `Armature`/`Armature.001` 中按父级、修改器、脚骨命中自动消歧。
- **角度输出**：解析或处理完成后显示 `foot01`/`foot02`/`toes01`（保留符号），点「把三个角度填入模板参数」可自动切到高跟鞋模板填写页并填好三个参数。
- **安全写回**：原文件先备份，Worker 只写暂存工程，校验结构化报告（脚骨解析、左右一致、副本隔离、父级/矩阵/修改器恢复、权重归一化、姿态复现、无 NaN）后原子替换，并检查处理期间原文件未被外部改动。

主程序通过 `blender_weight.py` 调度 `heel_weight_worker.py`，自身不直接导入 `bpy`。

## 贴图替换（Unity3D 无损重写）

初始界面点击「贴图替换（Unity3D）」卡片、顶部导航「贴图替换」或菜单「工具 → 贴图替换（Unity3D）」：

1. 选择源 `.unity3d`（AssetBundle）与替换用 PNG；可先点「检测贴图」只读列出包内全部 `Texture2D`（名称、尺寸、格式、mip 层数）并在下拉框选择目标（留空默认第一个）。
2. PNG 转为 RGBA 后按 `TextureFormat.RGBA32`、指定 `mipmap_count`（默认 13，尺寸不足时自动截断）写入目标 `Texture2D`，以 `env.file.save(packer="original")` 保持原始打包设置重写。
3. 输出留空则校验通过后覆盖源文件（默认先创建 `_bak_时间戳.unity3d` 备份），也可另存为新文件（如 `xxx_fixed.unity3d`）。
4. 先写暂存文件再回读校验：目标贴图尺寸/格式/mip 层数/像素与 PNG 一致，其余对象数量与原始字节（SHA-256）完全一致，且处理期间源文件未被外部修改；全部通过后原子替换，失败清理暂存且不改动原文件。

后端位于 `texture_repack.py`（纯 Python，延迟导入 UnityPy 与 Pillow），界面位于 `texture_ui.py`。

## 通用操作

1. 在 `manifest.xml`（兼容 `manifast.xml`）中把 `<guid>`、`<name>`、`<author>` 内容替换为 `modName`。
2. 在 CSV 中把 `ID` 改为按日期时间种子生成的随机数，`Name`、`MainData`、`ThumbTex` 改为 `modName`，`MainAB` 改为 `chara/{modName}.unity3d`；衣服/带动骨衣服模板额外把 A1 位置的分类数字改为 `modType`。
3. 把 `.unity3d` 文件重命名为 `{modName}.unity3d`。
4. 高跟鞋模板额外把 `<foot01>`、`<foot02>`、`<toes01>` 下的 `roll vec` 第一项依次改为 `foot01`、`foot02`、`toes01`（通常写在 `manifest.xml` 的 `<AI_HeelsData>` 中），并同步 `<heel id>`。

## 使用提示

- 菜单「工具 → 字体大小设置...」可按部分调整界面字号（基础文字、首页大标题、功能页标题、首页卡片图标/标题、说明提示、日志与预览），确定后立即生效并记住设置，支持一键恢复默认。
- 菜单「工具 → 创建示例模板」可按当前模板类型生成一个示例模板并填入表单，便于直接试用。
- 若模板 CSV 没有表头行，可在「工具 → CSV 列设置」中指定 ID/Name/MainData/ThumbTex/MainAB 所在列（从 1 开始）。
- 可选「修改前创建备份文件夹」，避免误改原始模板。
- 单元测试：`python -m unittest discover -s tests -v`（贴图替换/衣物 Mod 生成测试需要安装 UnityPy 与 Pillow，并使用 `resource/` 下的模板；衣物端到端还需要本机 SB3U 22.3.5 与测试 FBX）。
- 打包时 `build.spec` 已把 `blender_skin_worker.py`、`heel_weight_worker.py`、`heel_bones.py` 与 `blender_extract_worker.py` 放入独立的 `_internal/workers/` 子目录（避免与 Blender 自带 Python 的扩展模块冲突），把 `sb3u/` 运行脚本与 `resource/` 模板收入包内，并自动收集 UnityPy 的 `lzma.tpk` 与 `UnityPyBoost` 原生扩展；更换 Blender 路径可在对应功能页修改。
