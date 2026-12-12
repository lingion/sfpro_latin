#!/bin/bash
# run-test.sh [make] [red] [green] [module] [e2e-ref] [e2e]
#              [emoji-current] [emoji-old] [emoji-candidate] [emoji-restored] [emoji-glyphset]
#
# With no arguments every phase runs. Phases that need each other (make before red and green,
# e2e-ref before e2e, module/zygisk/arm64-v8a.so for module, e2e and emoji-restored, emoji-old
# before emoji-candidate and emoji-glyphset) must run in the same invocation because the scratch
# directory is removed at the end.
#
# Builds the on-device harness, copies it and the font files to /data/local/tmp/sfpro_test on the
# device and runs the requested checks. Nothing outside that scratch directory is touched, except
# the link /data/local/f to it that the emoji-restored phase needs for a moment; the directory is
# removed when the script ends.
#
# Phases of the preloader itself:
#   make, red, green   The crash the preloader prevents: a font of the font map cannot be opened
#                      and nothing was warmed up (red: native crash), against the warm-up call the
#                      preloader makes (green: no crash, same widths as make).
#   module             Loads the real preloader library and checks that every font file of
#                      module/system/fonts is mapped afterwards. Needs the files at their real
#                      paths, so the module has to be installed.
#   e2e-ref, e2e       The real system font map measured with every family (e2e-ref), then again
#                      after the real preloader ran and the module's font paths stopped opening
#                      (e2e): no crash, same widths. Needs the module installed.
#
# Phases of the emoji contract (test/EmojiRenderTest.java lays out text with the regular text
# stack and tells by pixel comparison which font drew each sample; the iOS table of
# test/fixtures says what iOS draws):
#   emoji-current     the system as it is right now, without any fault injection. With 1.1.0
#                      installed it must fail (the reported bug) and its output is kept as the
#                      baseline; with 1.2.0 installed it must pass, and its symbols and plain
#                      text must look as they did with 1.1.0.
#   emoji-old         the 1.1.0 configuration rebuilt from build/backup/module-1.1.0; must fail.
#                      Its symbol lines are the baseline of the two phases below.
#   emoji-candidate   the module/ tree of this working copy: what every app sees after
#                      installing. The built-in samples and two sweeps: everything iOS draws as
#                      an emoji must be drawn by the iOS emoji font, the 37 system text
#                      characters bare and with VS15 by the system font, the 151 text symbols
#                      behind VS15 by one of the symbol fonts.
#   emoji-restored    the same, but the font map is the one an app process receives from
#                      system_server, the real preloader ran while the candidate files were still
#                      readable, and afterwards the paths answer with the system's own files or
#                      fail: what an app with restored mounts (the Google apps) sees.
#   emoji-glyphset    no character or sequence the 1.1.0 configuration could draw is lost.
#
# Environment:
#   TARGET=phone       (default) the OnePlus phone over adb.
#   TARGET=emulator    a throwaway Android emulator (adb root). The phone's font files of
#                      build/downloads/phone-fonts/system-fonts take the place of /system/fonts,
#                      the ROM's own font list step is not run, and the preloader is built for
#                      x86_64 into build/test/. emoji-current, module, e2e-ref and e2e need the
#                      real system and are refused.
#   KEEP=1             leave the scratch directory on the device.
#   ANDROID_SERIAL     the device (default d3efcd6a, the phone).
#   REMOTE             the scratch directory on the device.
#   PY                 Python with fontTools (default /usr/local/bin/python3).
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SDK="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
NDK="${NDK:-$SDK/ndk/27.0.12077973}"
BUILD_TOOLS="$SDK/build-tools/35.0.0"
PLATFORM="$SDK/platforms/android-36/android.jar"
BIN="$NDK/toolchains/llvm/prebuilt/darwin-x86_64/bin"
OUT="$ROOT/build/test"
TARGET="${TARGET:-phone}"
SERIAL="${ANDROID_SERIAL:-d3efcd6a}"
REMOTE="${REMOTE:-/data/local/tmp/sfpro_test}"
PY="${PY:-/usr/local/bin/python3}"
MODULE_FONTS="$ROOT/module/system/fonts"
OLD_FONTS="$ROOT/build/backup/module-1.1.0/system/fonts"
OLD_XML="$ROOT/build/backup/module-1.1.0/system_ext/etc/fonts_base.xml"
PHONE_FONTS="$ROOT/build/downloads/phone-fonts/system-fonts"
TABLE="$ROOT/test/fixtures/ios-16.4-presentation.txt"
EMOJI_DATA="$ROOT/build/downloads/ucd/emoji-data.txt"
# Output of the emoji-current phase taken while 1.1.0 was installed: after the new version is
# installed, its symbol and plain text samples are the baseline the real system is compared with.
BASELINE_11="$ROOT/build/evidence/emoji-current-1.1.0.txt"

case "$TARGET" in
    phone)
        ABI=arm64-v8a
        SYSTEM_FONTS=/system/fonts
        ROM_STEP_FLAG="--oplus"
        ;;
    emulator)
        ABI=x86_64
        SYSTEM_FONTS="$REMOTE/phone-fonts"
        ROM_STEP_FLAG=""
        ;;
    *)
        echo "unknown TARGET: $TARGET (phone or emulator)" >&2
        exit 2
        ;;
esac
CXX="$BIN/$([ "$ABI" = arm64-v8a ] && echo aarch64 || echo x86_64)-linux-android31-clang++"

PHASES="${*:-make red green module e2e-ref e2e emoji-current emoji-old emoji-candidate emoji-restored emoji-glyphset}"
echo "== phases: $PHASES (target: $TARGET, device: $SERIAL)"
VERDICT="$ROOT/build/test-verdict.txt"
: > "$VERDICT"
pass() { echo "PASS $1"; echo "PASS $1" >> "$VERDICT"; }
fail() { echo "FAIL $1"; echo "FAIL $1" >> "$VERDICT"; }
# The USB link to the phone drops for a few seconds now and then while the phone is in use.
# Every command waits for the device to come back before it is given up.
adb_() {
    local waited=0
    while [ "$(adb -s "$SERIAL" get-state 2>/dev/null)" != "device" ]; do
        if [ "$waited" -ge 120 ]; then
            echo "adb_: device $SERIAL is not available" >&2
            return 1
        fi
        sleep 2
        waited=$((waited + 2))
    done
    adb -s "$SERIAL" "$@"
}

echo "== build harness"
rm -rf "$OUT"
mkdir -p "$OUT/classes" "$OUT/ref"
"$CXX" -std=c++20 -O1 -fPIC -shared -Wall -Wextra -I"$ROOT/zygisk" -o "$OUT/libfonttest.so" \
    "$ROOT/test/fonttest.cpp" -llog -ldl -static-libstdc++ || exit 1
javac --release 8 -encoding UTF-8 -classpath "$PLATFORM" -d "$OUT/classes" \
    "$ROOT/test/FontPreloadTest.java" "$ROOT/test/EmojiRenderTest.java" || exit 1
"$BUILD_TOOLS/d8" --release --min-api 31 --lib "$PLATFORM" --output "$OUT/test.jar" "$OUT"/classes/*.class || exit 1
# The font paths the preloader warms up, as build.sh derives them from module/system/fonts.
[ -f "$ROOT/build/font_paths.inc" ] || { echo "build/font_paths.inc is missing: run ./build.sh first" >&2; exit 1; }
sed -n 's|^    "/system/fonts/\(.*\)",$|\1|p' "$ROOT/build/font_paths.inc" > "$OUT/module-fonts.txt"
MODULE_LIB=""
if [ "$ABI" = arm64-v8a ]; then
    if [ -f "$ROOT/module/zygisk/arm64-v8a.so" ]; then
        MODULE_LIB="$ROOT/module/zygisk/arm64-v8a.so"
    fi
else
    # The same library built for the emulator: the same flags as in build.sh, without the one
    # that only exists on arm64.
    "$CXX" -std=c++20 -O2 -fPIC -shared -Wall -Wextra -Werror \
        -fvisibility=hidden -fvisibility-inlines-hidden \
        -fno-exceptions -fno-rtti -fno-threadsafe-statics -nostdlib++ \
        -Wl,--hash-style=both -Wl,-z,max-page-size=16384 -Wl,--as-needed \
        -I"$ROOT/zygisk" -I"$ROOT/build" \
        -o "$OUT/module-$ABI.so" "$ROOT/zygisk/font_preload.cpp" -llog || exit 1
    MODULE_LIB="$OUT/module-$ABI.so"
fi

echo "== prepare scratch directory on the device"
adb_ shell "mkdir -p $REMOTE && rm -f $REMOTE/src-*.ttf $REMOTE/hidden-*.ttf $REMOTE/probe-*.ttf $REMOTE/fontmap*.bin" || exit 1
adb_ push "$OUT/libfonttest.so" "$OUT/test.jar" "$OUT/module-fonts.txt" "$REMOTE/" > /dev/null || exit 1
if [ -n "$MODULE_LIB" ]; then
    adb_ push "$MODULE_LIB" "$REMOTE/preloader.so" > /dev/null || exit 1
    MODULE_LIB="$REMOTE/preloader.so"
fi

# The regular weight of the family the default typeface starts with, as a plain copy (src-cand,
# from the candidate) and the same two files as they are on the device (src-latin, src-cjk) for
# the phases of the preloader itself.
fresh_fonts() {
    adb_ shell "rm -f $REMOTE/src-*.ttf $REMOTE/hidden-*.ttf $REMOTE/probe-*.ttf; \
        cp $SYSTEM_FONTS/SysSans-En-Regular.ttf $REMOTE/src-latin.ttf && \
        cp $SYSTEM_FONTS/PF-VF-SC.ttf $REMOTE/src-cjk.ttf && \
        cp $REMOTE/cand/SysSans-En-Regular.ttf $REMOTE/src-cand.ttf && sync"
}

run_mode() {
    adb_ shell "CLASSPATH=$REMOTE/test.jar app_process /system/bin FontPreloadTest $1 $REMOTE '$REMOTE/libfonttest.so' '$MODULE_LIB'" 2>&1
}

# Every run of the emoji test. The reference fonts are drawn behind the candidate's Latin font,
# the regular weight the default typeface starts with: a line is placed by its primary font, so
# the reference pictures must be placed like the default ones.
run_emoji() {
    adb_ shell "CLASSPATH=$REMOTE/test.jar app_process /system/bin EmojiRenderTest $REMOTE/out \
        --base-font $REMOTE/src-cand.ttf $*" 2>&1
}

device_mark() { adb_ shell "date '+%m-%d %H:%M:%S.000'" | tr -d '\r'; }
logcat_since() { adb_ logcat -d -v brief -T "$1" 2>/dev/null | grep -E "SFProPreload|FontPreloadTest|EmojiRenderTest|Fatal signal|prepareFont|getExternalRefs|Font_File|F DEBUG|backtrace|libminikin|libhwui" | head -60; }

installed_version() {
    adb_ shell "grep '^version=' /data/adb/modules/sfpro_latin/module.prop 2>/dev/null" | tr -d '\r' | cut -d= -f2
}

# True when the installed module version is VERSION or newer.
at_least_installed() {
    INSTALLED="$(installed_version)"
    [ -n "$INSTALLED" ] && [ "$(printf '%s\n%s\n' "$INSTALLED" "$1" | sort -V | head -n 1)" = "$1" ]
}

# ---- emoji phases -----------------------------------------------------------------------------

EMOJI_REFS=""
NEW_EMOJI_FONT=false
MODULE_FONT_NAMES=""
UPDATED_EMOJI=""

# Copies the fonts and lists to compare to the device and builds the two font directories the
# candidate and the 1.1.0 font maps are read from: every font of the device (or, on the emulator,
# of the phone's font files) by symbolic link, with the changed files in place.
prepare_emoji() {
    local f
    [ -f "$OLD_XML" ] || { echo "the 1.1.0 font list is missing: $OLD_XML" >&2; return 1; }
    adb_ shell "mkdir -p $REMOTE/cand $REMOTE/old $REMOTE/ref $REMOTE/out"
    adb_ push "$OLD_FONTS/." "$REMOTE/old/" > /dev/null || return 1
    adb_ push "$OLD_XML" "$REMOTE/ref/fonts_base-1.1.0.xml" > /dev/null || return 1
    adb_ push "$ROOT/test/fixtures/stock-NotoColorEmoji.ttf" "$REMOTE/ref/noto-stock.ttf" > /dev/null || return 1
    if [ "$TARGET" = emulator ]; then
        echo "== the phone's font files take the place of $SYSTEM_FONTS"
        adb_ push "$PHONE_FONTS/." "$SYSTEM_FONTS/" > /dev/null || return 1
    fi
    # The reference fonts, drawn alone later to tell which font the system picked for a sample:
    # 1.1.0's Symbola, the stock emoji font, Google's downloaded emoji font and, as soon as it
    # exists in module/, the module's own files.
    EMOJI_REFS="--ref symbola=$REMOTE/old/Symbola.ttf \
--ref noto-stock=$REMOTE/ref/noto-stock.ttf \
--ref noto-updated=$REMOTE/ref/noto-stock.ttf"
    UPDATED_EMOJI="$(adb_ shell "ls /data/fonts/files/*/NotoColorEmoji.ttf 2>/dev/null | head -n 1" | tr -d '\r')"
    if [ -n "$UPDATED_EMOJI" ]; then
        echo "Google's downloaded emoji font on this device: $UPDATED_EMOJI"
        EMOJI_REFS="--ref symbola=$REMOTE/old/Symbola.ttf \
--ref noto-stock=$REMOTE/ref/noto-stock.ttf \
--ref noto-updated=$UPDATED_EMOJI"
    else
        echo "Google's downloaded emoji font on this device: none"
    fi
    IOS_FONT="$MODULE_FONTS/NotoColorEmoji.ttf"
    if [ -f "$IOS_FONT" ]; then
        adb_ push "$MODULE_FONTS/." "$REMOTE/cand/" > /dev/null || return 1
        adb_ push "$ROOT/module/system_ext/etc/fonts_base.xml" "$REMOTE/cand/fonts_base.xml" > /dev/null || return 1
        EMOJI_REFS="--ref ios=$REMOTE/cand/NotoColorEmoji.ttf \
--ref sf=$REMOTE/cand/SysSans-En-Regular.ttf \
--ref symbola-subset=$REMOTE/cand/Symbola.ttf \
--ref noto-symbols=$REMOTE/cand/NotoSansSymbols-Regular-Subsetted.ttf \
$EMOJI_REFS"
        NEW_EMOJI_FONT=true
        # The sweeps: everything iOS draws as an emoji, and its text forms.
        "$PY" -I "$ROOT/test/emoji_sweep.py" "$TABLE" "$EMOJI_DATA" "$IOS_FONT" \
            "$OUT/sweep-emoji.txt" "$OUT/sweep-text.txt" | tee "$OUT/sweep-lists.txt" || return 1
        adb_ push "$OUT/sweep-emoji.txt" "$OUT/sweep-text.txt" "$REMOTE/cand/" > /dev/null || return 1
        MODULE_FONT_NAMES="$(sed -n 's|^    "/system/fonts/\(.*\)",$|\1|p' "$ROOT/build/font_paths.inc" | LC_ALL=C sort)"
        echo "== font directories"
        for dir in fonts-old fonts; do
            adb_ shell "mkdir -p $REMOTE/$dir; rm -f $REMOTE/$dir/*; \
                for f in $SYSTEM_FONTS/*; do n=\$(basename \"\$f\"); ln -s \"\$f\" $REMOTE/$dir/\$n; done; \
                for f in $REMOTE/old/*; do n=\$(basename \"\$f\"); ln -sfn \"\$f\" $REMOTE/fonts-old/\$n; done; \
                for f in $REMOTE/cand/*; do n=\$(basename \"\$f\"); case \"\$n\" in *.ttf|*.ttc|*.otf) ln -sfn \"\$f\" $REMOTE/fonts/\$n;; esac; done; \
                echo \"$dir: \$(ls $REMOTE/$dir | wc -l) files\""
        done
        for f in $MODULE_FONT_NAMES; do
            echo "  $f: $([ -f "$PHONE_FONTS/$f" ] && echo "replaces a system font" || echo "new in the system font directory")"
        done
    fi
    return 0
}

# --updatable for the emoji font Google downloaded, as the system registers it.
emoji_updatable() {
    [ -n "$UPDATED_EMOJI" ] && echo "--updatable NotoColorEmoji=$UPDATED_EMOJI"
    true
}

# Files that only the module puts into the font directory: in a process with restored mounts
# their paths answer nothing at all. The pulled copy of the phone's font directory cannot tell
# them from files the module replaces (it was taken with the module mounted), so they are named
# here. A file named here by mistake only makes the test stricter than the phone.
MODULE_ONLY="SFSymbols.ttf PF-VF-SC.ttf Symbola.ttf"

# The fault injection of the emoji-restored phase: before the warm-up libhwui's fopen() of a
# module font path answers with the candidate file; after it, with the file the device has at
# that path, or not at all for a path that only the module has.
restored_injection() {
    local f
    INJECT="--testlib $REMOTE/libfonttest.so"
    for f in $MODULE_FONT_NAMES; do
        INJECT="$INJECT --replace /system/fonts/$f=$REMOTE/cand/$f"
        case " $MODULE_ONLY " in
            *" $f "*) INJECT="$INJECT --hide /system/fonts/$f"; continue ;;
        esac
        if [ -f "$PHONE_FONTS/$f" ]; then
            INJECT="$INJECT --after /system/fonts/$f=$SYSTEM_FONTS/$f"
        else
            INJECT="$INJECT --hide /system/fonts/$f"
        fi
    done
}

summary_of() { sed -nE "$1" "$2" | grep -E '[0-9]' | tail -n 1; }

case " $PHASES " in
    *" emoji-"*)
        echo "== prepare emoji test files"
        prepare_emoji || echo "(the emoji phases will be skipped)"
        ;;
esac

for PHASE in $PHASES; do
    echo
    echo "================ phase: $PHASE ================"
    MARK="$(device_mark)"
    fresh_fonts
    case "$PHASE" in
        make)
            OUTFILE="$OUT/make.txt"
            run_mode make | tee "$OUTFILE"
            if grep -q "^EXIT 0" "$OUTFILE" && [ "$(grep -c '^WIDTH REFERENCE' "$OUTFILE")" = "4" ]; then
                pass "make (font map written, 4 reference widths)"
            else
                fail "make"
            fi
            ;;
        red)
            OUTFILE="$OUT/red.txt"
            run_mode red | tee "$OUTFILE"
            sleep 2
            LOG="$(logcat_since "$MARK")"
            echo "$LOG" | tee "$OUT/red-logcat.txt"
            if ! grep -q "^EXIT " "$OUTFILE" && echo "$LOG" | grep -q "Fatal signal 11" \
                    && echo "$LOG" | grep -q "prepareFont"; then
                pass "red (missing font file plus cold cache reproduces the prepareFont crash)"
            else
                fail "red (expected a SIGSEGV in minikin prepareFont, process finished normally)"
            fi
            ;;
        green)
            OUTFILE="$OUT/green.txt"
            run_mode green | tee "$OUTFILE"
            sleep 1
            logcat_since "$MARK" | tee "$OUT/green-logcat.txt"
            if grep -q "^EXIT 0" "$OUTFILE" \
                    && diff <(grep '^WIDTH REFERENCE' "$OUT/make.txt" 2>/dev/null | sed 's/REFERENCE/X/') \
                            <(grep '^WIDTH GREEN' "$OUTFILE" | sed 's/GREEN/X/') > /dev/null \
                    && [ "$(grep -c ' without crash' "$OUTFILE")" = "4" ]; then
                pass "green (warmed-up fonts survive the missing file, widths identical to the real font files)"
            else
                fail "green"
            fi
            ;;
        module)
            if [ "$TARGET" != phone ]; then
                fail "module (needs the module installed on the phone)"
                continue
            fi
            if [ -z "$MODULE_LIB" ]; then
                fail "module (module/zygisk/arm64-v8a.so is missing: run ./build.sh)"
                continue
            fi
            OUTFILE="$OUT/module.txt"
            run_mode module | tee "$OUTFILE"
            sleep 1
            logcat_since "$MARK" | grep -E "SFProPreload" | tee "$OUT/module-logcat.txt"
            grep -q "^MODULE-TEST PASS" "$OUTFILE" \
                && pass "module (loads through zygisk_module_entry, asks for DLCLOSE, maps the $(sed -nE 's/^MODULE-FONTS ([0-9]+) files$/\1/p' "$OUTFILE" | tail -n 1) font files)" \
                || fail "module"
            ;;
        e2e-ref)
            if [ "$TARGET" != phone ]; then
                fail "e2e-ref (needs the real system of the phone)"
                continue
            fi
            OUTFILE="$OUT/e2e-ref.txt"
            run_mode e2e-ref | tee "$OUTFILE"
            grep -q "^E2E-REF-TEST PASS" "$OUTFILE" && [ "$(grep -c '^WIDTH REFERENCE-REAL' "$OUTFILE")" -gt 0 ] \
                && pass "e2e-ref (real system font map built and measured, $(grep -c '^WIDTH REFERENCE-REAL' "$OUTFILE") widths)" \
                || fail "e2e-ref"
            ;;
        e2e)
            if [ "$TARGET" != phone ]; then
                fail "e2e (needs the real system of the phone)"
                continue
            fi
            if [ -z "$MODULE_LIB" ]; then
                fail "e2e (module/zygisk/arm64-v8a.so is missing: run ./build.sh)"
                continue
            fi
            if [ ! -f "$OUT/e2e-ref.txt" ]; then
                fail "e2e (needs the e2e-ref phase first)"
                continue
            fi
            adb_ shell "cp $SYSTEM_FONTS/SysSans-En-Regular.ttf $REMOTE/probe-hidden.ttf; \
                cp $SYSTEM_FONTS/SysSans-En-Regular.ttf $REMOTE/probe-visible.ttf; sync"
            OUTFILE="$OUT/e2e.txt"
            run_mode e2e | tee "$OUTFILE"
            sleep 1
            logcat_since "$MARK" | grep -E "SFProPreload|Font_File|Fatal signal|prepareFont" | tee "$OUT/e2e-logcat.txt"
            E2E_OK=true
            grep -q "^EXIT 0" "$OUTFILE" && grep -q "^E2E-TEST PASS" "$OUTFILE" || E2E_OK=false
            grep -q "^HOOK-PROBE blocked-file-mapped=false allowed-file-mapped=true" "$OUTFILE" || E2E_OK=false
            if ! diff <(grep '^WIDTH REFERENCE-REAL' "$OUT/e2e-ref.txt" | sed 's/REFERENCE-REAL/X/') \
                        <(grep '^WIDTH E2E' "$OUTFILE" | sed 's/^WIDTH E2E/WIDTH X/') > /dev/null; then
                E2E_OK=false
                echo "widths differ between e2e-ref and e2e:"
                diff <(grep '^WIDTH REFERENCE-REAL' "$OUT/e2e-ref.txt" | sed 's/REFERENCE-REAL/X/') \
                        <(grep '^WIDTH E2E' "$OUTFILE" | sed 's/^WIDTH E2E/WIDTH X/') | head -20
            fi
            $E2E_OK && pass "e2e (real module, module font paths unopenable, every family of the real font map measures like with the files present)" \
                || fail "e2e"
            ;;
        emoji-*)
            if [ -z "$EMOJI_REFS" ] || [ "$NEW_EMOJI_FONT" != true ]; then
                fail "$PHASE (could not prepare the fonts: module/system/fonts/NotoColorEmoji.ttf or the 1.1.0 files are missing)"
                continue
            fi
            OUTFILE="$OUT/$PHASE.txt"
            SWEEPS="--sweep $REMOTE/cand/sweep-emoji.txt --sweep-text $REMOTE/cand/sweep-text.txt"
            case "$PHASE" in
                emoji-current)
                    if [ "$TARGET" != phone ]; then
                        fail "emoji-current (needs the real system of the phone)"
                        continue
                    fi
                    if at_least_installed 1.2.0; then
                        # The new version is installed: the real system must pass the contract
                        # in full, and its symbols and plain text must look as with 1.1.0.
                        BASELINE=""
                        if [ -f "$BASELINE_11" ]; then
                            adb_ push "$BASELINE_11" "$REMOTE/out/emoji-current-1.1.0.txt" > /dev/null
                            BASELINE="--baseline $REMOTE/out/emoji-current-1.1.0.txt"
                        fi
                        run_emoji --label current $EMOJI_REFS --expect ios $BASELINE $SWEEPS \
                            --glyphset "$REMOTE/out/glyphset-current.txt" | tee "$OUTFILE"
                    else
                        run_emoji --label current $EMOJI_REFS \
                            --glyphset "$REMOTE/out/glyphset-current.txt" | tee "$OUTFILE"
                        if [ ! -f "$BASELINE_11" ] && grep -q "^EMOJI-TEST FAIL" "$OUTFILE"; then
                            cp "$OUTFILE" "$BASELINE_11"
                            echo "== kept as the baseline for the time 1.2.0 is installed: $BASELINE_11"
                        fi
                    fi
                    ;;
                emoji-old)
                    run_emoji --label old \
                        --fonts-xml "$REMOTE/ref/fonts_base-1.1.0.xml" --font-dir "$REMOTE/fonts-old/" \
                        $(emoji_updatable) $ROM_STEP_FLAG \
                        $EMOJI_REFS --expect ios --glyphset "$REMOTE/out/glyphset-old.txt" | tee "$OUTFILE"
                    adb_ push "$OUTFILE" "$REMOTE/out/emoji-old.txt" > /dev/null
                    ;;
                emoji-candidate)
                    if [ ! -f "$OUT/emoji-old.txt" ]; then
                        fail "emoji-candidate (needs the emoji-old phase first)"
                        continue
                    fi
                    run_emoji --label candidate \
                        --fonts-xml "$REMOTE/cand/fonts_base.xml" --font-dir "$REMOTE/fonts/" \
                        $(emoji_updatable) $ROM_STEP_FLAG \
                        $EMOJI_REFS --baseline "$REMOTE/out/emoji-old.txt" \
                        --expect ios $SWEEPS --glyphset "$REMOTE/out/glyphset-candidate.txt" \
                        | tee "$OUTFILE"
                    ;;
                emoji-restored)
                    if [ -z "$MODULE_LIB" ]; then
                        fail "emoji-restored (the preloader library is missing: run ./build.sh)"
                        continue
                    fi
                    # The font map an app process receives: the candidate font list with the real
                    # /system/fonts paths. Besides the paths and settings it carries, for every
                    # font, the characters that font covered when the map was built, so the map
                    # has to be built from the candidate files. For that they are also shown
                    # under /data/local/f/, a name as long as /system/fonts/; afterwards the
                    # paths are rewritten to the real ones.
                    if [ -n "$(adb_ shell "ls -d /data/local/f 2>/dev/null" | tr -d '\r')" ]; then
                        fail "emoji-restored (/data/local/f already exists on the device and is not ours)"
                        continue
                    fi
                    adb_ shell "ln -s $REMOTE/fonts /data/local/f"
                    run_emoji --label candidate-map --fonts-xml "$REMOTE/cand/fonts_base.xml" \
                        --font-dir /data/local/f/ $(emoji_updatable) $ROM_STEP_FLAG --map-only \
                        --write-fontmap "$REMOTE/fontmap-candidate-raw.bin" | tee "$OUT/emoji-candidate-map.txt"
                    adb_ shell "rm /data/local/f"
                    grep -q "^FONTMAP-WRITTEN" "$OUT/emoji-candidate-map.txt" || {
                        fail "emoji-restored (the candidate font map could not be written)"
                        continue
                    }
                    adb_ pull "$REMOTE/fontmap-candidate-raw.bin" "$OUT/fontmap-candidate-raw.bin" > /dev/null 2>&1
                    "$PY" -I "$ROOT/test/fontmap_rewrite.py" "$OUT/fontmap-candidate-raw.bin" \
                        "$OUT/fontmap-candidate.bin" /data/local/f/ /system/fonts/ \
                        | tee -a "$OUT/emoji-candidate-map.txt"
                    grep -q "^FONTMAP-REWRITTEN" "$OUT/emoji-candidate-map.txt" || {
                        fail "emoji-restored (the candidate font map's paths could not be rewritten)"
                        continue
                    }
                    adb_ push "$OUT/fontmap-candidate.bin" "$REMOTE/fontmap-candidate.bin" > /dev/null
                    # The preloader runs while the paths answer with the candidate files; then
                    # they answer with the device's own files or fail.
                    restored_injection
                    run_emoji --label restored --module "$MODULE_LIB" $INJECT \
                        --fontmap "$REMOTE/fontmap-candidate.bin" \
                        $EMOJI_REFS --expect ios $SWEEPS | tee "$OUTFILE"
                    sleep 1
                    logcat_since "$MARK" | grep -E "SFProPreload|Fatal signal|prepareFont|[Tt]ypeface|[Mm]inikin|FontFamily" \
                        | tee "$OUT/emoji-restored-logcat.txt"
                    ;;
                emoji-glyphset)
                    for needed in glyphset-old.txt glyphset-candidate.txt; do
                        adb_ pull "$REMOTE/out/$needed" "$OUT/$needed" > /dev/null 2>&1 || {
                            fail "emoji-glyphset (needs the emoji-old and emoji-candidate phases first)"
                            continue 2
                        }
                    done
                    "$PY" -I "$ROOT/test/glyphset_diff.py" "$OUT/glyphset-old.txt" "$OUT/glyphset-candidate.txt" \
                        | tee "$OUTFILE"
                    grep -q "^GLYPHSET PASS" "$OUTFILE" \
                        && pass "emoji-glyphset (no character or emoji sequence that 1.1.0 could draw is lost)" \
                        || fail "emoji-glyphset"
                    ;;
            esac
            adb_ pull "$REMOTE/out/." "$OUT/emoji/" > /dev/null 2>&1
            SAMPLES="$(summary_of 's/.*samples=([0-9]*).*/\1/p' "$OUTFILE")"
            FAILURES="$(summary_of 's/.*failures=([0-9]*).*/\1/p' "$OUTFILE")"
            BY_IOS="$(summary_of 's/.*drawn-by-expect=([0-9]*).*/\1/p' "$OUTFILE")"
            case "$PHASE" in
                emoji-current)
                    INSTALLED="$(installed_version)"
                    if at_least_installed 1.2.0; then
                        grep -q "^EXIT 0" "$OUTFILE" && grep -q "^EMOJI-TEST PASS" "$OUTFILE" \
                            && pass "emoji-current (the real system with the installed $INSTALLED passes: $SAMPLES samples, $BY_IOS of them drawn by the iOS font, symbols and plain text unchanged)" \
                            || fail "emoji-current (the real system with the installed ${INSTALLED:-none} does not pass: $FAILURES failures)"
                    else
                        grep -q "^EXIT 1" "$OUTFILE" && grep -q "^EMOJI-TEST FAIL" "$OUTFILE" \
                            && pass "emoji-current (installed ${INSTALLED:-none}: $FAILURES failures, the reported bug; recorded as the baseline)" \
                            || fail "emoji-current (installed ${INSTALLED:-none}: expected the emoji contract to fail as reported)"
                    fi
                    ;;
                emoji-old)
                    grep -q "^EXIT 1" "$OUTFILE" && grep -q "^EMOJI-TEST FAIL" "$OUTFILE" \
                        && pass "emoji-old (the 1.1.0 configuration fails the contract as reported: $FAILURES failures)" \
                        || fail "emoji-old (the 1.1.0 configuration was expected to fail)"
                    ;;
                emoji-candidate)
                    grep -q "^EXIT 0" "$OUTFILE" && grep -q "^EMOJI-TEST PASS" "$OUTFILE" \
                        && pass "emoji-candidate ($SAMPLES samples pass: everything iOS draws as an emoji is drawn by the iOS font, its text forms by the right text font, symbols and plain text unchanged)" \
                        || fail "emoji-candidate ($FAILURES failures)"
                    ;;
                emoji-restored)
                    # The harness prints "MODULE-FONTS-MAPPED <mapped> of <total>"; the verdict
                    # needs the two numbers, not the whole "N of N" string against the count.
                    MAPPED="$(summary_of 's/^MODULE-FONTS-MAPPED ([0-9]*) of ([0-9]*).*/\1/p' "$OUTFILE")"
                    MAPPED_TOTAL="$(summary_of 's/^MODULE-FONTS-MAPPED ([0-9]*) of ([0-9]*).*/\2/p' "$OUTFILE")"
                    FONT_COUNT="$(echo "$MODULE_FONT_NAMES" | wc -l | tr -d ' ')"
                    grep -q "^EXIT 0" "$OUTFILE" && grep -q "^EMOJI-TEST PASS" "$OUTFILE" \
                        && [ -n "$MAPPED" ] && [ "$MAPPED" = "$FONT_COUNT" ] && [ "$MAPPED_TOTAL" = "$FONT_COUNT" ] \
                        && pass "emoji-restored (after the real preloader ran and the module paths went back to the system's own files: $MAPPED of $MAPPED_TOTAL font files mapped, $SAMPLES samples pass)" \
                        || fail "emoji-restored (font files mapped: ${MAPPED:-none} of ${MAPPED_TOTAL:-?}, expected $FONT_COUNT; $FAILURES failures)"
                    ;;
            esac
            ;;
    esac
done

echo
if [ "${KEEP:-0}" = 1 ]; then
    echo "== scratch directory kept: $REMOTE (KEEP=1)"
else
    echo "== remove scratch directory"
    adb_ shell "rm -rf $REMOTE; ls -d $REMOTE 2>&1"
fi

echo
echo "== verdict"
cat "$VERDICT"
if grep -q '^FAIL ' "$VERDICT"; then
    exit 1
fi
