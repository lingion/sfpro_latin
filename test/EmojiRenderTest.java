import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.PorterDuff;
import android.graphics.Typeface;
import android.system.OsConstants;
import android.os.SharedMemory;
import android.graphics.fonts.Font;
import android.graphics.text.PositionedGlyphs;
import android.graphics.text.TextRunShaper;
import android.text.Layout;
import android.text.StaticLayout;
import android.text.TextPaint;
import android.os.LocaleList;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.FileReader;
import java.io.PrintWriter;
import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

/**
 * Emoji contract test for the sfpro_latin font module. Runs inside app_process on the phone.
 *
 * Usage: EmojiRenderTest <outDir> [options]
 *
 * Font map, by default the real system configuration:
 *   --fonts-xml FILE     Build the font map from FILE (a candidate font list) the way
 *   --font-dir DIR       system_server does, with DIR as the font directory (default
 *                        /system/fonts/). Without --fonts-xml the system's own map is loaded.
 *                        The fonts are read with ordinary file access while the map is built,
 *                        so a candidate font directory is needed to test other font files.
 *   --fontmap FILE       Instead of building it, load a serialized font map from FILE, which is
 *                        what an app process receives from system_server.
 *   --write-fontmap FILE After building the map, serialize it to FILE.
 *   --updatable PS=PATH  Register PATH as the updated file of the font whose PostScript name is
 *                        PS, the way the system does for fonts downloaded into /data/fonts.
 *   --oplus              Also run the ROM's own "apendIndividualFontFamily" step.
 * Fault injection (all of it only inside this process, nothing is mounted or unmounted):
 *   --testlib SO         Test library with the fopen hook.
 *   --replace PATH=FILE  From now on libhwui's fopen(PATH) opens FILE: the path already holds the
 *                        candidate font. Set before the module runs.
 *   --after PATH=FILE    Same, but set after the warm-up: the process has lost its module mounts
 *                        and the path answers with the system's own file again. Clears --replace.
 *   --hide PATH          Make libhwui's fopen() fail for PATH (a path that only the module had).
 *   --module SO          Run the real Zygisk preloader library first; it warms the module fonts.
 *   --warm PATH          Call Typeface.nativeWarmUpCache(PATH), as the preloader would.
 * Checks:
 *   --ref LABEL=PATH     Draw every sample with the font file PATH alone, to tell by pixel
 *                        comparison which font the system picked.
 *   --base-font PATH     Put the reference fonts behind this font, the regular weight of the
 *                        family the default typeface starts with. Without it a reference font is
 *                        the primary font of its line, and the line is placed by its ascent, so
 *                        the same glyph can come out with another height and other pixels.
 *   --expect LABEL       The samples iOS draws as emoji (category E) must be drawn by this
 *                        reference font. The samples iOS draws with its system font (W) must
 *                        be drawn by the reference "sf", the ones it draws as a text symbol
 *                        behind the text selector (Q) by the reference "symbola-subset" or
 *                        "noto-symbols". A check whose reference font was not given is left out.
 *   --baseline FILE      Output of an earlier run: the symbol, Latin and Chinese samples
 *                        (Y, L, K) must look exactly as they did there. They are found by name.
 *   --glyphset FILE      Write every code point the default typeface can draw to FILE.
 *   --sweep FILE         Test these instead of the built-in samples: one emoji or emoji sequence
 *                        per line, written as hex code points. Every line is an E sample. Only
 *                        the failures are printed and drawn.
 *   --sweep-text FILE    Same for lines that start with their category, as in "W 00A9 FE0E" or
 *                        "Q 2603 FE0E". Can be given together with --sweep.
 *   --map-only           Stop after the font map is built and written; draw nothing.
 *   --dump-refs          Also write one sheet per reference font (<label>-ref-<name>-<n>.png).
 *   --label NAME         Name of the PNG files and of the summary line.
 *   --locale TAG         The language the text is drawn in (default zh-CN), as a TextView
 *                        takes it from its locale span: the text engine gives a font family
 *                        with a matching language a higher score.
 * Diagnostic:
 *   --shape FILE         Print, for every line of the file (hex code points, like --sweep), the
 *                        glyphs the engine produces with the default typeface and with every
 *                        reference typeface: for each glyph the font file and its number in that
 *                        font. This is the engine's own decision, before anything is drawn.
 *
 * Every sample is laid out with the regular text stack (StaticLayout) at 56 pixels with the
 * default typeface, like a TextView does. The exit code is 0 when the contract holds.
 *
 * A sample counts as drawn by a reference font when its picture, cut down to the ink, is the
 * same as the picture the reference font draws alone. Cutting away the empty border is needed
 * because a line is placed by the ascent of its primary font, which need not be the same.
 * With --base-font the primary font is the same for both pictures and only the font that
 * supplies the glyph can make them differ.
 */
public final class EmojiRenderTest {
    private static final int SIZE = 56;
    private static final int CELL_W = 600;
    private static final int CELL_H = 120;
    private static final int COLS = 2;
    private static final int ROWS = 12;
    private static final int SAMPLE_X = 8;
    private static final int SAMPLE_Y = 38;
    private static final int SAMPLE_BOTTOM = 118;
    private static final int SAMPLE_AREA_H = SAMPLE_BOTTOM - SAMPLE_Y;
    private static final int INK_ALPHA = 41;
    private static final String LOCALE = "zh-CN";
    /** The language of the text; --locale. */
    private static String locale = LOCALE;
    /** The reference fonts the text samples are checked against, by label (see --expect). */
    private static final String SYSTEM_REF = "sf";
    private static final List<String> TEXT_REFS = Arrays.asList("symbola-subset", "noto-symbols");
    /** Sample categories whose picture is compared with the reference pictures (see samples()). */
    private static final Set<String> COMPARED = new HashSet<>(Arrays.asList("E", "W", "Q"));
    /** Sample categories that must look exactly as in the baseline run. */
    private static final Set<String> UNCHANGED = new HashSet<>(Arrays.asList("Y", "L", "K"));

    private static final String OEM_XML = "/product/etc/fonts_customization.xml";
    private static final String OEM_FONT_DIR = "/product/fonts/";

    static native void setReplacedFontPaths(String[] pairs);

    private EmojiRenderTest() {}

    public static void main(String[] rawArgs) {
        int code;
        try {
            code = run(rawArgs);
        } catch (Throwable t) {
            System.out.println("HARNESS-ERROR " + t);
            t.printStackTrace(System.out);
            code = 3;
        }
        System.out.println("EXIT " + code);
        System.out.flush();
        System.exit(code);
    }

    private static final class Options {
        String outDir;
        String fontsXml;
        String fontDir = "/system/fonts/";
        String fontmapIn;
        String fontmapOut;
        Map<String, File> updatable = new LinkedHashMap<>();
        boolean oplus;
        String testLib;
        String moduleLib;
        List<String> replace = new ArrayList<>();
        List<String> after = new ArrayList<>();
        List<String> hide = new ArrayList<>();
        List<String> warm = new ArrayList<>();
        Map<String, String> refs = new LinkedHashMap<>();
        String baseFont;
        String expect;
        String baseline;
        String glyphset;
        String sweep;
        String sweepText;
        boolean mapOnly;
        boolean dumpRefs;
        String shape;
        String locale;
        String label = "emoji";
    }

    private static Options parse(String[] args) {
        Options o = new Options();
        if (args.length < 1 || args[0].startsWith("--")) {
            System.out.println("usage: EmojiRenderTest <outDir> [options]");
            return null;
        }
        o.outDir = args[0];
        for (int i = 1; i < args.length; i++) {
            String option = args[i];
            boolean takesValue = !option.equals("--oplus") && !option.equals("--dump-refs")
                    && !option.equals("--map-only");
            String value = takesValue && i + 1 < args.length ? args[i + 1] : "";
            if (takesValue) {
                i++;
            }
            int equals = value.indexOf('=');
            switch (option) {
                case "--fonts-xml": o.fontsXml = value; break;
                case "--font-dir": o.fontDir = value; break;
                case "--fontmap": o.fontmapIn = value; break;
                case "--write-fontmap": o.fontmapOut = value; break;
                case "--testlib": o.testLib = value; break;
                case "--module": o.moduleLib = value; break;
                case "--replace": o.replace.add(value); break;
                case "--after": o.after.add(value); break;
                case "--hide": o.hide.add(value); break;
                case "--warm": o.warm.add(value); break;
                case "--base-font": o.baseFont = value; break;
                case "--expect": o.expect = value; break;
                case "--baseline": o.baseline = value; break;
                case "--glyphset": o.glyphset = value; break;
                case "--sweep": o.sweep = value; break;
                case "--sweep-text": o.sweepText = value; break;
                case "--map-only": o.mapOnly = true; break;
                case "--label": o.label = value; break;
                case "--oplus": o.oplus = true; break;
                case "--dump-refs": o.dumpRefs = true; break;
                case "--shape": o.shape = value; break;
                case "--locale": o.locale = value; break;
                case "--updatable":
                    if (equals < 0) {
                        break;
                    }
                    o.updatable.put(value.substring(0, equals), new File(value.substring(equals + 1)));
                    break;
                case "--ref":
                    if (equals < 0) {
                        break;
                    }
                    o.refs.put(value.substring(0, equals), value.substring(equals + 1));
                    break;
                default:
                    System.out.println("unknown option " + option);
                    return null;
            }
        }
        return o;
    }

    private static int run(String[] args) throws Exception {
        Options o = parse(args);
        if (o == null) {
            return 4;
        }
        new File(o.outDir).mkdirs();
        if (o.locale != null) {
            locale = o.locale;
        }
        if (o.testLib != null) {
            System.load(o.testLib);
        }

        // 1. Reference fonts, each drawn alone. They are loaded now, before the hook exists, and
        //    from their own paths, so they never share a cache entry with a hooked path.
        Map<String, Typeface> referenceTypefaces = new LinkedHashMap<>();
        for (Map.Entry<String, String> ref : o.refs.entrySet()) {
            referenceTypefaces.put(ref.getKey(), buildTypeface(o.baseFont, ref.getValue()));
        }
        System.out.println("REFERENCES " + referenceTypefaces.keySet()
                + (o.baseFont == null ? " as primary fonts" : " behind the primary font " + o.baseFont));

        // 2. The paths that already hold candidate fonts.
        boolean hook = !(o.replace.isEmpty() && o.after.isEmpty() && o.hide.isEmpty());
        if (hook) {
            if (o.testLib == null) {
                throw new IllegalStateException("--replace, --after and --hide need --testlib");
            }
            int patched = FontPreloadTest.installFopenHook();
            System.out.println("HOOK-PATCHED-SLOTS " + patched);
            if (patched <= 0) {
                throw new IllegalStateException("fopen hook could not be installed");
            }
        }
        if (hook) {
            setReplacedFontPaths(o.replace.toArray(new String[0]));
            if (!o.replace.isEmpty()) {
                System.out.println("REPLACED " + o.replace);
            }
        }

        // 3. The preloader, then explicit warm-up calls.
        long start = System.nanoTime();
        if (o.moduleLib != null) {
            System.out.println("MODULE-SUMMARY " + FontPreloadTest.runModuleNative(o.moduleLib));
            if (!o.replace.isEmpty()) {
                // Every path shown with a candidate file is one the preloader warms up: after it
                // ran each must hold a mapped font.
                Map<String, Long> mapped = fontMappings();
                List<String> missing = new ArrayList<>();
                for (String pair : o.replace) {
                    String path = pair.substring(0, pair.indexOf('='));
                    if (!mapped.containsKey(path)) {
                        missing.add(path);
                    }
                }
                System.out.println("MODULE-FONTS-MAPPED " + (o.replace.size() - missing.size())
                        + " of " + o.replace.size() + (missing.isEmpty() ? "" : " missing " + missing));
            }
        }
        for (String path : o.warm) {
            hidden("nativeWarmUpCache", String.class).invoke(null, path);
            System.out.println("WARMED-UP " + path);
        }
        System.out.println("WARM-UP-MS " + (System.nanoTime() - start) / 1_000_000);
        System.out.println("MEMORY after warm-up " + memory());

        // 4. Module mounts restored: the paths answer with the system's own files or fail.
        if (hook) {
            setReplacedFontPaths(o.after.toArray(new String[0]));
            if (!o.hide.isEmpty()) {
                FontPreloadTest.setHiddenFontPaths(o.hide.toArray(new String[0]));
                System.out.println("HIDDEN " + o.hide);
            }
        }

        // 5. The font map.
        if (o.fontmapIn != null) {
            loadFontMap(o.fontmapIn);
        } else if (o.fontsXml == null) {
            hidden("loadPreinstalledSystemFontMap").invoke(null);
            System.out.println("FONTMAP-SOURCE real system configuration");
        } else {
            String dir = o.fontDir.endsWith("/") ? o.fontDir : o.fontDir + "/";
            buildFontMap(o.fontsXml, dir, o);
            System.out.println("FONTMAP-SOURCE " + o.fontsXml + " fonts in " + dir
                    + (o.updatable.isEmpty() ? "" : " with updated fonts " + o.updatable.keySet())
                    + (o.oplus ? " with the ROM's additional families" : ""));
        }
        if (o.fontmapOut != null) {
            writeFontMap(o.fontmapOut);
        }
        Typeface defaultTypeface = (Typeface) hidden("getDefault").invoke(null);
        Map<String, Typeface> systemMap = systemFontMap();
        System.out.println("FONTMAP-FAMILIES " + systemMap.size() + " default=" + defaultTypeface);

        if (o.shape != null) {
            shapeLines(o.shape, defaultTypeface, referenceTypefaces);
        }

        if (o.mapOnly) {
            System.out.println("FONTMAP-ONLY " + systemMap.size() + " families");
            return 0;
        }

        // 6. and 7. Every sample through the regular text stack, then which single font draws
        //       the same picture. The samples of a sweep are judged one at a time: the pictures
        //       of thousands of samples would not fit in the heap.
        Map<String, String> baseline = o.baseline == null ? null : readBaseline(o.baseline);
        Report report = new Report();
        if (o.sweep == null && o.sweepText == null) {
            String[][] builtIn = samples();
            Ink[] system = drawAll(builtIn, defaultTypeface, o.outDir + "/" + o.label);
            Map<String, Ink[]> drawnBy = new LinkedHashMap<>();
            for (Map.Entry<String, Typeface> reference : referenceTypefaces.entrySet()) {
                String prefix = o.dumpRefs
                        ? o.outDir + "/" + o.label + "-ref-" + reference.getKey()
                        : null;
                drawnBy.put(reference.getKey(), drawAll(builtIn, reference.getValue(), prefix));
            }
            for (int i = 0; i < system.length; i++) {
                Map<String, Ink> pictures = new LinkedHashMap<>();
                for (Map.Entry<String, Ink[]> reference : drawnBy.entrySet()) {
                    pictures.put(reference.getKey(), reference.getValue()[i]);
                }
                judge(builtIn[i], i, system[i], pictures, o, baseline, report);
                System.out.println("EMOJI " + (i + 1) + " " + report.lastResult);
            }
            report.total = system.length;
        }
        if (o.sweep != null) {
            runSweep(o.sweep, "E", referenceTypefaces, defaultTypeface, o, baseline, report);
        }
        if (o.sweepText != null) {
            runSweep(o.sweepText, "Q", referenceTypefaces, defaultTypeface, o, baseline, report);
        }

        // 8. The set of code points the default typeface can draw.
        if (o.glyphset != null) {
            System.out.println("GLYPHSET-WRITTEN " + o.glyphset + " "
                    + writeGlyphSet(o.glyphset, defaultTypeface) + " lines");
        }

        System.out.println("FONTS-MAPPED " + fontMappings());
        System.out.println("MEMORY at the end " + memory());
        boolean ok = report.failures.isEmpty();
        StringBuilder sweeps = new StringBuilder();
        for (String sweep : report.sweeps) {
            sweeps.append(" sweep=").append(sweep);
        }
        System.out.println("EMOJI-TEST " + (ok ? "PASS" : "FAIL") + " label=" + o.label
                + " samples=" + report.total
                + (o.expect == null ? "" : " expect=" + o.expect + " drawn-by-expect=" + report.byExpect)
                + (o.baseline == null ? "" : " baseline=" + o.baseline) + sweeps
                + " failures=" + report.failures.size()
                + (ok ? "" : " first=" + report.failures.subList(0, Math.min(12, report.failures.size()))));
        return ok ? 0 : 1;
    }

    /** What the checks found so far. */
    private static final class Report {
        final List<String> failures = new ArrayList<>();
        final List<String[]> failedSamples = new ArrayList<>();
        final List<String> sweeps = new ArrayList<>();
        int total;
        int byExpect;
        String lastResult = "";
    }

    /**
     * Judges the lines of a sweep file one at a time and prints the failures. A sweep line only
     * needs the reference fonts its category can be drawn by. The first sheet full of failures
     * is drawn too.
     */
    private static void runSweep(String path, String defaultCategory,
                                 Map<String, Typeface> referenceTypefaces, Typeface defaultTypeface,
                                 Options o, Map<String, String> baseline, Report report)
            throws Exception {
        String[][] samples = readSweep(path, defaultCategory);
        Set<String> categories = new HashSet<>();
        for (String[] sample : samples) {
            categories.add(sample[0]);
        }
        Map<String, Typeface> wanted = new LinkedHashMap<>();
        for (Map.Entry<String, Typeface> reference : referenceTypefaces.entrySet()) {
            String label = reference.getKey();
            boolean emoji = categories.contains("E") && label.equals(o.expect);
            boolean system = categories.contains("W") && label.equals(SYSTEM_REF);
            boolean text = categories.contains("Q") && TEXT_REFS.contains(label);
            if (emoji || system || text) {
                wanted.put(label, reference.getValue());
            }
        }
        System.out.println("SWEEP " + path + " " + samples.length + " lines, categories " + categories
                + ", compared with " + wanted.keySet());
        Painter painter = new Painter();
        int firstFailure = report.failures.size();
        report.total += samples.length;
        report.sweeps.add(path);
        for (int i = 0; i < samples.length; i++) {
            Ink system = painter.draw(samples[i][2], defaultTypeface);
            Map<String, Ink> pictures = new LinkedHashMap<>();
            for (Map.Entry<String, Typeface> reference : wanted.entrySet()) {
                pictures.put(reference.getKey(), painter.draw(samples[i][2], reference.getValue()));
            }
            if (judge(samples[i], i, system, pictures, o, baseline, report)) {
                System.out.println("EMOJI " + (i + 1) + " " + report.lastResult);
            }
        }
        System.out.println("SWEEP-DONE " + path + " failures=" + (report.failures.size() - firstFailure));
        if (!report.failedSamples.isEmpty()) {
            // What the system draws, and what the one expected font would draw.
            String[][] failing = report.failedSamples.toArray(new String[0][]);
            String suffix = path.substring(path.lastIndexOf('/') + 1);
            drawAll(failing, defaultTypeface, o.outDir + "/" + o.label + "-fail-" + suffix);
            if (wanted.size() == 1) {
                drawAll(failing, wanted.values().iterator().next(),
                        o.outDir + "/" + o.label + "-fail-as-expected-" + suffix);
            }
            report.failedSamples.clear();
        }
    }

    /**
     * Checks one sample against the contract. Returns true when it failed; either way
     * report.lastResult holds the line to print.
     */
    private static boolean judge(String[] sample, int index, Ink system, Map<String, Ink> references,
                                 Options o, Map<String, String> baseline, Report report) {
        String category = sample[0];
        String name = sample[1];
        String where = "#" + (index + 1) + " " + name + " (" + sample[3] + ")";
        int[] stats = stats(system);
        String ref = COMPARED.contains(category) ? drawnBy(system, references) : "n/a";
        String result = "colored=" + stats[0] + " dark=" + stats[1] + " ink=" + stats[2]
                + " ref=" + ref;
        report.lastResult = category + " " + name + " " + result + " codes=" + sample[3];
        List<String> problems = new ArrayList<>();
        switch (category) {
            case "E":
                // The picture is the one the expected font draws, colored or not: a black or
                // white square is a correct emoji too.
                if (o.expect == null) {
                    if (stats[0] < 30) {
                        problems.add(where + " is not colored (" + result + ")");
                    }
                } else if (ref.equals(o.expect)) {
                    report.byExpect++;
                } else {
                    problems.add(where + " is drawn by " + ref + ", expected " + o.expect);
                }
                break;
            case "W":
            case "Q": {
                List<String> right = category.equals("W") ? Arrays.asList(SYSTEM_REF) : TEXT_REFS;
                boolean checkable = false;
                for (String label : right) {
                    checkable |= references.containsKey(label);
                }
                if (!checkable) {
                    if (stats[2] == 0) {
                        problems.add(where + " is blank");
                    }
                } else if (!right.contains(ref)) {
                    problems.add(where + " is drawn by " + ref + ", expected " + right);
                }
                break;
            }
            case "F":
                if (stats[0] < 30) {
                    problems.add(where + " is not colored (" + result + ")");
                }
                break;
            case "G":
                if (stats[2] == 0) {
                    problems.add(where + " is blank");
                } else if (stats[0] >= 30) {
                    problems.add(where + " is colored (" + result + ")");
                }
                break;
            case "Y":
                if (stats[2] < 40) {
                    problems.add(where + " is blank");
                }
                break;
            case "L":
            case "K":
                if (stats[2] == 0) {
                    problems.add(where + " is blank");
                }
                break;
            case "M":
                if (stats[0] < 30) {
                    problems.add(where + " has no colored emoji");
                }
                break;
            default:
                problems.add(where + " has an unknown category " + category);
        }
        // Symbols and plain text must look exactly as they did in the baseline run.
        if (baseline != null && UNCHANGED.contains(category)) {
            String before = baseline.get(name);
            if (before != null && !before.equals(result)) {
                problems.add(where + " changed against the baseline: was " + before + ", now "
                        + result);
            }
        }
        if (problems.isEmpty()) {
            return false;
        }
        report.failures.addAll(problems);
        if (report.failedSamples.size() < COLS * ROWS) {
            report.failedSamples.add(sample);
        }
        return true;
    }

    /**
     * The reference font whose picture is the system's. "none" for a blank picture, and
     * "?(<closest>, ...)" when no reference picture is close to it.
     */
    private static String drawnBy(Ink system, Map<String, Ink> references) {
        int ink = stats(system)[2];
        if (ink == 0) {
            return "none";
        }
        String ref = "n/a";
        long best = Long.MAX_VALUE;
        for (Map.Entry<String, Ink> reference : references.entrySet()) {
            long diff = differ(system, reference.getValue());
            if (diff < best) {
                best = diff;
                ref = reference.getKey();
            }
        }
        if (best > Math.max(24, ink / 40)) {
            return "?(" + ref + ",diff=" + best + "; " + sizes(system, references) + ")";
        }
        return ref;
    }

    /** Draws one sample at a time onto a scratch bitmap and cuts every picture down to its ink. */
    private static final class Painter {
        private final Bitmap bitmap = Bitmap.createBitmap(CELL_W, CELL_H, Bitmap.Config.ARGB_8888);
        private final Canvas canvas = new Canvas(bitmap);
        private final int[] pixels = new int[CELL_W * SAMPLE_AREA_H];

        Ink draw(String text, Typeface typeface) {
            canvas.drawColor(Color.TRANSPARENT, PorterDuff.Mode.SRC);
            drawSample(canvas, 0, 0, text, typeface);
            bitmap.getPixels(pixels, 0, CELL_W, 0, SAMPLE_Y, CELL_W, SAMPLE_AREA_H);
            return ink(pixels);
        }
    }

    /**
     * Lines of hex code points with one sample each; blank lines and lines starting with "#"
     * are left out. A line that starts with a compared category and a space, as in "W 00A9 FE0E",
     * has that category; every other line has the default one.
     */
    private static String[][] readSweep(String path, String defaultCategory) throws Exception {
        List<String[]> out = new ArrayList<>();
        try (BufferedReader reader = new BufferedReader(new FileReader(path))) {
            String line;
            while ((line = reader.readLine()) != null) {
                String hex = line.trim();
                if (hex.isEmpty() || hex.startsWith("#")) {
                    continue;
                }
                String category = defaultCategory;
                if (hex.length() > 2 && hex.charAt(1) == ' '
                        && COMPARED.contains(hex.substring(0, 1))) {
                    category = hex.substring(0, 1);
                    hex = hex.substring(2);
                }
                out.add(sample(category, "sweep " + hex, hex));
            }
        }
        System.out.println("SWEEP-READ " + path + " " + out.size() + " samples");
        return out.toArray(new String[0][]);
    }

    /**
     * The "EMOJI" lines of an earlier output: the name of a sample to its result. The samples
     * are found by name, so the order does not matter and samples may have been added since.
     */
    private static Map<String, String> readBaseline(String path) throws Exception {
        Map<String, String> result = new LinkedHashMap<>();
        try (BufferedReader reader = new BufferedReader(new FileReader(path))) {
            String line;
            while ((line = reader.readLine()) != null) {
                if (!line.startsWith("EMOJI ")) {
                    continue;
                }
                int resultStart = line.indexOf(" colored=");
                int resultEnd = line.indexOf(" codes=", resultStart);
                if (resultStart < 0 || resultEnd < 0) {
                    continue;
                }
                int nameStart = line.indexOf(' ', line.indexOf(' ') + 1) + 1;
                result.put(line.substring(nameStart, resultStart),
                        line.substring(resultStart + 1, resultEnd));
            }
        }
        System.out.println("BASELINE " + path + " " + result.size() + " samples");
        return result;
    }

    /**
     * Builds the font map the way system_server does: the font list parser, the fallback lists,
     * the typefaces, then Typeface.setSystemFontMap. Only the XML file and the font directory are
     * replaced by the candidate's.
     */
    private static void buildFontMap(String fontsXml, String fontDir, Options o) throws Exception {
        Class<?> systemFonts = Class.forName("android.graphics.fonts.SystemFonts");
        Class<?> fontConfigClass = Class.forName("android.text.FontConfig");
        Method internal = systemFonts.getDeclaredMethod("getSystemFontConfigInternal", String.class,
                String.class, String.class, String.class, Map.class, long.class, int.class);
        internal.setAccessible(true);
        Object fontConfig = internal.invoke(null, fontsXml, fontDir, OEM_XML, OEM_FONT_DIR,
                o.updatable.isEmpty() ? null : o.updatable, 0L, 0);
        if (o.oplus) {
            Field extField = systemFonts.getDeclaredField("STATIC_EXT");
            extField.setAccessible(true);
            Class<?> iStatic = Class.forName("android.graphics.fonts.ISystemFontExt$IStaticExt");
            fontConfig = iStatic.getMethod("apendIndividualFontFamily", fontConfigClass)
                    .invoke(extField.get(null), fontConfig);
        }
        printEmojiFamilies(fontConfigClass, fontConfig);

        Method buildFallback = systemFonts.getMethod("buildSystemFallback", fontConfigClass);
        @SuppressWarnings("unchecked")
        Map<String, Object> fallback = (Map<String, Object>) buildFallback.invoke(null, fontConfig);
        Method buildTypefaces = systemFonts.getMethod("buildSystemTypefaces", fontConfigClass, Map.class);
        @SuppressWarnings("unchecked")
        Map<String, Typeface> typefaces =
                (Map<String, Typeface>) buildTypefaces.invoke(null, fontConfig, fallback);
        Method setMap = Typeface.class.getDeclaredMethod("setSystemFontMap", Map.class);
        setMap.setAccessible(true);
        setMap.invoke(null, typefaces);
    }

    /** Prints the emoji and Symbola fonts of a parsed font configuration. */
    private static void printEmojiFamilies(Class<?> fontConfigClass, Object fontConfig)
            throws Exception {
        Class<?> familyClass = Class.forName("android.text.FontConfig$FontFamily");
        Class<?> fontClass = Class.forName("android.text.FontConfig$Font");
        Method getFontFamilies = fontConfigClass.getMethod("getFontFamilies");
        Method getLocaleList = familyClass.getMethod("getLocaleList");
        Method getFontList = familyClass.getMethod("getFontList");
        Method getFile = fontClass.getMethod("getFile");
        Method getPostScriptName = fontClass.getMethod("getPostScriptName");
        // The path the font list names, if this Android version records it.
        Method getOriginalPath = null;
        for (Method method : fontClass.getMethods()) {
            if (method.getName().equals("getOriginalPath")) {
                getOriginalPath = method;
            }
        }
        StringBuilder methods = new StringBuilder();
        for (Method method : fontClass.getMethods()) {
            methods.append(method.getName()).append(' ');
        }
        System.out.println("FONT-METHODS " + methods.toString().trim());
        for (Object family : (List<?>) getFontFamilies.invoke(fontConfig)) {
            for (Object font : (List<?>) getFontList.invoke(family)) {
                File file = (File) getFile.invoke(font);
                if (!file.getPath().contains("Emoji") && !file.getPath().contains("Symbola")) {
                    continue;
                }
                Object original = getOriginalPath == null ? null : getOriginalPath.invoke(font);
                System.out.println("FONTCONFIG lang=" + getLocaleList.invoke(family) + " file=" + file
                        + " postScriptName=" + getPostScriptName.invoke(font) + " original="
                        + (original == null ? "-" : ((File) original).getPath()));
            }
        }
    }

    /** Writes the current system font map the way system_server hands it to app processes. */
    private static void writeFontMap(String path) throws Exception {
        Map<String, Typeface> map = systemFontMap();
        SharedMemory shm = (SharedMemory) hidden("serializeFontMap", Map.class).invoke(null, map);
        ByteBuffer readOnly = shm.mapReadOnly();
        byte[] bytes = new byte[readOnly.capacity()];
        readOnly.get(bytes);
        SharedMemory.unmap(readOnly);
        try (FileOutputStream out = new FileOutputStream(path)) {
            out.write(bytes);
        }
        System.out.println("FONTMAP-WRITTEN " + path + " " + bytes.length + " bytes");
    }

    private static void loadFontMap(String path) throws Exception {
        byte[] bytes = Files.readAllBytes(Paths.get(path));
        SharedMemory shm = SharedMemory.create("fontMap", bytes.length);
        ByteBuffer writable = shm.mapReadWrite();
        writable.put(bytes);
        SharedMemory.unmap(writable);
        shm.setProtect(OsConstants.PROT_READ);
        hidden("setSystemFontMap", SharedMemory.class).invoke(null, shm);
        System.out.println("FONTMAP-LOADED " + path + " " + bytes.length
                + " bytes (deserialized like an app process)");
    }

    private static Map<String, Typeface> systemFontMap() throws Exception {
        @SuppressWarnings("unchecked")
        Map<String, Typeface> map = (Map<String, Typeface>) hidden("getSystemFontMap").invoke(null);
        return map;
    }

    /**
     * The glyphs the engine makes of every line of a file, with the default typeface and with
     * every reference typeface. Two things are printed: the glyphs of the whole line, and the
     * pieces a StaticLayout asks the canvas to draw, with the glyphs of each piece. A line that
     * comes out wrong on screen but right as a whole was cut into pieces before shaping.
     */
    private static void shapeLines(String path, Typeface system, Map<String, Typeface> references)
            throws Exception {
        for (String[] sample : readSweep(path, "E")) {
            System.out.println("SHAPE " + sample[3] + " system " + shapeLine(sample[2], system));
            for (Map.Entry<String, Typeface> reference : references.entrySet()) {
                System.out.println("SHAPE " + sample[3] + " " + reference.getKey() + " "
                        + shapeLine(sample[2], reference.getValue()));
            }
            System.out.println("LAYOUT " + sample[3] + " system " + layoutLine(sample[2], system));
            for (Map.Entry<String, Typeface> reference : references.entrySet()) {
                System.out.println("LAYOUT " + sample[3] + " " + reference.getKey() + " "
                        + layoutLine(sample[2], reference.getValue()));
            }
        }
    }

    private static TextPaint paintFor(Typeface typeface) {
        TextPaint paint = new TextPaint(Paint.ANTI_ALIAS_FLAG);
        paint.setTextSize(SIZE);
        paint.setColor(Color.BLACK);
        paint.setTypeface(typeface);
        paint.setTextLocales(LocaleList.forLanguageTags(locale));
        return paint;
    }

    /** The glyphs of one whole line as "file#number at x", in drawing order. */
    private static String shapeLine(String text, Typeface typeface) {
        PositionedGlyphs glyphs = TextRunShaper.shapeTextRun(text, 0, text.length(), 0,
                text.length(), 0f, 0f, false, paintFor(typeface));
        return describe(glyphs);
    }

    private static String describe(PositionedGlyphs glyphs) {
        StringBuilder out = new StringBuilder();
        int count = glyphs.glyphCount();
        for (int i = 0; i < count; i++) {
            File file = glyphs.getFont(i).getFile();
            out.append(i == 0 ? "" : " + ");
            out.append(file == null ? "?" : file.getName());
            out.append('#').append(glyphs.getGlyphId(i));
            out.append('@').append(Math.round(glyphs.getGlyphX(i)));
        }
        return count + " glyph(s) " + out;
    }

    /**
     * Lays one line out the way drawSample does and writes down what the layout asks the canvas
     * to draw. For every piece the glyphs are shaped once more with the same call the canvas
     * makes inside, so that the line shows what ends up on screen.
     */
    private static String layoutLine(String text, Typeface typeface) {
        TextPaint paint = paintFor(typeface);
        LogCanvas canvas = new LogCanvas();
        StaticLayout layout = StaticLayout.Builder.obtain(text, 0, text.length(), paint,
                CELL_W - 2 * SAMPLE_X)
                .setAlignment(Layout.Alignment.ALIGN_NORMAL)
                .setIncludePad(false)
                .setUseLineSpacingFromFallbacks(false)
                .build();
        canvas.save();
        canvas.translate(SAMPLE_X, SAMPLE_Y);
        layout.draw(canvas);
        canvas.restore();
        return layout.getLineCount() + " line(s), width " + Math.round(layout.getLineWidth(0))
                + (canvas.log.length() == 0 ? ", no draw call" : ", draws:" + canvas.log);
    }

    /** A canvas that writes down every text drawing call instead of drawing. */
    private static final class LogCanvas extends Canvas {
        final StringBuilder log = new StringBuilder();

        LogCanvas() {
            super(Bitmap.createBitmap(1, 1, Bitmap.Config.ARGB_8888));
        }

        @Override
        public void drawText(char[] text, int index, int count, float x, float y, Paint paint) {
            log.append(" drawText(").append(index).append(" +").append(count).append(")");
        }

        @Override
        public void drawText(CharSequence text, int start, int end, float x, float y,
                Paint paint) {
            log.append(" drawText(").append(start).append("..").append(end).append(")");
        }

        @Override
        public void drawText(String text, int start, int end, float x, float y, Paint paint) {
            log.append(" drawText(").append(start).append("..").append(end).append(")");
        }

        @Override
        public void drawTextRun(char[] text, int start, int count, int contextStart,
                int contextCount, float x, float y, boolean isRtl, Paint paint) {
            String piece = new String(text, contextStart, contextCount);
            log.append(" piece[").append(start).append(" +").append(count).append(" of ")
                    .append(contextCount).append("] = ")
                    .append(describe(TextRunShaper.shapeTextRun(piece, start - contextStart,
                            count, 0, contextCount, 0f, 0f, isRtl, paint)));
        }

        @Override
        public void drawTextRun(CharSequence text, int start, int end, int contextStart,
                int contextEnd, float x, float y, boolean isRtl, Paint paint) {
            String piece = text.subSequence(contextStart, contextEnd).toString();
            log.append(" piece[").append(start - contextStart).append(" +")
                    .append(end - start).append(" of ").append(piece.length()).append("] = ")
                    .append(describe(TextRunShaper.shapeTextRun(piece, start - contextStart,
                            end - start, 0, piece.length(), 0f, 0f, isRtl, paint)));
        }

        @Override
        public void drawGlyphs(int[] glyphIds, int glyphOffset, float[] positions,
                int positionOffset, int glyphCount, Font font, Paint paint) {
            log.append(" drawGlyphs(").append(glyphCount).append(" of ")
                    .append(font.getFile() == null ? "?" : font.getFile().getName()).append(")");
        }
    }

    private static void drawSample(Canvas canvas, int x, int y, String text, Typeface typeface) {
        TextPaint paint = new TextPaint(Paint.ANTI_ALIAS_FLAG);
        paint.setTextSize(SIZE);
        paint.setColor(Color.BLACK);
        paint.setTypeface(typeface);
        paint.setTextLocales(LocaleList.forLanguageTags(locale));
        StaticLayout layout = StaticLayout.Builder.obtain(text, 0, text.length(), paint, CELL_W - 2 * SAMPLE_X)
                .setAlignment(Layout.Alignment.ALIGN_NORMAL)
                .setIncludePad(false)
                .setUseLineSpacingFromFallbacks(false)
                .build();
        canvas.save();
        canvas.translate(x + SAMPLE_X, y + SAMPLE_Y);
        layout.draw(canvas);
        canvas.restore();
    }

    /**
     * Draws every sample with one typeface and cuts every picture down to its ink. When prefix
     * is not null, the samples are also drawn onto labelled sheets, written as
     * "<prefix>-<n>.png".
     */
    private static Ink[] drawAll(String[][] samples, Typeface typeface, String prefix)
            throws Exception {
        int perPage = COLS * ROWS;
        int pages = (samples.length + perPage - 1) / perPage;
        boolean sheets = prefix != null;
        Bitmap[] sheet = new Bitmap[sheets ? pages : 1];
        for (int p = 0; p < sheet.length; p++) {
            sheet[p] = Bitmap.createBitmap(COLS * CELL_W, ROWS * CELL_H, Bitmap.Config.ARGB_8888);
        }
        Paint labelPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        labelPaint.setTextSize(24f);
        labelPaint.setColor(Color.GRAY);
        Ink[] out = new Ink[samples.length];
        int[] pixels = new int[CELL_W * SAMPLE_AREA_H];
        for (int i = 0; i < samples.length; i++) {
            int page = sheets ? i / perPage : 0;
            int x = sheets ? (i / ROWS % COLS) * CELL_W : 0;
            int y = sheets ? i % ROWS * CELL_H : 0;
            Canvas canvas = new Canvas(sheet[page]);
            if (!sheets) {
                canvas.clipRect(0, 0, CELL_W, CELL_H);
                canvas.drawColor(Color.TRANSPARENT, PorterDuff.Mode.SRC);
            }
            drawSample(canvas, x, y, samples[i][2], typeface);
            if (sheets) {
                canvas.drawText((i + 1) + " " + samples[i][0] + " " + samples[i][1], x + SAMPLE_X,
                        y + 26, labelPaint);
            }
            sheet[page].getPixels(pixels, 0, CELL_W, x, y + SAMPLE_Y, CELL_W, SAMPLE_AREA_H);
            out[i] = ink(pixels);
        }
        for (int p = 0; p < sheet.length; p++) {
            if (sheets) {
                flattenOnWhite(sheet[p]);
                String name = prefix + "-" + (p + 1) + ".png";
                try (FileOutputStream stream = new FileOutputStream(name)) {
                    sheet[p].compress(Bitmap.CompressFormat.PNG, 100, stream);
                }
                System.out.println("SHEET " + name + " " + sheet[p].getWidth() + "x"
                        + sheet[p].getHeight());
            }
            sheet[p].recycle();
        }
        return out;
    }

    /** A picture cut down to its ink: width times height pixels, row by row. */
    private static final class Ink {
        int[] pixels = new int[0];
        int width;
        int height;
    }

    /** The picture without its empty border; width and height stay 0 when it has no ink. */
    private static Ink ink(int[] px) {
        int left = CELL_W;
        int top = SAMPLE_AREA_H;
        int right = -1;
        int bottom = -1;
        for (int y = 0; y < SAMPLE_AREA_H; y++) {
            for (int x = 0; x < CELL_W; x++) {
                if ((px[y * CELL_W + x] >>> 24) <= INK_ALPHA - 1) {
                    continue;
                }
                left = Math.min(left, x);
                top = Math.min(top, y);
                right = Math.max(right, x);
                bottom = Math.max(bottom, y);
            }
        }
        Ink out = new Ink();
        if (right < 0) {
            return out;
        }
        out.width = right - left + 1;
        out.height = bottom - top + 1;
        out.pixels = new int[out.width * out.height];
        for (int y = 0; y < out.height; y++) {
            System.arraycopy(px, (top + y) * CELL_W + left, out.pixels, y * out.width, out.width);
        }
        return out;
    }

    /** colored, dark and total pixel counts; a pixel counts as ink from alpha INK_ALPHA on. */
    private static int[] stats(Ink picture) {
        int colored = 0;
        int dark = 0;
        int total = 0;
        for (int p : picture.pixels) {
            if ((p >>> 24) < INK_ALPHA) {
                continue;
            }
            total++;
            int r = (p >> 16) & 0xFF;
            int g = (p >> 8) & 0xFF;
            int b = p & 0xFF;
            int max = Math.max(r, Math.max(g, b));
            int min = Math.min(r, Math.min(g, b));
            if (max - min > 40) {
                colored++;
            } else if (max < 150) {
                dark++;
            }
        }
        return new int[] {colored, dark, total};
    }

    /**
     * Number of pixels that look different in two pictures. Pictures of different sizes share
     * no pixel, so every pixel of the larger one counts.
     */
    private static long differ(Ink a, Ink b) {
        if (a.width != b.width || a.height != b.height) {
            return Math.max(a.pixels.length, b.pixels.length) + 1L;
        }
        long count = 0;
        for (int i = 0; i < a.pixels.length; i++) {
            int p = a.pixels[i];
            int q = b.pixels[i];
            if (Math.abs((p >>> 24) - (q >>> 24)) > 16
                    || Math.abs(((p >> 16) & 0xFF) - ((q >> 16) & 0xFF)) > 24
                    || Math.abs(((p >> 8) & 0xFF) - ((q >> 8) & 0xFF)) > 24
                    || Math.abs((p & 0xFF) - (q & 0xFF)) > 24) {
                count++;
            }
        }
        return count;
    }

    private static void flattenOnWhite(Bitmap bitmap) {
        int w = bitmap.getWidth();
        int h = bitmap.getHeight();
        int[] px = new int[w * h];
        bitmap.getPixels(px, 0, w, 0, 0, w, h);
        for (int i = 0; i < px.length; i++) {
            int p = px[i];
            int a = p >>> 24;
            int r = (((p >> 16) & 0xFF) * a + 255 * (255 - a)) / 255;
            int g = (((p >> 8) & 0xFF) * a + 255 * (255 - a)) / 255;
            int b = ((p & 0xFF) * a + 255 * (255 - a)) / 255;
            px[i] = 0xFF000000 | (r << 16) | (g << 8) | b;
        }
        bitmap.setPixels(px, 0, w, 0, 0, w, h);
    }

    /**
     * Writes the code points the default typeface can draw, plus the "cp fe0f" pairs it can draw
     * as emoji presentation. Returns the number of lines.
     */
    private static int writeGlyphSet(String path, Typeface typeface) throws Exception {
        Paint paint = new Paint();
        paint.setTypeface(typeface);
        paint.setTextLocales(LocaleList.forLanguageTags(locale));
        int count = 0;
        try (PrintWriter out = new PrintWriter(path, "US-ASCII")) {
            for (int cp = 0x20; cp <= 0x2FAFF; cp++) {
                if (cp >= 0xD800 && cp <= 0xDFFF) {
                    continue;
                }
                String text = new String(Character.toChars(cp));
                if (!paint.hasGlyph(text)) {
                    continue;
                }
                out.println(Integer.toHexString(cp));
                count++;
                if (paint.hasGlyph(text + "\uFE0F")) {
                    out.println(Integer.toHexString(cp) + " fe0f");
                    count++;
                }
            }
        }
        return count;
    }

    private static Method hidden(String name, Class<?>... params) throws Exception {
        Method method = Typeface.class.getDeclaredMethod(name, params);
        method.setAccessible(true);
        return method;
    }

    /** One family, one font file, no system fallback: text the font lacks stays empty. */
    /**
     * The regular weight of the family the default typeface starts with, as a family of its own.
     * Reference fonts are placed behind it, so that a line of reference text is placed exactly
     * like a line of the default typeface.
     */
    private static long familyPointer(String path) throws Exception {
        if (!new File(path).isFile()) {
            throw new IllegalStateException("missing font file " + path);
        }
        Class<?> fontBuilderClass = Class.forName("android.graphics.fonts.Font$Builder");
        Constructor<?> fontBuilderCtor = fontBuilderClass.getConstructor(File.class);
        Object fontBuilder = fontBuilderCtor.newInstance(new File(path));
        Object font = fontBuilderClass.getMethod("build").invoke(fontBuilder);

        Class<?> fontFamilyBuilderClass = Class.forName("android.graphics.fonts.FontFamily$Builder");
        Object fontFamilyBuilder = fontFamilyBuilderClass.getConstructor(Class.forName("android.graphics.fonts.Font"))
                .newInstance(font);
        Object family = fontFamilyBuilderClass.getMethod("build").invoke(fontFamilyBuilder);
        return (Long) Class.forName("android.graphics.fonts.FontFamily").getMethod("getNativePtr")
                .invoke(family);
    }

    /**
     * One family, one font file, no system fallback: text the font lacks stays empty.
     *
     * With a primary font the family comes second, the way the system reaches an emoji: the line
     * is then placed by the primary font exactly as it is for the default typeface. A scaled
     * bitmap that starts at a different height is sampled differently, so without this the same
     * glyph of the same font can come out with another height and other pixels.
     */
    private static Typeface buildTypeface(String primaryFont, String path) throws Exception {
        long[] families = new long[primaryFont == null ? 1 : 2];
        if (primaryFont != null) {
            families[0] = familyPointer(primaryFont);
        }
        families[families.length - 1] = familyPointer(path);

        Method createFromArray = Typeface.class.getDeclaredMethod(
                "nativeCreateFromArray", long[].class, long.class, int.class, int.class);
        createFromArray.setAccessible(true);
        long nativePtr = (Long) createFromArray.invoke(null, families, 0L, -1, -1);
        Constructor<Typeface> typefaceCtor = Typeface.class.getDeclaredConstructor(long.class, String.class);
        typefaceCtor.setAccessible(true);
        return typefaceCtor.newInstance(nativePtr, "reference");
    }

    /** The sizes of a picture and of every reference picture, in pixels. */
    private static String sizes(Ink system, Map<String, Ink> references) {
        StringBuilder out = new StringBuilder("pic=").append(system.width).append('x').append(system.height);
        for (Map.Entry<String, Ink> reference : references.entrySet()) {
            out.append(' ').append(reference.getKey()).append('=').append(reference.getValue().width)
                    .append('x').append(reference.getValue().height);
        }
        return out.toString();
    }

    /** Font files mapped into this process: path to total mapped bytes. */
    private static Map<String, Long> fontMappings() throws Exception {
        Map<String, Long> result = new TreeMap<>();
        try (BufferedReader reader = new BufferedReader(new FileReader("/proc/self/maps"))) {
            String line;
            while ((line = reader.readLine()) != null) {
                String[] words = line.split("\\s+");
                String path = words[words.length - 1];
                if (!path.startsWith("/") || !(path.endsWith(".ttf") || path.endsWith(".otf")
                        || path.endsWith(".ttc"))) {
                    continue;
                }
                String range = words[0];
                long bytes = Long.parseLong(range.substring(range.indexOf('-') + 1), 16)
                        - Long.parseLong(range.substring(0, range.indexOf('-')), 16);
                result.put(path, result.containsKey(path) ? result.get(path) + bytes : bytes);
            }
        }
        return result;
    }

    private static String memory() throws Exception {
        StringBuilder out = new StringBuilder();
        try (BufferedReader reader = new BufferedReader(new FileReader("/proc/self/status"))) {
            String line;
            while ((line = reader.readLine()) != null) {
                if (line.startsWith("VmRSS:") || line.startsWith("VmHWM:")) {
                    String[] parts = line.split("\\s+");
                    out.append(parts[0]).append(parts[1]).append("kB ");
                }
            }
        }
        return out.toString().trim();
    }

    // ---- Samples -------------------------------------------------------------------------------
    // Category, name, code points (hex, ASCII only so the file shows exactly what is tested).
    // What iOS does with each character was measured on iOS 16.4 (tools/ios_presentation.py).
    // The complete lists are swept with --sweep and --sweep-text; these are the ones to read.
    //   E  iOS draws an emoji: bare, with VS16, with VS15, in a sequence, or behind a letter
    //   W  iOS draws it with its system font: the 37 characters that are text when written bare,
    //      bare and with VS15
    //   Q  iOS draws it as a text symbol behind the text selector VS15
    //   F  an emoji behind a character from a font no reference font has: must be colored
    //   G  a text symbol behind the text selector, next to such a character: not colored, not blank
    //   Y  symbols, kaomoji and the like that Symbola is there for (must stay as they are)
    //   L, K, M  plain Latin, Chinese and mixed text

    private static String[] sample(String category, String name, String codePoints) {
        return new String[] {category, name, decode(codePoints), codePoints};
    }

    private static String decode(String codePoints) {
        StringBuilder out = new StringBuilder();
        for (String hex : codePoints.split(" ")) {
            out.appendCodePoint(Integer.parseInt(hex, 16));
        }
        return out.toString();
    }

    private static String[][] samples() {
        List<String[]> out = new ArrayList<>();
        // E: single characters, default emoji presentation on iOS
        out.add(sample("E", "grinning face", "1F600"));
        out.add(sample("E", "face with tears of joy", "1F602"));
        out.add(sample("E", "red heart", "2764"));
        out.add(sample("E", "fire", "1F525"));
        out.add(sample("E", "party popper", "1F389"));
        out.add(sample("E", "thumbs up", "1F44D"));
        out.add(sample("E", "folded hands", "1F64F"));
        out.add(sample("E", "star", "2B50"));
        out.add(sample("E", "sparkles", "2728"));
        out.add(sample("E", "check mark button", "2705"));
        out.add(sample("E", "cross mark", "274C"));
        out.add(sample("E", "sun with face", "1F31E"));
        out.add(sample("E", "dog face", "1F436"));
        out.add(sample("E", "birthday cake", "1F382"));
        out.add(sample("E", "automobile", "1F697"));
        out.add(sample("E", "red circle", "1F534"));
        out.add(sample("E", "eyes", "1F440"));
        out.add(sample("E", "skull", "1F480"));
        out.add(sample("E", "trophy", "1F3C6"));
        out.add(sample("E", "rocket", "1F680"));
        out.add(sample("E", "house", "1F3E0"));
        out.add(sample("E", "mahjong red dragon", "1F004"));
        out.add(sample("E", "alarm clock", "23F0"));
        out.add(sample("E", "hedgehog (5.0)", "1F994"));
        out.add(sample("E", "lizard (3.0)", "1F98E"));
        out.add(sample("E", "fly (13.0)", "1FAB2"));
        out.add(sample("E", "face holding back tears (14.0)", "1F979"));
        out.add(sample("E", "shaking face (15.0)", "1FAE8"));
        out.add(sample("E", "rightwards pushing hand (15.0)", "1FAF8"));
        out.add(sample("E", "fingerprint (16.0)", "1FAC6"));
        out.add(sample("E", "face with bags under eyes (16.0)", "1FAE9"));
        out.add(sample("E", "treasure chest (17.0)", "1FA8E"));
        out.add(sample("E", "regional indicator C alone", "1F1E8"));
        out.add(sample("E", "medium skin tone alone", "1F3FD"));
        // E: text-default characters that iOS draws as emoji when they are written bare
        out.add(sample("E", "smiling face, bare", "263A"));
        out.add(sample("E", "high voltage, bare", "26A1"));
        out.add(sample("E", "sun, bare", "2603"));
        out.add(sample("E", "umbrella, bare", "2602"));
        out.add(sample("E", "check mark, bare", "2714"));
        out.add(sample("E", "heavy plus sign, bare", "2795"));
        out.add(sample("E", "black small square, bare", "25AA"));
        // E: sequences
        out.add(sample("E", "flag China", "1F1E8 1F1F3"));
        out.add(sample("E", "flag United States", "1F1FA 1F1F8"));
        out.add(sample("E", "flag Japan", "1F1EF 1F1F5"));
        out.add(sample("E", "flag United Kingdom", "1F1EC 1F1E7"));
        out.add(sample("E", "flag England (tag sequence)", "1F3F4 E0067 E0062 E0065 E006E E0067 E007F"));
        out.add(sample("E", "thumbs up, medium skin tone", "1F44D 1F3FD"));
        out.add(sample("E", "woman scientist", "1F469 200D 1F52C"));
        out.add(sample("E", "astronaut", "1F9D1 200D 1F680"));
        out.add(sample("E", "couple with heart", "1F491"));
        out.add(sample("E", "family: man, woman, girl", "1F468 200D 1F469 200D 1F467"));
        out.add(sample("E", "family: adult, child", "1F9D1 200D 1F467"));
        out.add(sample("E", "family: adult, adult, child, child", "1F9D1 200D 1F9D1 200D 1F9D2 200D 1F9D2"));
        out.add(sample("E", "people holding hands, medium and light skin tone",
                "1F9D1 1F3FD 200D 1F91D 200D 1F9D1 1F3FB"));
        out.add(sample("E", "person with curly hair", "1F9D1 1F3FB 200D 1F9B1"));
        out.add(sample("E", "rainbow flag", "1F3F3 FE0F 200D 1F308"));
        out.add(sample("E", "heart on fire", "2764 FE0F 200D 1F525"));
        out.add(sample("E", "mending heart", "2764 FE0F 200D 1FA79"));
        // E: keycaps
        out.add(sample("E", "keycap number sign", "23 FE0F 20E3"));
        out.add(sample("E", "keycap digit one", "31 FE0F 20E3"));
        out.add(sample("E", "keycap asterisk", "2A FE0F 20E3"));
        out.add(sample("E", "keycap number sign without the selector", "23 20E3"));
        out.add(sample("E", "keycap digit one without the selector", "31 20E3"));
        out.add(sample("E", "keycap asterisk without the selector", "2A 20E3"));
        // E: the text selector on a default-emoji character does not turn it into text on iOS
        out.add(sample("E", "grinning face + VS15", "1F600 FE0E"));
        out.add(sample("E", "fire + VS15", "1F525 FE0E"));
        // E: VS16, and what iPhones send (a text-default character followed by VS16)
        out.add(sample("E", "sun + VS16", "2603 FE0F"));
        out.add(sample("E", "umbrella + VS16", "2602 FE0F"));
        out.add(sample("E", "cloud + VS16", "2601 FE0F"));
        out.add(sample("E", "pencil + VS16", "270F FE0F"));
        out.add(sample("E", "copyright + VS16", "A9 FE0F"));
        out.add(sample("E", "registered + VS16", "AE FE0F"));
        out.add(sample("E", "trade mark + VS16", "2122 FE0F"));
        out.add(sample("E", "right arrow + VS16", "27A1 FE0F"));
        out.add(sample("E", "scissors + VS16", "2702 FE0F"));
        out.add(sample("E", "check mark + VS16", "2714 FE0F"));
        out.add(sample("E", "heart exclamation + VS16", "2763 FE0F"));
        out.add(sample("E", "peace symbol + VS16", "262E FE0F"));
        out.add(sample("E", "telephone + VS16", "260E FE0F"));
        out.add(sample("E", "smiling face with VS16 (as iPhones send it)", "263A FE0F"));
        out.add(sample("E", "red heart with VS16 (as iPhones send it)", "2764 FE0F"));
        // E behind a letter from the system font
        out.add(sample("E", "female sign after a Latin letter", "61 2640"));
        out.add(sample("E", "warning sign with VS16 after a Latin letter", "61 26A0 FE0F"));
        // W: the 37 characters iOS draws with its system font, bare
        out.add(sample("W", "digits", "30 31 32 33 34 35 36 37 38 39"));
        out.add(sample("W", "number sign and asterisk", "23 2A"));
        out.add(sample("W", "copyright and registered", "A9 AE"));
        out.add(sample("W", "trade mark", "2122"));
        out.add(sample("W", "left right arrow", "2194"));
        out.add(sample("W", "arrows to the corners", "2196 2197 2198 2199"));
        out.add(sample("W", "eject", "23CF"));
        out.add(sample("W", "circled M", "24C2"));
        out.add(sample("W", "play and reverse", "25B6 25C0"));
        out.add(sample("W", "check box", "2611"));
        out.add(sample("W", "card suits", "2660 2663 2665 2666"));
        out.add(sample("W", "warning sign", "26A0"));
        out.add(sample("W", "airplane", "2708"));
        out.add(sample("W", "arrows up and down with a corner", "2934 2935"));
        out.add(sample("W", "letter buttons", "1F170 1F171 1F17E 1F17F"));
        // W: the same with VS15
        out.add(sample("W", "trade mark + VS15", "2122 FE0E"));
        out.add(sample("W", "warning sign + VS15", "26A0 FE0E"));
        out.add(sample("W", "airplane + VS15", "2708 FE0E"));
        out.add(sample("W", "heart suit + VS15", "2665 FE0E"));
        out.add(sample("W", "number sign + VS15", "23 FE0E"));
        // Q: a text symbol behind the text selector
        out.add(sample("Q", "sun + VS15", "2603 FE0E"));
        out.add(sample("Q", "umbrella + VS15", "2602 FE0E"));
        out.add(sample("Q", "smiling face + VS15", "263A FE0E"));
        out.add(sample("Q", "red heart + VS15", "2764 FE0E"));
        out.add(sample("Q", "skull and crossbones + VS15", "2620 FE0E"));
        out.add(sample("Q", "female sign + VS15", "2640 FE0E"));
        out.add(sample("Q", "double exclamation + VS15", "203C FE0E"));
        out.add(sample("Q", "black small square + VS15", "25AA FE0E"));
        out.add(sample("Q", "check mark + VS15", "2714 FE0E"));
        out.add(sample("Q", "high voltage + VS15", "26A1 FE0E"));
        out.add(sample("Q", "female sign with VS15 after a Latin letter", "61 2640 FE0E"));
        // F, G: signs that follow a character from another font. The text engine lets a sign
        // stay in the run of the character before it when that character's font has the sign.
        out.add(sample("F", "female sign after a black star", "2605 2640"));
        out.add(sample("F", "female sign after a Chinese character", "4E2D 2640"));
        out.add(sample("G", "female sign with VS15 after a black star", "2605 2640 FE0E"));
        out.add(sample("G", "female sign with VS15 after a Chinese character", "4E2D 2640 FE0E"));
        // Y: symbols that are no emoji anywhere
        out.add(sample("Y", "shrug", "AF 5C 5F 0028 30C4 0029 5F 2F AF"));
        out.add(sample("Y", "table flip", "0028 256F B0 25A1 B0 0029 256F FE35 0020 253B 2501 253B"));
        out.add(sample("Y", "kaomoji: acute, for all, small c", "0028 B4 2200 FF43 0029"));
        out.add(sample("Y", "kaomoji: middle dot, omega, middle dot", "FF65 3C9 FF65"));
        out.add(sample("Y", "kaomoji with a star", "0669 203F 25D5 203F 0666 2727"));
        out.add(sample("Y", "stars", "2605 2606 2726 2727 2729 272A 272B 272C 272D 272E 272F"));
        out.add(sample("Y", "music", "266A 266B 266C 2669 266D 266E 266F"));
        out.add(sample("Y", "hearts and flowers", "2661 2665 2766 2767 273F 2740 2738"));
        out.add(sample("Y", "arrows", "2190 2192 2191 2193 2194 21D2 21D4 279C 2794 27A4 27A5 27A6"));
        out.add(sample("Y", "math 1", "2202 2203 2205 2207 2208 2209 220B 220F 2211 2212 2217 221A 221D 221E"));
        out.add(sample("Y", "math 2", "2220 2227 2228 2229 222A 222B 2234 223C 2245 2248 2260 2261 2264 2265"));
        out.add(sample("Y", "math 3", "2282 2283 2284 2286 2287 2295 2297 22A5 22C5 2300 2301 2302"));
        out.add(sample("Y", "latin symbols", "A7 B6 2103 2109 2116 2117 2121 2126"));
        out.add(sample("Y", "runic", "16A0 16A2 16A6 16A8 16B1 16B2 16B3 16B7 16B9 16BA 16BB 16BE 16C1 16C3 16C7 16C8"));
        out.add(sample("Y", "rare letters", "2C70 2C71 2C72 2C73 2C74 2C75 2C76 2C77 2C78 2C79 2C7A 2C7B 2C7C 2C7D 2C7E 2C7F"));
        out.add(sample("Y", "enclosed numbers", "2460 2461 2462 2463 2464 2465 2466 2467 2468 2469 24EA 24EB 24EC"));
        out.add(sample("Y", "box drawing", "2500 2501 2502 2503 250C 2510 2514 2518 251C 2524 2550 2551 2554 2557"));
        out.add(sample("Y", "mahjong, domino, cards", "1F000 1F081 1F09F 1F0A1 1F0BF"));
        out.add(sample("Y", "mathematical script letters", "1D482 1D4B6 1D4B4 1D4BE 1D4B0"));
        out.add(sample("Y", "chess and card suits", "2654 2655 2656 2657 2658 2659 265A 265B 265C 265D 265E 2660 2663"));
        out.add(sample("Y", "checks and crosses", "2713 2715 2717 2718 2719 271A 271B 271C 2720"));
        out.add(sample("Y", "technical", "2308 2309 230A 2310 2311 2312 2315 2318 231C 231D 231E 231F 2320 2321"));
        out.add(sample("Y", "misc", "2698 26A2 26A3"));
        out.add(sample("L", "latin", "41 56 41 57 41 20 54 6F 72 74 65 6C 6C 69 6E 69 20 30 31 32 33"));
        out.add(sample("K", "chinese", "4E2D 6587 5B57 4F53 6D4B 8BD5 FF0C 7B80 4F53 663E 793A 3002"));
        out.add(sample("M", "mixed", "4F60 597D 1F600 4E16 754C 20 54 65 73 74 1F389 20 65 6E 64"));
        return out.toArray(new String[0][]);
    }
}
