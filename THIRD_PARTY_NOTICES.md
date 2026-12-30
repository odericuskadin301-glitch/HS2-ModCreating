# Third-Party Notices / 第三方声明

本项目自身代码采用 MIT 许可，详见 `LICENSE`。
本项目包含以下第三方组件与资源，各自沿用其原有许可证；下方列出其版权与许可声明。

## 1. 前端样式与素材：ba-frontend-style v3.4.0

来源：<https://github.com/Tommhy0/ba-frontend-style>
用于 `web/assets/` 下的基础主题、控件变体、内容样式、光标样式、背景/斜面光层/弹窗拼片/通用图标及动效适配（`ba.css`、`ba-*.css`、`ba-*.js` 等）。

MIT License
Copyright (c) 2026 Tommhy0

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

> 说明：上述 MIT 仅覆盖该项目的原创代码与原创几何重绘素材，不适用于第三方商标、游戏 IP 或第三方代码/资源。`web/assets/brand-logo.png` 为本项目使用独立生成器为本工具集绘制的标题标志，非游戏字标。

## 2. 点击光效：ba-click-fx 1.3.9（vendored）

来源：<https://github.com/CialloKing/ba-click-fx>
位置：`web/assets/vendor/ba-click-fx/`，随附 `LICENSE` 与 `THIRD_PARTY_NOTICES.md`。

MIT License
Copyright (c) 2026 CialloKing

（完整许可文本见 `web/assets/vendor/ba-click-fx/LICENSE`。）
其中早期实现参考了 BASpark（`DoomVoss/BASpark`）与 BA-Spark-Cursor（`VanillaNahida/BA-Spark-Cursor`），两者均为 MIT，Copyright (c) 2026 Doom；声明见 `web/assets/vendor/ba-click-fx/THIRD_PARTY_NOTICES.md`。

## 3. BlueArchive SVG 鼠标指针

来源：<https://github.com/makipom/BlueArchive-Cursors>（KDE SVG 移植版 BlueArchive-SVG）
位置：`web/assets/cursors/`，随附 `LICENSE`。

MIT License
Copyright (c) 2023 Maki

（完整许可文本见 `web/assets/cursors/LICENSE`。）

## 4. 标题标志生成器思路：bluearchive-logo

来源：独立项目（由 ba-frontend-style 保留 `assets/brand-logo/LICENSE.txt`）
`web/assets/brand-logo.png` 使用复刻的生成器绘制。

MIT License
Copyright (c) 2023 nulla

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## 5. 运行与打包依赖（不随本项目源码以 MIT 再许可）

本项目通过 `requirements.txt` 依赖以下包；分发时须各自遵守其许可，这些许可不影响本项目自身源码采用 MIT：

- **PySide6** — LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only（Qt for Python）
- **PyInstaller** — GPLv2-or-later，附带允许分发非自由/商业程序的特殊例外
- **UnityPy** — MIT，Copyright (c) 2019-2026 K0lb3
- **fmod_toolkit / etcpak / texture2ddecoder** — MIT，Copyright (c) 2025 / 2021 / 2020 K0lb3（随 UnityPy 相关依赖）
- **Pillow** — HPND
- **archspec**（UnityPy 间接依赖）— Apache-2.0 OR MIT

## 6. 商标与 IP 边界

「蔚蓝档案 / Blue Archive」及相关名称、角色、官方美术、字标、字体与音效均属其各自权利人所有；本项目的 MIT 许可不授予任何第三方商标或游戏 IP 的使用权。本项目仅使用风格规则与独立重绘/合成的素材，未分发游戏原版资源。
