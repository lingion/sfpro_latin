import android.graphics.Paint;
import android.graphics.Typeface;
import android.os.SharedMemory;
import android.system.OsConstants;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.FileReader;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * On-device self test for the sfpro_latin Zygisk font preloader. Runs inside app_process.
 *
 * Usage: FontPreloadTest <mode> <workDir> <testLib> <moduleLib>
 *
 * Modes:
 *   make    Fonts visible. Builds typefaces from the font files, writes the serialized font map
 *           (the bytes an app process receives from system_server) to workDir/fontmap.bin and
 *           prints the text widths of the real font files.
 *   red     Fonts moved away before the font map is loaded and before any layout. This is the
 *           state of an app whose module mounts were removed. Expected: native crash.
 *   green   Same as red, but Typeface.nativeWarmUpCache(path) is called first (what the
 *           preloader does). Expected: no crash, widths identical to "make".
 *   module  Loads the real module library through zygisk_module_entry with a fake Zygisk API
 *           table and checks that the module's fonts end up mapped in this process.
 *   e2e-ref Builds the real system font map from the system's own XML files, the way
 *           system_server does, serializes it to workDir/fontmap-real.bin, deserializes it and
 *           prints the text widths of every family.
 *   e2e     Runs the real module, then makes libhwui's fopen() fail for the module's font paths
 *           (what removed mounts look like to the font loader), then deserializes the real font
 *           map and measures every family. Expected: no crash, widths identical to "e2e-ref".
 *
 * The paths of the module's font files, which "module" and "e2e" check, are read from
 * <workDir>/module-fonts.txt: one path per line, as build.sh derives them from
 * module/system/fonts.
 */
public final class FontPreloadTest {
    private static final String LATIN_SAMPLE = "AVAWA Tortellini 0123 Hamburgo";
    private static final String CJK_SAMPLE = "中文字体测试,简体显示。";

    private static final String[] KEYS = {"sans-serif", "x-cjk", "x-cjk-500", "x-roboto"};
    private static final String[] SAMPLES = {LATIN_SAMPLE, CJK_SAMPLE, CJK_SAMPLE, LATIN_SAMPLE};
    private static final String SYMBOL_SAMPLE = "∀٩◕♪♬✝❀♛";
    private static final String[] ALL_SAMPLES = {LATIN_SAMPLE, CJK_SAMPLE, SYMBOL_SAMPLE};

    private static Method sWarmUpCache;
    private static Method sSerializeFontMap;
    private static Method sSetSystemFontMap;
    private static Method sGetSystemFontMap;

    static native String runModuleNative(String modulePath);
    static native int installFopenHook();
    static native void setHiddenFontPaths(String[] paths);

    private FontPreloadTest() {}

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

    private static int run(String[] args) throws Exception {
        if (args.length < 2) {
            System.out.println(
                    "usage: FontPreloadTest <make|red|green|module|e2e-ref|e2e> <workDir> <testLib> <moduleLib>");
            return 4;
        }
        String mode = args[0];
        String workDir = args[1];
        if (args.length > 2 && !args[2].isEmpty()) {
            System.load(args[2]);
        }
        sWarmUpCache = hidden("nativeWarmUpCache", String.class);
        sSerializeFontMap = hidden("serializeFontMap", Map.class);
        sSetSystemFontMap = hidden("setSystemFontMap", SharedMemory.class);
        sGetSystemFontMap = hidden("getSystemFontMap");
        System.out.println("HIDDEN-API reflection on Typeface works");

        switch (mode) {
            case "make":
                return make(workDir);
            case "red":
                return lazy(workDir, false);
            case "green":
                return lazy(workDir, true);
            case "module":
                return module(workDir, args[3]);
            case "e2e-ref":
                return e2eReference(workDir);
            case "e2e":
                return e2e(workDir, args[3]);
            default:
                System.out.println("unknown mode " + mode);
                return 4;
        }
    }

    /** Fonts are visible: produce the serialized font map and the reference widths. */
    private static int make(String workDir) throws Exception {
        String latin = workDir + "/src-latin.ttf";
        String cjk = workDir + "/src-cjk.ttf";
        requireFile(latin);
        requireFile(cjk);

        // This process has no system font map yet, so Typeface.Builder cannot resolve its
        // fallback typeface. Build the typefaces the way SystemFonts does, from native parts.
        Map<String, Typeface> map = new LinkedHashMap<>();
        map.put(KEYS[0], buildTypeface(latin, null));
        map.put(KEYS[1], buildTypeface(cjk, null));
        map.put(KEYS[2], buildTypeface(cjk, "'wght' 500"));
        map.put(KEYS[3], buildTypeface("/system/fonts/Roboto-Regular.ttf", null));

        for (int i = 0; i < KEYS.length; i++) {
            printWidth("REFERENCE", KEYS[i], measure(map.get(KEYS[i]), SAMPLES[i]));
        }

        SharedMemory shm = (SharedMemory) sSerializeFontMap.invoke(null, map);
        ByteBuffer readOnly = shm.mapReadOnly();
        byte[] bytes = new byte[readOnly.capacity()];
        readOnly.get(bytes);
        SharedMemory.unmap(readOnly);
        try (FileOutputStream out = new FileOutputStream(workDir + "/fontmap.bin")) {
            out.write(bytes);
        }
        System.out.println("FONTMAP-WRITTEN " + bytes.length + " bytes");
        return 0;
    }

    /**
     * Loads the serialized font map the way an app process does. If warm is false the font files
     * are simply gone (the bug); if warm is true they are warmed up before they disappear.
     */
    private static int lazy(String workDir, boolean warm) throws Exception {
        String latin = workDir + "/src-latin.ttf";
        String cjk = workDir + "/src-cjk.ttf";
        requireFile(latin);
        requireFile(cjk);

        if (warm) {
            sWarmUpCache.invoke(null, latin);
            sWarmUpCache.invoke(null, cjk);
            System.out.println("WARMED-UP " + latin + " " + cjk);
        }
        hide(latin);
        hide(cjk);
        System.out.println("HIDDEN font files are no longer reachable at their paths");

        byte[] bytes = Files.readAllBytes(Paths.get(workDir + "/fontmap.bin"));
        SharedMemory shm = SharedMemory.create("fontMap", bytes.length);
        ByteBuffer writable = shm.mapReadWrite();
        writable.put(bytes);
        SharedMemory.unmap(writable);
        shm.setProtect(OsConstants.PROT_READ);
        System.out.println("FONTMAP-BUFFER-READY");
        sSetSystemFontMap.invoke(null, shm);
        System.out.println("FONTMAP-LOADED (deserialized like an app process)");

        @SuppressWarnings("unchecked")
        Map<String, Typeface> systemMap = (Map<String, Typeface>) sGetSystemFontMap.invoke(null);
        for (int i = 0; i < KEYS.length; i++) {
            Typeface typeface = systemMap.get(KEYS[i]);
            System.out.println("LAZY-TYPEFACE " + KEYS[i] + " " + typeface);
            printWidth(warm ? "GREEN" : "RED", KEYS[i], measure(typeface, SAMPLES[i]));
            System.out.println("MEASURED " + KEYS[i] + " without crash");
        }
        return 0;
    }

    /** Loads the real module with a fake Zygisk API table and checks the font mappings. */
    private static int module(String workDir, String moduleLib) throws Exception {
        requireFile(moduleLib);
        // A bare app_process has no system font map yet; this only notes it. Reading the field
        // is enough to make sure Typeface is initialized before the module runs.
        System.out.println("NOTE Typeface.DEFAULT before the module ran: " + Typeface.DEFAULT);

        Map<String, Long> before = fontMappings();
        long rssBefore = rssKb();
        long start = System.nanoTime();
        String summary = runModuleNative(moduleLib);
        long elapsedMs = (System.nanoTime() - start) / 1_000_000;
        long rssAfter = rssKb();
        Map<String, Long> after = fontMappings();

        System.out.println("MODULE-SUMMARY " + summary);
        System.out.println("MODULE-ELAPSED-MS " + elapsedMs);
        System.out.println("MODULE-RSS-KB before=" + rssBefore + " after=" + rssAfter);
        System.out.println("MODULE-MAPPED-BEFORE " + before);
        System.out.println("MODULE-MAPPED-AFTER " + after);

        boolean ok = summary.startsWith("OK api=5 preApp=1 postApp=-1 preServer=1 postServer=-1");
        String[] moduleFonts = moduleFonts(workDir);
        for (String font : moduleFonts) {
            if (!after.containsKey(font)) {
                ok = false;
                System.out.println("MODULE-NOT-MAPPED " + font);
            }
        }
        System.out.println("MODULE-FONTS " + moduleFonts.length + " files");
        System.out.println("MODULE-TEST " + (ok ? "PASS" : "FAIL"));
        return ok ? 0 : 1;
    }

    /** The module's font paths, one per line of <workDir>/module-fonts.txt. */
    private static String[] moduleFonts(String workDir) throws Exception {
        List<String> out = new ArrayList<>();
        try (BufferedReader reader = new BufferedReader(new FileReader(workDir + "/module-fonts.txt"))) {
            String line;
            while ((line = reader.readLine()) != null) {
                line = line.trim();
                if (!line.isEmpty()) {
                    out.add(line);
                }
            }
        }
        if (out.isEmpty()) {
            throw new IllegalStateException("no font path in " + workDir + "/module-fonts.txt");
        }
        return out.toArray(new String[0]);
    }

    /** Real font map from the system's XML files; serialized copy kept for the "e2e" mode. */
    private static int e2eReference(String workDir) throws Exception {
        hidden("loadPreinstalledSystemFontMap").invoke(null);
        Map<String, Typeface> built = systemFontMap();
        System.out.println("FONTMAP-FAMILIES-BUILT " + built.size());
        SharedMemory shm = (SharedMemory) sSerializeFontMap.invoke(null, built);
        ByteBuffer readOnly = shm.mapReadOnly();
        byte[] bytes = new byte[readOnly.capacity()];
        readOnly.get(bytes);
        SharedMemory.unmap(readOnly);
        try (FileOutputStream out = new FileOutputStream(workDir + "/fontmap-real.bin")) {
            out.write(bytes);
        }
        System.out.println("FONTMAP-REAL-WRITTEN " + bytes.length + " bytes");

        sSetSystemFontMap.invoke(null, shm);
        int families = measureEveryFamily("REFERENCE-REAL");
        boolean ok = families > 0;
        System.out.println("E2E-REF-TEST " + (ok ? "PASS" : "FAIL"));
        return ok ? 0 : 1;
    }

    /**
     * Module runs first (fonts still visible), then the module's font paths stop opening, then
     * the real font map is loaded and every family lays out text.
     */
    private static int e2e(String workDir, String moduleLib) throws Exception {
        requireFile(moduleLib);
        System.out.println("NOTE Typeface.DEFAULT before the module ran: " + Typeface.DEFAULT);
        int patched = installFopenHook();
        System.out.println("HOOK-PATCHED-SLOTS " + patched);
        if (patched <= 0) {
            System.out.println("E2E-TEST FAIL (fopen hook could not be installed)");
            return 1;
        }

        String summary = runModuleNative(moduleLib);
        System.out.println("MODULE-SUMMARY " + summary);
        boolean ok = summary.startsWith("OK api=5 preApp=1 postApp=-1 preServer=1 postServer=-1");

        byte[] bytes = Files.readAllBytes(Paths.get(workDir + "/fontmap-real.bin"));
        SharedMemory shm = SharedMemory.create("fontMap", bytes.length);
        ByteBuffer writable = shm.mapReadWrite();
        writable.put(bytes);
        SharedMemory.unmap(writable);
        shm.setProtect(OsConstants.PROT_READ);

        // The module's font paths plus one plain file that is only there to show the hook works.
        String hiddenProbe = workDir + "/probe-hidden.ttf";
        String visibleProbe = workDir + "/probe-visible.ttf";
        String[] moduleFonts = moduleFonts(workDir);
        String[] hiddenPaths = Arrays.copyOf(moduleFonts, moduleFonts.length + 1);
        hiddenPaths[moduleFonts.length] = hiddenProbe;
        setHiddenFontPaths(hiddenPaths);
        System.out.println("HIDDEN " + moduleFonts.length + " module font paths and " + hiddenProbe);
        for (String font : moduleFonts) {
            System.out.println("MODULE-FONT-MAPPED " + isMapped(font) + " " + font);
        }
        sWarmUpCache.invoke(null, hiddenProbe);
        sWarmUpCache.invoke(null, visibleProbe);
        boolean probeOk = !isMapped(hiddenProbe) && isMapped(visibleProbe);
        System.out.println("HOOK-PROBE blocked-file-mapped=" + isMapped(hiddenProbe)
                + " allowed-file-mapped=" + isMapped(visibleProbe));

        sSetSystemFontMap.invoke(null, shm);
        int families = measureEveryFamily("E2E");

        ok = ok && probeOk && families > 0;
        System.out.println("E2E-TEST " + (ok ? "PASS" : "FAIL") + " (module " + summary
                + ", hook probe " + probeOk + ", families " + families + ")");
        return ok ? 0 : 1;
    }

    /** Measures every family of the current system font map with three samples. */
    private static int measureEveryFamily(String phase) throws Exception {
        Map<String, Typeface> map = systemFontMap();
        for (Map.Entry<String, Typeface> entry : map.entrySet()) {
            Typeface typeface = entry.getValue();
            for (int i = 0; i < ALL_SAMPLES.length; i++) {
                printWidth(phase, entry.getKey() + " sample=" + i, measure(typeface, ALL_SAMPLES[i]));
            }
        }
        System.out.println("FAMILIES-MEASURED " + map.size());
        return map.size();
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Typeface> systemFontMap() throws Exception {
        return (Map<String, Typeface>) sGetSystemFontMap.invoke(null);
    }

    private static boolean isMapped(String path) throws Exception {
        try (BufferedReader reader = new BufferedReader(new FileReader("/proc/self/maps"))) {
            String line;
            while ((line = reader.readLine()) != null) {
                if (line.endsWith(path)) {
                    return true;
                }
            }
        }
        return false;
    }

    /** One family, one font file, optional variation settings such as "'wght' 500". */
    private static Typeface buildTypeface(String path, String variation) throws Exception {
        Class<?> fontBuilderClass = Class.forName("android.graphics.fonts.Font$Builder");
        Constructor<?> fontBuilderCtor = fontBuilderClass.getConstructor(File.class);
        Object fontBuilder = fontBuilderCtor.newInstance(new File(path));
        if (variation != null) {
            fontBuilderClass.getMethod("setFontVariationSettings", String.class).invoke(fontBuilder, variation);
        }
        Object font = fontBuilderClass.getMethod("build").invoke(fontBuilder);

        Class<?> fontFamilyBuilderClass = Class.forName("android.graphics.fonts.FontFamily$Builder");
        Object fontFamilyBuilder = fontFamilyBuilderClass.getConstructor(Class.forName("android.graphics.fonts.Font"))
                .newInstance(font);
        Object family = fontFamilyBuilderClass.getMethod("build").invoke(fontFamilyBuilder);
        long familyPtr = (Long) Class.forName("android.graphics.fonts.FontFamily").getMethod("getNativePtr")
                .invoke(family);

        Method createFromArray = Typeface.class.getDeclaredMethod(
                "nativeCreateFromArray", long[].class, long.class, int.class, int.class);
        createFromArray.setAccessible(true);
        long nativePtr = (Long) createFromArray.invoke(null, new long[]{familyPtr}, 0L, -1, -1);
        Constructor<Typeface> typefaceCtor = Typeface.class.getDeclaredConstructor(long.class, String.class);
        typefaceCtor.setAccessible(true);
        return typefaceCtor.newInstance(nativePtr, "test-family");
    }

    private static float measure(Typeface typeface, String text) {
        Paint paint = new Paint();
        paint.setTypeface(typeface);
        paint.setTextSize(100f);
        return paint.measureText(text);
    }

    private static void printWidth(String phase, String key, float width) {
        System.out.println("WIDTH " + phase + " " + key + " " + Float.toString(width));
    }

    private static Method hidden(String name, Class<?>... params) throws Exception {
        Method method = Typeface.class.getDeclaredMethod(name, params);
        method.setAccessible(true);
        return method;
    }

    private static void requireFile(String path) throws Exception {
        if (!new File(path).isFile()) {
            throw new IllegalStateException("missing file " + path);
        }
    }

    /** Moves the file aside so that its path can no longer be opened. */
    private static void hide(String path) throws Exception {
        Path hidden = Paths.get(path.replace("/src-", "/hidden-"));
        Files.move(Paths.get(path), hidden, java.nio.file.StandardCopyOption.REPLACE_EXISTING);
        if (new File(path).exists()) {
            throw new IllegalStateException("still reachable " + path);
        }
    }

    /** Font files mapped into this process: path to total mapped bytes. */
    private static Map<String, Long> fontMappings() throws Exception {
        Map<String, Long> result = new TreeMap<>();
        try (BufferedReader reader = new BufferedReader(new FileReader("/proc/self/maps"))) {
            String line;
            while ((line = reader.readLine()) != null) {
                int idx = line.indexOf("/system/fonts/");
                if (idx < 0) {
                    continue;
                }
                String path = line.substring(idx);
                String range = line.substring(0, line.indexOf(' '));
                long bytes = Long.parseLong(range.substring(range.indexOf('-') + 1), 16)
                        - Long.parseLong(range.substring(0, range.indexOf('-')), 16);
                result.put(path, result.containsKey(path) ? result.get(path) + bytes : bytes);
            }
        }
        return result;
    }

    private static long rssKb() throws Exception {
        try (BufferedReader reader = new BufferedReader(new FileReader("/proc/self/status"))) {
            String line;
            while ((line = reader.readLine()) != null) {
                if (line.startsWith("VmRSS:")) {
                    String[] parts = line.split("\\s+");
                    return Long.parseLong(parts[1]);
                }
            }
        }
        return -1;
    }
}
