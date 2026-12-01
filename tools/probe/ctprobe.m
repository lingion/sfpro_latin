// Which font does Apple's text engine pick for a character?
//
// usage: ctprobe <string list file> <base font file> <first language> [cascade font files...]
//
// The list file has one string per line, written as hex code points separated by spaces.
// Every string is laid out with Apple's CoreText three times:
//   engine-default  the system font with the cascade the engine builds by itself for the
//                   given first language (the fonts and the order come from the system);
//   system+cascade  the system font with exactly the font files given on the command line
//                   behind it;
//   file+cascade    the base font file with exactly the font files given behind it.
// For every string the PostScript names of the fonts that supply glyphs are printed, with
// the number of glyphs each one supplies. The last layout repeats the font order of a phone
// whose system font is the base font file and whose language fonts are the cascade files,
// so the first two layouts state the rule and the third shows whether that order obeys it.
#import <CoreText/CoreText.h>
#import <Foundation/Foundation.h>

static NSString *postScriptName(CTFontRef font) {
    CFStringRef name = CTFontCopyPostScriptName(font);
    NSString *result = [NSString stringWithString:(__bridge NSString *)name];
    CFRelease(name);
    return result;
}

static NSString *fontNames(CTLineRef line) {
    CFArrayRef runs = CTLineGetGlyphRuns(line);
    NSMutableArray *names = [NSMutableArray array];
    for (CFIndex i = 0; i < CFArrayGetCount(runs); i++) {
        CTRunRef run = (CTRunRef)CFArrayGetValueAtIndex(runs, i);
        CFIndex count = CTRunGetGlyphCount(run);
        if (count <= 0) {
            continue;
        }
        CFDictionaryRef attributes = CTRunGetAttributes(run);
        CTFontRef font = (CTFontRef)CFDictionaryGetValue(attributes, kCTFontAttributeName);
        if (!font) {
            continue;
        }
        [names addObject:[NSString stringWithFormat:@"%@*%ld", postScriptName(font), (long)count]];
    }
    return [names componentsJoinedByString:@","];
}

static CTFontDescriptorRef descriptorFromFile(NSString *path) {
    CFArrayRef descriptors =
            CTFontManagerCreateFontDescriptorsFromURL((__bridge CFURLRef)[NSURL fileURLWithPath:path]);
    if (!descriptors || CFArrayGetCount(descriptors) == 0) {
        fprintf(stderr, "cannot read font file %s\n", path.UTF8String);
        exit(2);
    }
    CTFontDescriptorRef first = (CTFontDescriptorRef)CFArrayGetValueAtIndex(descriptors, 0);
    CFRetain(first);
    CFRelease(descriptors);
    return first;
}

static NSString *namesOfDescriptors(CFArrayRef array) {
    NSMutableArray *names = [NSMutableArray array];
    for (CFIndex i = 0; i < CFArrayGetCount(array); i++) {
        CTFontDescriptorRef descriptor = (CTFontDescriptorRef)CFArrayGetValueAtIndex(array, i);
        CFStringRef name = CTFontDescriptorCopyAttribute(descriptor, kCTFontNameAttribute);
        [names addObject:name ? [NSString stringWithString:(__bridge NSString *)name] : @"?"];
        if (name) {
            CFRelease(name);
        }
    }
    return [names componentsJoinedByString:@", "];
}

// The given font with exactly the given fonts behind it.
static CTFontRef fontWithCascade(CTFontRef base, CFArrayRef cascade) {
    NSMutableDictionary *attributes =
            [NSMutableDictionary dictionaryWithDictionary:(__bridge NSDictionary *)
                                                       CTFontDescriptorCopyAttributes(
                                                               CTFontCopyFontDescriptor(base))];
    [attributes setObject:(__bridge NSArray *)cascade
                   forKey:(__bridge NSString *)kCTFontCascadeListAttribute];
    CTFontDescriptorRef descriptor =
            CTFontDescriptorCreateWithAttributes((__bridge CFDictionaryRef)attributes);
    return CTFontCreateWithFontDescriptor(descriptor, 0.0, NULL);
}

static CTLineRef line(NSString *text, CTFontRef font) {
    NSDictionary *attributes = @{(__bridge NSString *)kCTFontAttributeName : (__bridge id)font};
    NSAttributedString *string = [[NSAttributedString alloc] initWithString:text attributes:attributes];
    return CTLineCreateWithAttributedString((__bridge CFAttributedStringRef)string);
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc < 4) {
            fprintf(stderr,
                    "usage: ctprobe <string list file> <base font file> <first language> "
                    "[cascade font files...]\n");
            return 2;
        }
        NSString *list = [NSString stringWithContentsOfFile:[NSString stringWithUTF8String:argv[1]]
                                                   encoding:NSUTF8StringEncoding error:NULL];
        if (!list) {
            fprintf(stderr, "cannot read the string list\n");
            return 2;
        }
        NSArray *languages = @[[NSString stringWithUTF8String:argv[3]]];
        NSMutableArray *cascade = [NSMutableArray array];
        for (int i = 4; i < argc; i++) {
            [cascade addObject:(__bridge id)descriptorFromFile([NSString stringWithUTF8String:argv[i]])];
        }

        CTFontRef systemFont = CTFontCreateWithName(CFSTR(".AppleSystemUIFont"), 56, NULL);
        CFArrayRef systemCascade =
                CTFontCopyDefaultCascadeListForLanguages(systemFont, (__bridge CFArrayRef)languages);
        CTFontRef systemWithCascade = fontWithCascade(systemFont, (__bridge CFArrayRef)cascade);
        CTFontRef fileFont = CTFontCreateWithFontDescriptor(
                descriptorFromFile([NSString stringWithUTF8String:argv[2]]), 56, NULL);
        CTFontRef fileWithCascade = fontWithCascade(fileFont, (__bridge CFArrayRef)cascade);

        printf("engine-default: %s with the cascade of the system for language %s\n",
                [postScriptName(systemFont) UTF8String],
                [(NSString *)languages[0] UTF8String]);
        printf("  cascade: %s\n", [namesOfDescriptors(systemCascade) UTF8String]);
        printf("system+cascade: %s with %s\n", [postScriptName(systemWithCascade) UTF8String],
                [namesOfDescriptors((__bridge CFArrayRef)cascade) UTF8String]);
        printf("file+cascade: family %s, PostScript name %s, with %s\n",
                [(__bridge NSString *)CTFontCopyFamilyName(fileWithCascade) UTF8String],
                [postScriptName(fileWithCascade) UTF8String],
                [namesOfDescriptors((__bridge CFArrayRef)cascade) UTF8String]);

        for (NSString *raw in [list componentsSeparatedByString:@"\n"]) {
            NSString *lineText = [[raw componentsSeparatedByString:@"#"] firstObject];
            NSMutableArray *words = [NSMutableArray array];
            for (NSString *word in [lineText componentsSeparatedByString:@" "]) {
                if (word.length) {
                    [words addObject:word];
                }
            }
            if (words.count == 0) {
                continue;
            }
            NSMutableString *text = [NSMutableString string];
            for (NSString *word in words) {
                UTF32Char value = (UTF32Char)strtoul(word.UTF8String, NULL, 16);
                UTF16Char units[2];
                if (CFStringGetSurrogatePairForLongCharacter(value, units)) {
                    [text appendFormat:@"%C%C", units[0], units[1]];
                } else {
                    [text appendFormat:@"%C", (unichar)value];
                }
            }
            CTLineRef a = line(text, systemFont);
            CTLineRef b = line(text, systemWithCascade);
            CTLineRef c = line(text, fileWithCascade);
            printf("%-14s engine-default:%-40s system+cascade:%-40s file+cascade:%s\n",
                    [words componentsJoinedByString:@" "].UTF8String, [fontNames(a) UTF8String],
                    [fontNames(b) UTF8String], [fontNames(c) UTF8String]);
            CFRelease(a);
            CFRelease(b);
            CFRelease(c);
        }
    }
    return 0;
}
