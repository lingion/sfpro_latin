# 第三方声明

本仓库的代码（build.sh、tools/、test/、zygisk/font_preload.cpp、模块脚本、生成的字体清单）以
MIT 许可发布，见 [LICENSE](LICENSE)。模块 zip 内含的字体不随代码走 MIT，各类来源与条款如下。

## Apple 字体（5 个文件）

| 文件 | 内容 | 版本 |
| --- | --- | --- |
| `SysFont-Regular.ttf`、`SysSans-En-Regular.ttf` | SF Pro 可变字体 | 16.0d18e1 |
| `SFSymbols.ttf` | SF Pro 子集（符号区） | 16.0d18e1 |
| `PF-VF-SC.ttf` | PingFang UI SC 可变字体 | 21.4d1e1 |
| `NotoColorEmoji.ttf` | Apple MFFM Color Emoji | 2.051;GOOG;noto-emoji:20250818:e92753bfa55fd449e427d4d325f9c8c40408c74e;MFFM |

SF Pro 和 PingFang 提取自 Apple 操作系统的发布文件。Apple MFFM Color Emoji 提取自 OPPO
ColorOS 的 ios-emoji 字体包（iOS 26.4 呈现），构建于 Google noto-emoji 项目的字体数据
（2025-08-18 快照）之上，由 OPPO 加入 Apple 风格的位图。

这些都是 Apple 或 OPPO 的私有字体数据，没有按开源许可重新授权。它们随模块 zip 分发只是为了
让你在自己拥有、且已完成字体个性化设置的设备上使用；不要把 zip 再分发给没有对应授权的人。

## OPPO 字体（2 个文件）

| 文件 | 内容 | 版本 |
| --- | --- | --- |
| `OPSans-En-Regular.ttf` | O Sans | 1.810 |
| `Oplus-Serif.ttf` | OPPO Serif SC | 1.003 |

从一加 PKX110（ColorOS 16）的固件提取，OPPO 私有字体数据，条款同上。

## 开源字体（67 个文件）

| 字体 | 许可 | 版权 |
| --- | --- | --- |
| Noto 系（61 个文件，含 NotoSansCJK/NotoSerifCJK 的 .ttc 与各脚本 VF/静态字体） | SIL OFL 1.1 | Copyright 2014-2025 The Noto Project Authors (github.com/notofonts) |
| Source Sans Pro（3 个文件） | SIL OFL 1.1 | Copyright 2010-2019 Adobe (typography.adobe.com) |
| Roboto-Regular.ttf | Apache License 2.0 | Google/Android Open Source Project |
| DroidSansMono.ttf | Apache License 2.0 | The Android Open Source Project |
| Symbola.ttf | 公有领域声明 | George Douros |

OFL 1.1 与 Apache 2.0 都允许捆绑再分发，前提是保留版权与许可文本。字体文件本身没有改动
（NotoColorEmoji.ttf 只是改名放进模块字体目录，内容逐字节保留原发布文件）。

OFL 1.1 全文：https://openfontlicense.org
Apache 2.0 全文：https://www.apache.org/licenses/LICENSE-2.0

## 代码之外的第三方源文件

| 文件 | 来源 | 条款 |
| --- | --- | --- |
| `zygisk/zygisk.hpp` | John "topjohnwu" Wu 的 Zygisk API 头文件 | 文件头自带许可：任何用途免费使用，按原样提供（复制于文件内） |
| Android 的 minikin 源码（仅用于分析） | AOSP android16-release 分支 | Apache 2.0（不入库，构建目录已忽略） |
| `test/fixtures/` 的 iOS 呈现表与 emoji-data.txt | UCD / 实测记录 | 数据文件，按原样提供 |
