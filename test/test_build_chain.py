#!/usr/bin/env python3
"""The build script and the on-device test runner, checked without a phone or the font files.

usage: test_build_chain.py [-v]

Every test builds its own small world under a temporary directory: a fake NDK whose compiler
records what it was given, and fake font directories whose names carry the traps the real
directories carry on a Mac (a .DS_Store the Finder leaves behind, names with spaces). Nothing
here needs the module's private font data, a device or a network.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
BUILD_SH = os.path.join(ROOT, "build.sh")
RUN_TEST_SH = os.path.join(HERE, "run-test.sh")

FAKE_COMPILER = """#!/bin/bash
# Records the generated include and writes a stand-in library.
out=""
prev=""
for arg in "$@"; do
    if [ "$prev" = "-o" ]; then out="$arg"; fi
    prev="$arg"
done
cp "$GEN_INC" "$RECORD"
printf 'fake-so' > "$out"
"""

FAKE_TOOL = """#!/bin/bash
case "$(basename "$0")" in
    llvm-strip) exit 0 ;;
    llvm-nm)
        if [ "$2" = "--defined-only" ]; then echo "0000000000001000 T zygisk_module_entry";
        else echo "                 U __android_log_print"; fi ;;
    llvm-readelf)
        if [ "$1" = "-d" ]; then
            echo " 0x0001 (NEEDED) Shared library: [liblog.so]"
            echo " 0x0001 (NEEDED) Shared library: [libc.so]"
        elif [ "$1" = "-h" ]; then
            echo "  Class: ELF64"; echo "  Machine: AArch64"; echo "  Type: DYN"
        else
            echo "  [ 4] .hash HASH 0000 0000 0000"
            echo "  [ 5] .gnu.hash GNU_HASH 0000 0000 0000"
        fi ;;
esac
exit 0
"""


def make_fake_ndk(base):
    """A directory shaped like an NDK toolchain bin/, with recording stand-in tools."""
    bindir = os.path.join(base, "toolchains", "llvm", "prebuilt", "darwin-x86_64", "bin")
    os.makedirs(bindir)
    tools = {"aarch64-linux-android31-clang++": FAKE_COMPILER}
    for name in ("llvm-strip", "llvm-nm", "llvm-readelf"):
        tools[name] = FAKE_TOOL
    for name, body in tools.items():
        path = os.path.join(bindir, name)
        with open(path, "w") as handle:
            handle.write(body)
        os.chmod(path, 0o755)
    return bindir


def copy_for_build(base):
    """build.sh and a minimal module/ tree, in a directory of their own."""
    shutil.copy(BUILD_SH, os.path.join(base, "build.sh"))
    module = os.path.join(base, "module")
    os.makedirs(os.path.join(module, "system", "fonts"))
    shutil.copy(os.path.join(ROOT, "module", "module.prop"), os.path.join(module, "module.prop"))
    return module


def run_build(base, bindir, expect_success=True):
    env = dict(os.environ, NDK=base, RECORD=os.path.join(base, "recorded.inc"),
               GEN_INC=os.path.join(base, "build", "font_paths.inc"))
    result = subprocess.run(["bash", os.path.join(base, "build.sh")],
                            capture_output=True, text=True, env=env)
    if expect_success and result.returncode != 0:
        raise AssertionError("build.sh failed:\n" + result.stdout + result.stderr)
    return result


class BuildScript(unittest.TestCase):
    """build.sh: what ends up in the preloader's warm-up list and in the zip."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="sfpro-build-test-")
        self.addCleanup(shutil.rmtree, self.base, True)
        self.bindir = make_fake_ndk(self.base)
        self.module = copy_for_build(self.base)
        self.fonts = os.path.join(self.module, "system", "fonts")

    def font(self, name):
        with open(os.path.join(self.fonts, name), "wb") as handle:
            handle.write(b"\0" * 16)

    def recorded_paths(self):
        with open(os.path.join(self.base, "recorded.inc")) as handle:
            return re.findall(r'"(/system/fonts/[^"]*)"', handle.read())

    def test_ds_store_never_becomes_a_font_path(self):
        # The Finder drops a .DS_Store into any folder it shows. It is not a font: it must not
        # be warmed up (every process would log a failed warm-up forever) nor packed.
        self.font("A.ttf")
        self.font(".DS_Store")
        run_build(self.base, self.bindir)
        self.assertEqual(self.recorded_paths(), ["/system/fonts/A.ttf"])
        listing = subprocess.run(["unzip", "-l", os.path.join(
            self.base, "dist", "sfpro_latin-v1.2.0.zip")], capture_output=True, text=True).stdout
        self.assertNotIn(".DS_Store", listing)

    def test_font_name_with_a_space_survives_whole(self):
        # read without IFS= splits the name on the space and the generated path points nowhere.
        self.font("My Font.ttf")
        run_build(self.base, self.bindir)
        self.assertEqual(self.recorded_paths(), ["/system/fonts/My Font.ttf"])

    def test_font_name_with_a_quote_or_backslash_stays_valid_c(self):
        # A double quote closes the generated C string early and a backslash forms an invalid
        # escape: the include no longer compiles (or, with a stand-in compiler, warms a
        # truncated path). Both characters must be escaped in the string literal.
        self.font('q"uote.ttf')
        self.font("back\\slash.ttf")
        run_build(self.base, self.bindir)
        with open(os.path.join(self.base, "recorded.inc")) as handle:
            text = handle.read()
        literals = re.findall(r'"((?:[^"\\]|\\.)*)"', text)
        names = [literal.replace('\\"', '"').replace("\\\\", "\\") for literal in literals]
        self.assertEqual(names, ["/system/fonts/back\\slash.ttf", '/system/fonts/q"uote.ttf'])

    def test_plain_font_directory_generates_one_path_per_file(self):
        self.font("B.ttf")
        self.font("A.ttf")
        run_build(self.base, self.bindir)
        self.assertEqual(self.recorded_paths(), ["/system/fonts/A.ttf", "/system/fonts/B.ttf"])


class EmojiRestoredVerdict(unittest.TestCase):
    """run-test.sh, emoji-restored: a fully passing run must be judged PASS."""

    def test_passing_run_is_judged_pass(self):
        # The harness prints "MODULE-FONTS-MAPPED 74 of 74"; the runner compares that string
        # with the number of module fonts. "74 of 74" against "74" can never be equal, so a
        # run where every file was mapped and every sample passed is still judged FAIL.
        with open(RUN_TEST_SH) as handle:
            text = handle.read()
        mapped = re.search(r'MAPPED="\$\(summary_of \'([^\']+)\' "\$OUTFILE"\)"', text)
        self.assertIsNotNone(mapped, "run-test.sh no longer reads MODULE-FONTS-MAPPED via summary_of")
        # The verdict lines of the emoji-restored branch (the last one in the runner),
        # run verbatim against a fixture output file.
        branch = text[text.rindex("emoji-restored)"):]
        branch = branch[:branch.index(";;")]
        lines = branch.splitlines()
        start = next(i for i, line in enumerate(lines) if "MAPPED=" in line)
        verdict = "\n".join(lines[start:])
        script = (
            'summary_of() { sed -nE "$1" "$2" | grep -E "[0-9]" | tail -n 1; }\n'
            'pass() { echo "PASS"; }\n'
            'fail() { echo "FAIL $1"; }\n'
            'OUTFILE="$1"\n'
            'SAMPLES=9368 FAILURES=0\n'
            'MODULE_FONT_NAMES="$(seq 1 74 | sed "s/^/font/")"\n'
            + verdict + "\n"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as handle:
            handle.write("MODULE-FONTS-MAPPED 74 of 74\n")
            handle.write("FONTS-MAPPED {/system/fonts/A.ttf=4096, /system/fonts/B.ttf=8192}\n")
            handle.write("EMOJI-TEST PASS label=restored samples=9368 failures=0\n")
            handle.write("EXIT 0\n")
            path = handle.name
        self.addCleanup(os.unlink, path)
        result = subprocess.run(["bash", "-c", script, "bash", path],
                                capture_output=True, text=True)
        self.assertEqual(result.stdout.strip(), "PASS",
                         "a run with every font mapped is judged: " + result.stdout.strip())


class ModuleFontNames(unittest.TestCase):
    """run-test.sh: MODULE_FONT_NAMES must hold exactly the font file names, one per line."""

    def test_names_extracted_once_without_c_declarations(self):
        # sed without -n plus the p flag prints every substituted line twice and passes the
        # header and the closing brace through: the restored-mounts injection then carries
        # garbage paths and the font count is wrong, so emoji-restored can never pass.
        with open(RUN_TEST_SH) as handle:
            text = handle.read()
        line = next(line for line in text.splitlines() if 'MODULE_FONT_NAMES="$(' in line)
        command = line.strip()[len('MODULE_FONT_NAMES="$('):-len(')"')]
        command = command.replace("$ROOT/build/font_paths.inc", "$1")
        with tempfile.NamedTemporaryFile("w", suffix=".inc", delete=False) as handle:
            handle.write('// Generated by build.sh from module/system/fonts. Do not edit.\n')
            handle.write('static const char* const kFontPaths[] = {\n')
            handle.write('    "/system/fonts/B.ttf",\n')
            handle.write('    "/system/fonts/A.ttf",\n')
            handle.write('};\n')
            path = handle.name
        self.addCleanup(os.unlink, path)
        result = subprocess.run(["bash", "-c", command, "bash", path],
                                capture_output=True, text=True)
        self.assertEqual(result.stdout.splitlines(), ["A.ttf", "B.ttf"])


if __name__ == "__main__":
    unittest.main()