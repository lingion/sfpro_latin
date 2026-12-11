# sfpro_latin

KernelSU 模块，给一加 PKX110（ColorOS 16, Android 16）换字体和表情。

- 拉丁字符：SF Pro 可变字体（v16.0d18e1）
- 中文：PingFang UI SC 可变字体（v21.4d1e1）
- 表情：Apple MFFM Color Emoji（iOS 26.4 呈现，从 ColorOS 的 ios-emoji 字体包提取）
- 其余字符按 iOS 的呈现规则走：iOS 画成表情的画成表情，iOS 画成文本的画成文本
- Zygisk 字体预加载库：模块挂载被还原的 Google 应用（Play Integrity Fix 等）不闪退

三份系统字体清单（fonts.xml、font_fallback.xml、fonts_base.xml）不是手写的，由 `tools/ios_rule.py`
生成。生成器按 iOS 呈现表逐字符决定每个字体族收哪些字符，74 个单元测试和真机渲染核对锁住
这个行为。

## 模块由三部分组成

```
module/
├── META-INF/com/google/android/update-binary
├── customize.sh                   安装提示（不含 SKIPUNZIP=1，安装器才会解压）
├── service.sh                     开机后把 fonts_base.xml 绑定挂载到 /system_ext/etc/
├── module.prop
├── uninstall.sh
├── system/fonts/                  74 个字体文件，magic mount 到 /system/fonts/
├── system/etc/fonts.xml           覆盖 /system/etc/fonts.xml
├── system/etc/font_fallback.xml   覆盖 /system/etc/font_fallback.xml
├── system_ext/etc/fonts_base.xml  覆盖 /system_ext/etc/fonts_base.xml
└── zygisk/arm64-v8a.so            Zygisk 预加载库（源码 zygisk/font_preload.cpp）
```

`service.sh` 开机后把 fonts_base.xml 绑定挂载到 /system_ext/etc/，因为 metamodule 不自动挂载
/system_ext/etc/ 下的文件。

## 字体与来源

模块随附 74 个字体文件。哪些是 Apple 的、哪些是 OPPO 的、哪些是开源字体，逐一列在
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

主要成员：

| 文件 | 内容 |
| --- | --- |
| `SysFont-Regular.ttf`、`SysSans-En-Regular.ttf` | 同一份 SF Pro 可变字体，占 ColorOS 的两个字体槽位 |
| `SFSymbols.ttf` | SF Pro 子集，管符号区。iOS 画成文本的符号归它 |
| `PF-VF-SC.ttf` | PingFang UI SC 可变字体（中文） |
| `NotoColorEmoji.ttf` | Apple MFFM Color Emoji v2.051，iOS 26.4 呈现的表情字体 |

主要成员里 5 个是 Apple 字体（SF Pro 两份、SF Pro 子集、PingFang、表情字体），2 个是 OPPO
字体（O Sans、OPPO Serif SC），其余 67 个是开源字体（Noto 系、Source Sans Pro、Roboto 等）。

三份字体清单合计引用 221 个不同的文件：74 个模块随附，147 个引用设备上的原厂路径，比如
NotoColorEmojiFlags.ttf（区域指示符对组成旗）。模块只在 `module/system/fonts/` 放它改动的字体。
147 个原厂路径里有 5 个（NotoColorEmojiLegacy.ttf 和 4 个 ZawDecode 缅甸文字体）是 ROM
原始清单就带着的引用，原样保留；在从这台 PKX110 拉取的 /system/fonts/ 副本里没有这 5 个
文件，系统对打不开的文件按缺字处理（真机全量表情契约在这份清单下跑过，见已知限制）。

## 呈现规则是怎么实现的

iOS 判断一个字符画成表情还是文本，发生在字体选择层。本模块把同一决策放到 Android 16 的
minikin 字体选择上复现：

- 表情字体族声明为中性族（`lang="und"`），不带 EMOJI 标记，靠 cmap format 14 的变体选择子
  覆盖参与字体竞争。带 VS16 覆盖的族得 3 分，只有基础字符覆盖的族得 1 分。
- iOS 画成文本的符号进 SFSymbols 文本族，VS15（文本变体选择子）由文本族接住。
- 生成器按 iOS 呈现表逐字符决定归属，逐字符决策和字体族打分逻辑都有单元测试
  （`tools/test_ios_rule.py`，74 个用例）。

安装后系统里没有 EMOJI 标记的表情族，也不再有原厂 emoji 字体的族间竞争，字体选择只由
生成器写进清单的归属决定。

## 为什么需要预加载库

系统字体表在 system_server 启动时生成一次，通过共享内存发给所有应用。表里的字体只记路径，
每个应用在第一次排版文字时才按路径打开字体文件。

Play Integrity Fix、Unlimited Photos 这类模块会请求 Zygisk 在各自的进程里还原模块挂载。
被还原的进程里，`/system/fonts/PF-VF-SC.ttf` 这类只由本模块提供的文件就不存在了，按路径打开
失败，文字引擎 libminikin 在 `minikin::Font::prepareFont` 里对空指针解引用，应用一显示文字就闪退。
2026-11-30 受影响的是 Google 相册、Play 商店、Quick Share 和一加设置里的 Google 入口。

预加载库的做法和社区的字体预加载模块（RikkaW/FontLoader、JingMatrix/FontLoader、YuleBest/FontMM）
一样：在 `preAppSpecialize` 阶段，进程刚从 zygote 分叉出来、还带着 zygote 的挂载视图，这时调用
`android.graphics.Typeface.nativeWarmUpCache(路径)`。系统会把字体文件映射进一个按路径索引、
整个进程生命周期内保留的缓存。之后挂载被还原也不影响已经映射进来的数据，按路径加载时直接
命中缓存。

预热只做内存映射，不把文件读进内存。1.1.0 那份四字体模块实测每个进程耗时不到 1 毫秒，常驻
内存增加约 20 KB；1.2.0 有 74 个文件要映射，仍然是纯 mmap，开销按文件数量线性增长但每个
文件只是映射表条目。

需要预热的路径清单由 `build.sh` 根据 `module/system/fonts/` 的内容生成，以后往该目录加字体
文件后重新构建即可。

## 构建

```bash
./build.sh
```

需要 Android NDK 27（默认位置 `~/Library/Android/sdk/ndk/27.0.12077973`，可用环境变量 `NDK`
指定）。产物是 `dist/sfpro_latin-v<版本号>.zip`。脚本会校验预加载库：只导出
`zygisk_module_entry` 一个符号，只依赖 `liblog.so` 和 `libc.so`，同时带 SysV 和 GNU 两种哈希表。
任何一条不满足就报错退出。

字体文件不入库：Apple 与 OPPO 字体是私有字体数据，开源字体也只随 Release 资产（模块 zip）
分发，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。所以新克隆无法直接构建 zip——先把
字体文件放回 `module/system/fonts/` 再跑 build.sh。

## 本地验证

```bash
/usr/local/bin/python3 -I tools/test_ios_rule.py
```

74 个单元测试，覆盖逐字符决策和 minikin 打分复现（`family_score` 对照
`FontCollection::calcCoverageScore`）。

```bash
/usr/local/bin/python3 -I tools/ios_rule.py check --web --locale zh-Hans-CN --locale en-US \
    --font-dir module/system/fonts --emoji module/system/fonts/NotoColorEmoji.ttf \
    --updated NotoColorEmoji=build/downloads/phone-fonts/updated-NotoColorEmoji.ttf \
    test/fixtures/ios-16.4-presentation.txt build/downloads/ucd/emoji-data.txt \
    module/system_ext/etc/fonts_base.xml module/system/etc/font_fallback.xml module/system/etc/fonts.xml
```

按 iOS 呈现表逐样例判定模块清单会怎么画，输出 `check: all lists match iOS`。

## 在手机上自检

```bash
./test/run-test.sh
```

脚本把测试程序复制到手机的 /data/local/tmp/sfpro_test，用 app_process 运行，结束时删除该目录。
除了这个临时目录不改动手机上的任何东西。可以只跑指定的几项，比如
`./test/run-test.sh emoji-candidate`。各阶段：

| 阶段 | 内容 | 预期 |
| --- | --- | --- |
| `make` | 用模块字体生成一份按路径引用的字体表 | 成功写出 |
| `red` | 挪走字体文件再排版 | 原生崩溃，调用栈落在 `minikin::Font::prepareFont` |
| `green` | 同 red，但挪走前先预热 | 不崩溃，宽度与字体还在时一致 |
| `module` | 用仿造的 Zygisk 接口表加载真库 | 回调执行无误，字体文件全部映射 |
| `e2e-ref` | 按系统自己的 XML 生成真实字体表并逐族排版 | 成功，记下各族文字宽度 |
| `e2e` | 先跑预加载库，再让 fopen 对模块字体路径失败，然后逐族排版 | 不崩溃，宽度与 e2e-ref 一致 |
| `emoji-current` | 手机真实系统跑表情契约 | 1.2.0 已安装：必须全过；未安装：记录 1.1.0 基线 |
| `emoji-old` | 1.1.0 配置跑表情契约 | 按报告的 bug 失败，作为基线 |
| `emoji-candidate` | 1.2.0 候选配置跑表情契约 | 全过（当前状态报 117 处已知差异，见已知限制） |
| `emoji-restored` | 预加载库跑过后路径回到设备自己的文件 | 全过，74 个字体文件全部映射 |
| `emoji-glyphset` | 对照 1.1.0 的字符集 | 1.1.0 能画的字符和序列一个不丢 |

`red` 阶段会让一个测试进程真的崩溃一次，/data/tombstones 里会多一份崩溃记录。

## 安装

1. 把 `dist/sfpro_latin-v1.2.0.zip` 复制到手机，用 KernelSU 管理器安装；或在电脑上 adb push 后
   运行 `ksud module install <zip 路径>`。
2. 重启。

`customize.sh` 里不能出现 `SKIPUNZIP=1` 这一行。KernelSU 的安装器看到这一行就不会解压文件，
模块会被装成没有字体也没有预加载库的空壳。1.0.0 的 `customize.sh` 带着这一行，所以当时只能
手动解压安装。

前提：KernelSU 的 `kernel_umount` 必须保持关闭（`ksud feature set kernel_umount 0` 再
`ksud feature save`）；Zygisk Next 的排除列表策略保持关闭或选"仅还原挂载"。

## 重启后验证

```bash
adb shell su -c "cat /data/adb/zygisksu/modules_info"
```

输出里应当多出一行 `sfpro_latin 64 ...`，说明 Zygisk Next 装载了预加载库。

```bash
adb logcat -d -s SFProPreload
```

每个应用进程启动时应当有一行 `warmed 74 of 74 font files for <进程名>`，其中包括
`com.google.android.gms`、`com.google.android.gms.ui`、`com.android.vending`、
`com.google.android.apps.photos`。

然后打开 Play 商店、Google 相册、Quick Share 和设置里的 Google 入口，确认能正常显示，字体是
SF Pro 和苹方，表情是 iOS 呈现。

## 回退

只想停用预加载库：删除手机上的 `/data/adb/modules/sfpro_latin/zygisk/` 目录，重启。此时 Google
应用会重新闪退，字体和表情不受影响。

停用整个模块：在 KernelSU 管理器里关闭模块后重启，或执行
`adb shell su -c "touch /data/adb/modules/sfpro_latin/disable"` 后重启。

如果重启后所有应用都无法启动（预加载库在每个应用进程里都出错才会这样），电脑上执行：

```bash
adb shell su -c "rm -rf /data/adb/modules/sfpro_latin/zygisk /data/adb/modules_update/sfpro_latin && touch /data/adb/modules/sfpro_latin/disable && reboot"
```

/data/adb 通常要等手机解锁一次之后才可读。没有电脑时，可以进入 KernelSU 的安全模式（开机
过程中把音量减键连续按三下以上，按一下松一下，不是一直按住），安全模式下所有模块都不加载。
说明见 https://kernelsu.org/guide/rescue-from-bootloop.html 。

## 已知限制

真机渲染核对（2026-11-30，9368 个 iOS 呈现样例）：9251 个与 iOS 一致，117 个不一致。

**37 个带 VS16 的系统文本符号被画成彩色表情，iOS 画文本。** 这些字符 iOS 原生画文本形态，
跟 VS16 组合后本模块画成彩色表情：

`# * 0-9（10 个数字） © ® ™ ↔ ↕ ↖ ↗ ↘ ↙ ⏏ Ⓜ ▶ ◀ ☑ ♠ ♣ ♥ ♦ ⚠ ✈ ⤴ ⤵ 🅰 🅱 🅾 🅿`

**78 个单个区域指示符画空白。** 26 个区域指示符字符各自单独出现时（裸字符、跟 VS15、跟
VS16 三种形态），画面上什么都没有；两个区域指示符配对组成旗时正常（旗由设备原厂的
NotoColorEmojiFlags.ttf 画）。iOS 对单个区域指示符画带标签的方框。

**2 个标签序列画错。** U+1F3F4 + U+E007F 和 U+E007F + U+1F3F4 两段序列的画面与 iOS 不同。
Windows 十分之一盾牌（1F3F4 + E0067 + E0062 + ... + E007F）不受影响，正常画出。

其他层面：

- 网页内容（WebView、Chrome 自带的排版引擎）不走系统字体表，而
是自己按路径读字体文件。挂载被还原的 Google 应用里，网页内容仍会显示原生字体，应用自己的
界面文字则是模块字体。
- 通过 GMS 的 FontsProvider 机制自带表情字体的应用（比如部分 IME 的候选栏）不受本模块影响。
- Zygisk Next 的排除列表策略要保持关闭（当前就是关闭）或选"仅还原挂载"。如果选"强制"，列表
里的进程不会加载任何 Zygisk 模块，预加载库也进不去，闪退会回来。
- `module/uninstall.sh` 的内容是删除本模块自己的 `remove` 标记文件。这是 1.0.0 就有的写法，没有
改动。它可能让 KernelSU 管理器里的卸载不生效，卸载前先确认这个文件是否还需要。

## 许可

代码（build.sh、tools/、test/、zygisk/font_preload.cpp、模块脚本、生成的字体清单）以 MIT 许可
发布，见 [LICENSE](LICENSE)。模块 zip 内含的字体不是：5 个 Apple 字体和 2 个 OPPO 字体是私有
字体数据，开源字体按各自许可随包分发，条款见
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

因为内含私有字体数据，本模块 zip 只应装在你拥有且已完成字体个性化设置的那台设备上，不要
再分发 zip 本身。仓库里的代码和生成器可以自由使用。
