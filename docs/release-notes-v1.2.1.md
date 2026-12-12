# sfpro_latin v1.2.1

> Build-chain and validation-script correctness release. Font presentation logic is untouched; the module zip is byte-equivalent to v1.2.0.

## Fixes

- `.DS_Store` no longer contaminates the font preload manifest.
- `while read` uses `IFS=`, so file names containing spaces are not split.
- The `emoji-restored` check no longer compares whole strings and fail unconditionally.
- `MODULE_FONT_NAMES` counting uses `sed -n` correctly; previous counts were wrong.
- README font counts match the checked-in XML (221 referenced = 74 bundled + 147 device paths).
- Docstrings match implementations.

## Verification

- Build-chain 5 tests + iOS presentation-rule 74 tests + emoji sweep 13 tests, all green (validation fixes verified red against the old scripts).
- Rebuilt with NDK 27: the dist zip matches the published v1.2.0 asset member-for-member (93 members, zero differences).

## Notes

- No new module zip is attached: the artifact is unchanged from v1.2.0. Install the v1.2.0 asset; this release fixes the repository's build and validation tooling only.

---

# sfpro_latin v1.2.1

> 构建链与判定脚本正确性版本。字体呈现逻辑零改动;模块 zip 与 v1.2.0 逐字节等价。

## 修复

- `.DS_Store` 不再混入字体预热清单。
- `while read` 加 `IFS=`,带空格文件名不再被拆断。
- `emoji-restored` 判定不再整串比较恒 FAIL。
- `MODULE_FONT_NAMES` 计数正确使用 `sed -n`;此前计数全错。
- README 字体计数与入库 XML 一致(引用 221 = 随附 74 + 设备路径 147)。
- docstring 与实现一致。

## 验证

- 构建链 5 测试 + iOS 呈现规则 74 测试 + emoji sweep 13 测试全绿(判定类修复对旧脚本实测红)。
- 真 NDK 27 重建:dist zip 与线上 v1.2.0 资产逐成员一致(93 成员零差异)。

## 说明

- 本次不附新模块 zip:产物与 v1.2.0 完全一致。安装请用 v1.2.0 资产;本版本只修仓库构建与判定工具链。