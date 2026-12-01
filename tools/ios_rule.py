#!/usr/bin/env python3
"""Make the phone present every emoji-capable character the way iOS presents it, and check that.

usage:
  ios_rule.py sets <ios table> <emoji data>
  ios_rule.py selftest <font> [<font> ...]
  ios_rule.py check [--locale L]... [--typeface T]... [--font-dir DIR]... [--updated NAME=FILE]...
                   [--emoji FILE] [--web] [--show N] <ios table> <emoji data> <font list> [<font list> ...]
  ios_rule.py fonts [--source DIR]... [--emoji FILE] --system FILE [--keep NAME]...
                   <out dir> <ios table> <emoji data> <font list> [<font list> ...]
  ios_rule.py arrange [--dry-run] [--without FILE]... <font list> [<font list> ...]

"sets" prints what iOS does with the characters that can be emoji, as tools/ios_presentation.py
measured it: those it draws as ordinary text (the system text set), those that are emoji
components, and those it draws as text only when the text selector U+FE0E follows.

"fonts" builds the font files of the module in <out dir> from the ROM files in the --source
directories (the first directory that has a file wins) so that the rule below holds in every font
list given. It never deletes anything and reports files in the output directory it did not make.

"arrange" moves the emoji families of each font list to the front of the fallback section,
writes them on the tag "und" in place of their own language tags, and puts a small family with
just the system text characters in front of them. With --without it takes out every family that
names a font the rule leaves without characters. Running it twice changes nothing the second time.

"check" reads the font lists the way Android does, picks the font for every emoji-capable
character (bare, with the text selector, with the emoji selector) the way the text engine does,
and compares the result with iOS. With --web it also follows the path a web page takes through
the drawing library and the web engine. Exit status 1 when something differs; the two accepted
kinds at the end of this text are listed but not counted.

"selftest" compares the fast font reader of this tool with fontTools on the given fonts.

The rule. Every font list gives each of its font files one of these roles:
  emoji        an emoji family: one whose language tag asks for emoji (und-Zsye), or one that
               nothing names but emoji font files. Left alone, and written on the tag "und".
  text style   the family with the text style tag (und-Zsym): loses every emoji-capable
               character. In web content the web engine asks this family first for every
               character that can be emoji, so it must not have any. When nothing is left, the
               family leaves the list.
  primary      the main font of a named typeface (the default sans-serif too): keeps the system
               text set, the characters iOS draws as text even when nothing follows them.
               Everything else that can be emoji goes, so that bare characters iOS draws as emoji
               reach the emoji font. The file gets no text selector entries: the engine gives the
               own font of a typeface the right of way for a sequence it maps.
  locale       a fallback family with any other language tag: loses every emoji-capable
               character, like the text style family. See below for why.
  fallback     a fallback family without a language tag: keeps the system text set, and keeps
               every other character iOS draws as text with the text selector through that
               selector alone: an explicit mapping for "character + U+FE0E", no bare character.
Characters the text engine never looks up in a font (the zero width joiner, the variation
selectors) are left alone everywhere.

Why the order of the families matters: the engine scores a bare character alike in every fallback
family, whatever font it holds, and takes the first of the best. So the emoji families stand before
every text family that still has such characters, and the family with the system text characters
stands before all of them, so that those characters are drawn by the system font.

Why the emoji families stand on the tag "und". A family whose tag asks for the emoji style (the
script Zsye, or the extension -u-em-emoji) is the color emoji family of its typeface, and that
changes two things in the text engine (FontCollection.cpp). It cuts a text run wherever a skin
tone is directly followed by another emoji character, so a sequence that does not end with the
skin tone falls apart and is drawn as its parts. And it gets an extra point for a bare character
when an app asks for the emoji style, which brings it before the family with the system text
characters. The tag "und" names no language, no script and no region: the engine gives the family
neither the flag nor a language score (measured on the emulator), and "character + emoji
selector" still reaches it, because the emoji font maps that selector for every character it
draws. The web engine still finds the family, by its own search: a page that needs emoji asks the
drawing library for the locale und-Zsye, then for its parent und, and only then for a family of
any language; the tag answers the second step, before the family with the system text characters
could answer the third.

Why a family with a language tag loses every emoji-capable character: the engine adds the likely
script to every language tag, so a request "zh-CN" is a request for Simplified Chinese, and the
family tagged zh-Hans gets the full language score. For "character + text selector" the own font
of a typeface has the right of way only when it maps the sequence, and the system font maps
neither selector. So a family with the language of the request that still has the character comes
out before the font the text asked for. Measured on the emulator: with the Chinese font keeping
the keycap characters, the text selector brought them out of that font under a Chinese locale,
where iOS draws them with its system font.

Why the plain fallback fonts lose the bare characters iOS draws as emoji: an app that asks the
engine for the text style (a language tag with und-Zsym or with -u-em-text) gives every text font
an extra point for a bare character, and the character would come out of a text font where iOS
shows the emoji font. The engine counts an explicit mapping of a sequence even when the font
lacks the bare character (CmapCoverage.cpp, getVSCoverage), so the text selector still finds the
text glyph.

What stays different from iOS. "check" lists these and does not count them:
  web pages   for a character that iOS draws as text with the text selector, web pages show the
              emoji. The web engine asks the drawing library for one font for the bare character
              and for the sequence, and the bare character, which iOS draws as emoji, is the
              common one.
  emoji style asked for   only in a list whose emoji family still carries the tag that asks for
              the emoji style: then an app asking for that style gets the emoji font for every
              character it has, except those in the typeface's own font. The own fonts of two
              typefaces of the phone (op-sans-en, sans-serif-smallcaps) lack some of the system
              text characters. The lists this tool writes have no such family.
"""
import argparse
import mmap
import os
import re
import struct
import sys
import xml.etree.ElementTree as ET
from collections import Counter, OrderedDict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import font_edit  # noqa: E402
import ios_presentation  # noqa: E402

VS15, VS16 = 0xFE0E, 0xFE0F
EMOJI, TEXT_STYLE, PRIMARY, LOCALE, FALLBACK = "emoji", "text style", "primary", "locale", "fallback"
SYSTEM_FILES = ("SysSans-En-Regular.ttf", "SysFont-Regular.ttf", "SFSymbols.ttf")
EMOJI_FILE = "NotoColorEmoji.ttf"
# The emoji fonts of the phone: a family that lists nothing but these is an emoji family.
EMOJI_FILES = (EMOJI_FILE, "NotoColorEmojiFlags.ttf", "NotoColorEmojiLegacy.ttf")
# The tag the emoji families are written on. It names no language, no script and no region.
NEUTRAL_TAG = "und"
SYMBOLS_FILE = "SFSymbols.ttf"
FIRST_FONT_SCORE = 1 << 32
COLOR_TABLES = (b"CBDT", b"COLR", b"sbix", b"SVG ")
FORMS = ((0, "bare"), (VS15, "text selector"), (VS16, "emoji selector"))
DEFAULT_LOCALES = ("zh-CN", "zh-TW", "ja-JP", "ko-KR", "en-US")


def never_looked_up(code):
    """Characters the text engine passes on without looking them up in a font."""
    return (code in (0x00AD, 0x034F, 0x061C, 0xFEFF) or 0x200C <= code <= 0x200F
            or 0x202A <= code <= 0x202E or 0x2066 <= code <= 0x2069
            or 0xFE00 <= code <= 0xFE0F or 0xE0100 <= code <= 0xE01EF)


# ---------------------------------------------------------------- reading fonts

def u16(mm, at):
    return struct.unpack_from(">H", mm, at)[0]


def u32(mm, at):
    return struct.unpack_from(">I", mm, at)[0]


def read_font(path, index=None):
    """(code points, variation sequences, has a color table) of a font file or one face of it.

    Code points: {code point: glyph number} of the Unicode character maps the text engine reads
    (formats 4 and 12), without those that map to glyph 0. Variation sequences:
    {selector: {code point: glyph number or None}}, None meaning "the glyph of the bare character".
    """
    with open(path, "rb") as handle:
        mm = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            return _read(mm, index, path)
        finally:
            mm.close()


def _read(mm, index, path):
    base = 0
    if mm[:4] == font_edit.COLLECTION_HEADER:
        face = 0 if index is None else index
        count = u32(mm, 8)
        if face >= count:
            raise ValueError("%s holds %d fonts, there is no number %d" % (path, count, face))
        base = u32(mm, 12 + 4 * face)
    elif index:
        raise ValueError("%s is not a collection" % path)
    tables = {}
    for i in range(u16(mm, base + 4)):
        at = base + 12 + 16 * i
        tables[mm[at:at + 4]] = struct.unpack_from(">III", mm, at + 4)
    if b"cmap" not in tables:
        raise ValueError("%s has no character map table" % path)
    at = tables[b"cmap"][1]
    codes, sequences = {}, {}
    for i in range(u16(mm, at + 2)):
        platform, encoding, offset = struct.unpack_from(">HHI", mm, at + 4 + 8 * i)
        sub = at + offset
        if (platform == 0 or (platform == 3 and encoding in (1, 10))) and u16(mm, sub) in (4, 12):
            codes.update(_format4(mm, sub) if u16(mm, sub) == 4 else _format12(mm, sub))
        elif platform == 0 and u16(mm, sub) == 14:
            sequences = _format14(mm, sub)
    return codes, sequences, any(tag in tables for tag in COLOR_TABLES)


def _format4(mm, sub):
    count = u16(mm, sub + 6) // 2
    ends = sub + 14
    starts = ends + 2 * count + 2
    deltas = starts + 2 * count
    ranges = deltas + 2 * count
    out = {}
    for i in range(count):
        first, last = u16(mm, starts + 2 * i), u16(mm, ends + 2 * i)
        delta, offset = u16(mm, deltas + 2 * i), u16(mm, ranges + 2 * i)
        for code in range(first, last + 1):
            if offset == 0:
                glyph = (code + delta) & 0xFFFF
            else:
                where = ranges + 2 * i + offset + 2 * (code - first)
                if where + 2 > len(mm):
                    break
                glyph = u16(mm, where)
                if glyph:
                    glyph = (glyph + delta) & 0xFFFF
            if glyph:
                out[code] = glyph
    return out


def _format12(mm, sub):
    out = {}
    for i in range(u32(mm, sub + 12)):
        first, last, glyph = struct.unpack_from(">III", mm, sub + 16 + 12 * i)
        if glyph:
            for code in range(first, last + 1):
                out[code] = glyph + code - first
    return out


def _format14(mm, sub):
    # Each record: a 3-byte selector and two 4-byte offsets counted from the start of this
    # subtable. A default range is a 3-byte first code point and a 1-byte number of further code
    # points after it; an explicit mapping is a 3-byte code point and a 2-byte glyph.
    out = {}
    for i in range(u32(mm, sub + 6)):
        at = sub + 10 + 11 * i
        selector = int.from_bytes(mm[at:at + 3], "big")
        entries = {}
        default, other = u32(mm, at + 3), u32(mm, at + 7)
        if default:
            default += sub
            for j in range(u32(mm, default)):
                at_range = default + 4 + 4 * j
                first = int.from_bytes(mm[at_range:at_range + 3], "big")
                for code in range(first, first + mm[at_range + 3] + 1):
                    entries[code] = None
        if other:
            other += sub
            for j in range(u32(mm, other)):
                at_mapping = other + 4 + 5 * j
                entries[int.from_bytes(mm[at_mapping:at_mapping + 3], "big")] = u16(mm, at_mapping + 3)
        out[selector] = entries
    return out


class FontData:
    """One font file (or one face of a collection) as the system can reach it."""
    cache = {}

    @classmethod
    def load(cls, path, index=None):
        key = (os.path.abspath(path), index or 0)
        if key not in cls.cache:
            codes, sequences, color = read_font(path, index)
            cls.cache[key] = cls(os.path.basename(path), codes, sequences, color)
        return cls.cache[key]

    def __init__(self, name, codes, sequences, color):
        self.name, self.codes, self.sequences, self.color = name, codes, sequences, color

    def has(self, code, selector=0):
        if selector == 0:
            return code in self.codes
        entries = self.sequences.get(selector)
        # An explicit glyph counts on its own; "the glyph of the bare character" only when the
        # bare character is in the character map.
        return (entries is not None and code in entries
                and (entries[code] is not None or code in self.codes))


def selftest(paths):
    """Compare the fast reader with fontTools on the given fonts, face by face."""
    problems, checked = [], 0
    for path in paths:
        raw = open(path, "rb").read()
        faces = [None]
        if raw[:4] == font_edit.COLLECTION_HEADER:
            faces = list(range(struct.unpack(">I", raw[8:12])[0]))
        for face in faces:
            mine = read_font(path, face)
            font = font_edit.load(raw, face)
            theirs = font_edit.unicode_maps(font)
            theirs_codes = set().union(*theirs.values()) if theirs else set()
            checked += 1
            label = "%s face %s" % (os.path.basename(path), face)
            if set(mine[0]) != theirs_codes:
                problems.append("%s: I read %d code points, fontTools %d (only mine: %s; only fontTools: %s)"
                                % (label, len(mine[0]), len(theirs_codes),
                                   _codes(set(mine[0]) - theirs_codes), _codes(theirs_codes - set(mine[0]))))
            if any(mine[0].get(code) != glyph for table in theirs.values() for code, glyph in table.items()):
                problems.append("%s: another glyph number than fontTools" % label)
            sequences = font_edit.variation_sequences(font)
            if mine[1] != sequences:
                problems.append("%s: variation sequences differ: mine %s, fontTools %s"
                                % (label, _sequences(mine[1]), _sequences(sequences)))
    for problem in problems:
        print("FAILED: " + problem)
    print("selftest: %d fonts read, %d problems" % (checked, len(problems)))
    return 1 if problems else 0


def _codes(codes):
    return " ".join("U+%04X" % code for code in sorted(codes)[:10]) + (" ..." if len(codes) > 10 else "")


def _sequences(sequences):
    return "{%s}" % ", ".join("U+%04X: %d entries" % (selector, len(entries))
                              for selector, entries in sorted(sequences.items()))


# ---------------------------------------------------------------- the iOS table

def presentation(word):
    """A cell of the iOS table as "emoji", "text" or "none"."""
    if word == "emoji":
        return "emoji"
    if word.startswith("text:") and word != "text:LastResort":
        return "text"
    return "none"


def read_ios_table(path):
    """{code point: (bare, with the text selector, with the emoji selector)}."""
    table = {}
    with open(path, encoding="us-ascii") as handle:
        for line in handle:
            parts = line.split()
            if len(parts) < 5 or not re.match(r"^[0-9A-F]{4,6}$", parts[0]):
                continue
            table[int(parts[0], 16)] = tuple(presentation(part.split("=", 1)[1]) for part in parts[2:5])
    return table


def sets_of(ios_table, emoji_data):
    """(system text set, its emoji components, text selector text set)."""
    system = {code for code, forms in ios_table.items() if forms[0] == "text"}
    components = system & emoji_data["Emoji_Component"]
    selector_text = {code for code, forms in ios_table.items() if forms[1] == "text"}
    return system, components, selector_text


def allowed(role, sets):
    """What a font in a role keeps of the emoji-capable characters: (as bare characters, through
    the text selector U+FE0E alone). None in the first place for: keep everything."""
    system, _components, selector_text = sets
    return {EMOJI: (None, set()), TEXT_STYLE: (set(), set()), PRIMARY: (system, set()),
            LOCALE: (set(), set()), FALLBACK: (system, selector_text - system)}[role]


# ---------------------------------------------------------------- reading font lists

class ListFont:
    def __init__(self, node):
        self.name = (node.text or "").strip()
        self.index = int(node.get("index", 0))
        self.fallback_for = node.get("fallbackFor")
        self.post_script_name = node.get("postScriptName")


class ListFamily:
    def __init__(self, node, number):
        self.name = node.get("name")
        self.langs = [tag for tag in node.get("lang", "").split(",") if tag]
        self.variant = node.get("variant")
        self.ignore = node.get("ignore") == "true"
        self.number = number
        self.fonts = [ListFont(child) for child in node if child.tag == "font"]
        self.role = role_of(self)

    def __repr__(self):
        return "family %d (%s)" % (self.number, self.name or ("fallback " + ",".join(self.langs) if self.langs else "fallback"))


def emoji_style(langs):
    """The emoji style the language tags of a family ask for: "emoji", "text" or "empty"."""
    return next((style for tag in langs for style in (Locale(tag).emoji,) if style != "empty"), "empty")


def is_emoji_family(name, langs, fonts):
    """Whether a family is an emoji family: its language tag asks for emoji, or nothing names it
    and it lists emoji font files alone (the way arrange writes the emoji families)."""
    if emoji_style(langs) == "emoji":
        return True
    return not name and bool(fonts) and all(font in EMOJI_FILES for font in fonts)


def role_of(family):
    if emoji_style(family.langs) == "text":
        return TEXT_STYLE
    if family.name:
        return PRIMARY
    if is_emoji_family("", family.langs, [font.name for font in family.fonts]):
        return EMOJI
    return LOCALE if family.langs else FALLBACK


class Family:
    """A font family as the system builds it for one place in one typeface."""

    def __init__(self, xml_family, entries, primary):
        self.xml, self.primary, self.role = xml_family, primary, xml_family.role
        self.langs = xml_family.langs
        # The flag of the text engine, which comes from the language tag alone; and whether the
        # family is one of the emoji families, which draws emoji with or without that flag.
        self.color = emoji_style(xml_family.langs) == "emoji"
        self.emoji_font = xml_family.role == EMOJI
        self.entries = entries  # [(FontData, face number or None)]
        self.files = sorted({data.name for data, _face in entries})

    def covers(self, code, selector=0):
        return any(data.has(code, selector) for data, _face in self.entries)

    def system_only(self):
        return all(data.name in SYSTEM_FILES for data, _face in self.entries)

    def __repr__(self):
        return "%s: %s" % (self.xml, ", ".join(self.files))


class FontList:
    """A font list with every font file looked up (the first directory that has it wins)."""

    def __init__(self, path, directories=(), updated=None):
        self.path, self.name = path, os.path.basename(path)
        self.directories, self.updated = list(directories), dict(updated or {})
        self.named, self.fallbacks, self.ignored = OrderedDict(), [], []
        self.missing, self.updates = [], []
        root = ET.parse(path).getroot()
        number = 0
        for node in root:
            if node.tag == "family-list":
                raise ValueError("%s uses family-list, which this tool does not model" % path)
            if node.tag != "family":
                continue
            family = ListFamily(node, number)
            number += 1
            family.entries = self._entries(family)
            if family.name:
                self.named.setdefault(family.name, []).append(family)
            elif family.ignore:
                self.ignored.append(family)
            else:
                self.fallbacks.append(family)
        self.aliases = {node.get("name"): node.get("to") for node in root if node.tag == "alias"}
        self._families = {}

    def _entries(self, family):
        """[(font entry, file path, face number or None)] of the fonts whose file was found."""
        found = []
        for font in family.fonts:
            target = self.updated.get(font.post_script_name) if font.post_script_name else None
            origin = "updated"
            if target is None:
                target = next((os.path.join(directory, font.name) for directory in self.directories
                               if os.path.exists(os.path.join(directory, font.name))), None)
                origin = "file"
            if target is None:
                self.missing.append("%s: %s" % (family, font.name))
                continue
            if origin == "updated":
                self.updates.append("%s: %s is %s" % (family, font.name, target))
            found.append((font, target, font.index if font.index else None))
        return found

    def families(self, xml_family, specific=None):
        """The family the system builds from a list family: its primary, or its fallback for a typeface.

        The fallback fonts written for the typeface replace the family's other fonts; when they
        cannot be loaded the other fonts are used.
        """
        key = (id(xml_family), specific)
        if key not in self._families:
            written = [entry for entry in xml_family.entries if entry[0].fallback_for == specific]
            plain = [entry for entry in xml_family.entries if entry[0].fallback_for is None]
            chosen = written if written else plain
            self._families[key] = (Family(xml_family, [(FontData.load(target, face), face) for _f, target, face in chosen], primary=xml_family.name is not None)
                                   if chosen else None)
        return self._families[key]

    def typefaces(self):
        """{typeface name: [Family, ...]} in the order the system builds them."""
        out = OrderedDict()
        for name, xml_families in self.named.items():
            families = [self.families(family) for family in xml_families]
            for fallback in self.fallbacks:
                specific = next((entry[0].fallback_for for entry in fallback.entries
                                 if entry[0].fallback_for == name), None)
                families.append(self.families(fallback, specific))
            out[name] = [family for family in families if family is not None]
        return out


# ---------------------------------------------------------------- the locale scoring of the text engine

BITS = {"Bopo": 1, "Hang": 2, "Hanb": 4 | 1, "Hani": 4, "Hans": 4 | 8, "Hant": 4 | 16, "Hira": 32,
        "Hrkt": 64 | 32, "Jpan": 4 | 64 | 32, "Kana": 64, "Kore": 4 | 2}


class Locale:
    """A language tag as the text engine stores it.

    Before the text engine reads a tag, its locale list cache adds the likely script to it with ICU
    (toLanguageTag in LocaleListCache.cpp calls uloc_addLikelySubtags), and the engine takes the
    script from that. So "zh-CN" is a request for Simplified Chinese, and a family tagged "ja" has
    the script Jpan. Measured on the emulator: a request "zh-CN" gives a family tagged zh-Hans the
    full score. Only the languages whose likely script is one of the scripts the engine tells
    apart are listed here. A tag of another language is left without a script; that can only change
    the score of a family with a language tag, and the rule below leaves no emoji-capable
    character in such a family, so it changes no pick.
    """

    LIKELY = {"zh": "Hans", "ja": "Jpan", "ko": "Kore", "yue": "Hant", "en": "Latn"}
    TRADITIONAL_CHINESE = ("TW", "HK", "MO")
    # The script the engine holds for a tag that names none, such as "und".
    NO_SCRIPT = "Zzzz"

    def __init__(self, tag):
        self.tag, self.emoji = tag, "empty"
        parts = tag.split("-")
        self.language = parts[0] if re.match(r"^[a-z]{2,3}$", parts[0]) else None
        self.script, self.bits = None, 0
        if self.language is None:
            return
        region = parts[1] if len(parts) > 1 and re.match(r"^([A-Z]{2}|[0-9]{3})$", parts[1]) else None
        if len(parts) > 1 and re.match(r"^[A-Z][a-z]{3}$", parts[1]):
            self.script = parts[1]
        elif self.language == "und":
            self.script = self.NO_SCRIPT
        elif self.language in self.LIKELY:
            traditional = self.language == "zh" and region in self.TRADITIONAL_CHINESE
            self.script = "Hant" if traditional else self.LIKELY[self.language]
        if self.script is not None:
            self.bits = BITS.get(self.script, 0)
        if self.script == "Zsye":
            self.emoji = "emoji"
        elif self.script == "Zsym":
            self.emoji = "text"
        extension = tag.split("-u-", 1)
        if len(extension) > 1 and "em-" in extension[1]:
            self.emoji = {"emoji": "emoji", "text": "text", "default": "default"}.get(
                extension[1].split("em-", 1)[1].split("-", 1)[0], "empty")


def supports(provided, requested):
    return requested != 0 and (provided & requested) == requested


def calc_score(requested, tags):
    """Locale::calcScoreFor: how well a font's language tags match one requested locale."""
    if not tags:
        return 0
    supported = [Locale(tag) for tag in tags]
    language_script = subtag = script = False
    for other in supported:
        if requested.emoji not in ("empty", "default") and requested.emoji == other.emoji:
            subtag = True
            if requested.language == other.language:
                return 4
        if other.script == requested.script or supports(other.bits, requested.bits):
            script = True
            if requested.language == other.language:
                language_script = True
    union = 0
    for other in supported:
        union |= other.bits
    if supports(union, requested.bits) and requested.language == supported[0].language \
            and len({other.language for other in supported}) == 1:
        return 3
    if language_script:
        return 3
    if subtag:
        return 2
    return 1 if script else 0


def locale_score(requested, tags):
    score = 0
    for locale in requested[:3]:
        score = score * 5 + calc_score(locale, tags)
    return score


def requested_style(requested):
    """The emoji style a locale list asks for: that of its first language that names one."""
    return next((locale.emoji for locale in requested if locale.emoji != "empty"), "empty")


def family_score(family, code, selector, requested):
    """FontCollection::calcFamilyScore. 0 when the family cannot draw the character."""
    has_selector_glyph = selector != 0 and family.covers(code, selector)
    if not has_selector_glyph and not family.covers(code):
        return 0
    if (selector == 0 or has_selector_glyph) and family.primary:
        return FIRST_FONT_SCORE
    if selector != 0 and has_selector_glyph:
        coverage = 3
    elif selector == VS16:
        coverage = 2 if family.color else 1
    elif selector == VS15:
        coverage = 1 if family.color else 2
    else:
        # A bare character: only a locale list that names an emoji style gives one kind of family
        # an extra score. "Do not give any extra score for the default emoji style."
        style = requested_style(requested)
        coverage = (2 if family.color == (style == "emoji") else 1) if style in ("emoji", "text") else 1
    return coverage << 29 | locale_score(requested, family.langs) << 1 | 1


def pick(families, code, selector, requested):
    """The family the text engine takes for a character in a typeface, or None."""
    best, best_score = None, 0
    for family in families:  # in the order of the typeface, so a tie goes to the first
        if best_score == FIRST_FONT_SCORE:
            break
        score = family_score(family, code, selector, requested)
        if score > best_score:
            best, best_score = family, score
    return best


# ---------------------------------------------------------------- check

def judge(code, want, best, sets, own_font=False):
    """One comparison between iOS and the family that was picked: a problem text or None.

    own_font: the pick is the font the text asked for, the main font of the typeface or the font of
    the web page. It draws what it has, as the chosen font does on iOS.
    """
    system, _components, _selector_text = sets
    shown = "emoji" if best.emoji_font else "text"
    detail = "%s from %s" % (shown, ", ".join(best.files))
    if want == "emoji":
        if not best.emoji_font:
            return "iOS shows emoji, the phone draws " + detail
        if not any(file == EMOJI_FILE for file in best.files):
            return "iOS shows its own emoji, the phone draws " + detail
        return None
    if want == "text":
        if best.emoji_font:
            return "iOS shows a text glyph, the phone draws " + detail
        if code in system and not own_font and not best.system_only():
            return "iOS shows the system font, the phone draws " + detail
        return None
    return "iOS shows nothing, the phone draws " + detail


class Report:
    """Problem lines grouped by kind, with a bound on how many of each are kept."""

    def __init__(self, show):
        self.show, self.counts, self.lines, self.hidden = show, Counter(), OrderedDict(), Counter()

    def add(self, kind, line):
        self.counts[kind] += 1
        if self.counts[kind] <= self.show:
            self.lines.setdefault(kind, []).append(line)
        else:
            self.hidden[kind] += 1

    def dump(self):
        for kind, lines in self.lines.items():
            print("    %s: %d" % (kind, self.counts[kind]))
            for line in lines:
                print("      " + line)
            if self.hidden[kind]:
                print("      ... and %d more" % self.hidden[kind])
        for kind in self.counts:
            if kind not in self.lines and kind != "picks compared":
                print("    %s: %d" % (kind, self.counts[kind]))

    def failures(self, accepted=()):
        """The number of picks that differ from iOS, not counting the accepted kinds."""
        return sum(count for kind, count in self.counts.items() if kind not in accepted and kind != "picks compared")


MISSING = "no font has the character"
LACKS = "the iOS emoji font of the module lacks the character (nothing on the phone has it)"
WEB_ACCEPTED = "web pages draw emoji where iOS draws a text glyph (accepted)"
STYLE_ACCEPTED = "an app asking for the emoji style gets the emoji font for a character its typeface lacks (accepted)"


def style_exception(want, best, requested):
    """Whether a difference comes from an app asking the text engine for the emoji style (a language
    tag with und-Zsye or with -u-em-emoji). The engine then gives the emoji font every character it
    has, except those in the typeface's own font. iOS has no such request, so such a character is
    drawn as iOS draws it only in typefaces whose own font has it."""
    return want == "text" and best.color and requested_style(requested) == "emoji"


def covering_families(font_list, codes):
    """{(code point, selector): [Family, ...]}: every family the list builds that the text engine
    may take for the character. A family without a glyph for the sequence still counts for it: the
    engine scores it lower, but it has the bare character."""
    unique = [family for family in font_list._families.values() if family is not None]
    out = {}
    for code in codes:
        bare = [family for family in unique if family.covers(code)]
        out[(code, 0)] = bare
        for selector in (VS15, VS16):
            out[(code, selector)] = bare + [family for family in unique
                                            if not family.covers(code) and family.covers(code, selector)]
    return out


def check_native(font_list, ios_table, emoji, sets, ios_codes, locale_lists, only, show):
    """Every typeface of one font list, for every locale list, compared with iOS."""
    report, codes = Report(show), sorted(code for code in emoji if not never_looked_up(code))
    typefaces = font_list.typefaces()  # also builds every family the list can make
    covering = covering_families(font_list, codes)
    for typeface, families in typefaces.items():
        if only and typeface not in only:
            continue
        rank = {id(family): index for index, family in enumerate(families)}
        for code in codes:
            expected = ios_table.get(code, ("emoji", "emoji", "emoji"))
            for index, (selector, form) in enumerate(FORMS):
                want = expected[index]
                # The table was measured on iOS 16.4. A character its font did not have yet is emoji on
                # the iOS the module's emoji font comes from.
                if want == "none" and code in ios_codes:
                    want = "emoji"
                candidates = [family for _position, family in sorted(
                    (rank[id(family)], family) for family in covering[(code, selector)] if id(family) in rank)]
                for requested in locale_lists:
                    report.counts["picks compared"] += 1
                    best = pick(candidates, code, selector, requested)
                    if best is None:
                        if want == "emoji":
                            report.add(MISSING if code in ios_codes else LACKS, "U+%04X %s" % (code, form))
                        continue
                    problem = judge(code, want, best, sets, own_font=best.primary)
                    if problem:
                        kind = STYLE_ACCEPTED if style_exception(want, best, requested) else problem.split(",")[0]
                        report.add(kind, "%s, typeface %s, locale %s: U+%04X %s: %s"
                                   % (font_list.name, typeface, "/".join(locale.tag for locale in requested),
                                      code, form, problem))
    return report


def check_layout(font_list, ios_font, system, emoji):
    """What must hold in the list itself: the emoji family, the family with the system text
    characters, and where they stand. Returns problem lines."""
    name, problems = font_list.name, []
    ordered = [family for group in font_list.named.values() for family in group] + font_list.fallbacks
    order = {id(family): index for index, family in enumerate(ordered)}
    emoji_families = [family for family in ordered if family.role == EMOJI]
    if not emoji_families:
        return ["%s: there is no emoji family" % name]
    for family in emoji_families:
        # See the text at the top of this file: the tag that asks for the emoji style makes the
        # family the color emoji family of the typeface, and any language lets it take characters
        # that iOS draws with the system font.
        if emoji_style(family.langs) == "emoji":
            problems.append("%s: %s still asks for the emoji style" % (name, family))
        elif [tag for tag in family.langs if tag != NEUTRAL_TAG]:
            problems.append("%s: %s still carries a language tag (%s)"
                            % (name, family, ", ".join(family.langs)))
    first = emoji_families[0]
    listed = [font.name for font in first.fonts]
    if listed != [EMOJI_FILE]:
        problems.append("%s: the first emoji family lists %s, expected %s alone" % (name, listed, EMOJI_FILE))
    elif ios_font:
        # The list family's entries are (font node, file path, face number).
        _font, target, face = first.entries[0]
        if FontData.load(target, face).codes != FontData.load(ios_font).codes:
            problems.append("%s: %s is not the iOS emoji font" % (name, target))
    symbols = [family for family in ordered if any(font.name == SYMBOLS_FILE for font in family.fonts)]
    if len(symbols) != 1:
        problems.append("%s: %d families list %s, expected exactly one" % (name, len(symbols), SYMBOLS_FILE))
        return problems
    family = symbols[0]
    if family.name or family.langs or family.ignore:
        problems.append("%s: the family with %s is %s, expected a plain fallback family" % (name, SYMBOLS_FILE, family))
    position = order[id(family)]
    for index, emoji_family in enumerate(emoji_families):
        if order[id(emoji_family)] != position + 1 + index:
            problems.append("%s: %s must be followed by the emoji families, %s is at place %d, expected %d"
                            % (name, SYMBOLS_FILE, emoji_family, order[id(emoji_family)], position + 1 + index))
            break
    after = ordered[position + 1 + len(emoji_families):position + 2 + len(emoji_families)]
    if after and (after[0].name or after[0].role == EMOJI):
        problems.append("%s: the family after the emoji families is %s, expected the first text fallback family" % (name, after[0]))
    before = ordered[:position]
    if any(not candidate.name and candidate.role != EMOJI for candidate in before):
        problems.append("%s: %s stands behind a text fallback family (%s)" % (
            name, SYMBOLS_FILE, next(candidate for candidate in before if not candidate.name and candidate.role != EMOJI)))
    kept = set().union(*(FontData.load(target, face).codes for _font, target, face in family.entries)) & set(emoji)
    latin = font_list.typefaces().get("sans-serif", [])
    latin_codes = set().union(*(data.codes for data, _face in latin[0].entries)) if latin and latin[0].system_only() else None
    if not kept <= system:
        problems.append("%s: %s holds characters iOS draws as emoji: %s" % (name, SYMBOLS_FILE, _codes(kept - system)))
    if latin_codes is not None and kept != system & latin_codes:
        problems.append("%s: %s must hold exactly the system text characters of the Latin font: missing %s, extra %s"
                        % (name, SYMBOLS_FILE, _codes(system & latin_codes - kept), _codes(kept - system & latin_codes)))
    return problems


def audit(font_list, emoji, sets, show):
    """The rule read back from the files: every text font with characters it should not have."""
    ordered = [family for group in font_list.named.values() for family in group] + font_list.fallbacks + font_list.ignored
    problems, hidden = [], 0
    for family in ordered:
        if family.role == EMOJI or family.ignore:
            continue
        keep, selector_only = allowed(family.role, sets)
        extra, with_selector = set(), set()
        for entry in family.entries:
            data = FontData.load(entry[1], entry[2])
            codes = set(data.codes)
            extra |= codes & emoji - keep
            for selector in (VS15, VS16):
                for code in data.sequences.get(selector, {}):
                    if selector == VS15 and code in selector_only and code not in codes:
                        continue  # the way the rule keeps a text selector entry: through the selector alone
                    with_selector.add(code)
        extra = {code for code in extra if not never_looked_up(code)} | with_selector
        if extra:
            line = "%s: %s, role %s, still has %d characters: %s" % (font_list.name, family, family.role, len(extra), _codes(extra))
            if len(problems) < show:
                problems.append(line)
            else:
                hidden += 1
    if hidden:
        problems.append("... and %d more fonts with characters they should not have" % hidden)
    return problems


# ---------------------------------------------------------------- check: web pages

class WebFamily:
    """A family as the drawing library of the web engine holds it."""

    def __init__(self, name, target, langs, variant, entries, emoji_font=None):
        self.name, self.target, self.langs = name, target, langs
        # A family without a variant attribute is elegant and compact at the same time.
        self.elegant_only, self.compact_only = variant == "elegant", variant == "compact"
        self.entries = entries
        self.files = sorted({data.name for data, _face in entries})
        self.color = any(data.color for data, _face in entries)
        # Whether the family is one of the emoji families, which the drawing library does not
        # know: it is taken from the font list.
        self.emoji_font = self.color if emoji_font is None else emoji_font

    def serves(self, elegant):
        """Whether the family answers a request for the elegant or the compact variant."""
        return not (self.elegant_only and not elegant or self.compact_only and elegant)

    def covers(self, code, selector=0):
        return any(data.has(code, selector) for data, _face in self.entries)

    def system_only(self):
        return all(data.name in SYSTEM_FILES for data, _face in self.entries)


LAST_RESORT = WebFamily("(last resort)", None, [], None, [])


class WebList:
    """A font list as the drawing library reads it: it knows neither "ignore" nor postScriptName."""

    def __init__(self, font_list):
        self.name = font_list.name
        self.named, self.fallbacks = OrderedDict(), []
        everything = ([family for group in font_list.named.values() for family in group]
                      + font_list.fallbacks + font_list.ignored)
        for xml_family in everything:
            plain = [entry for entry in xml_family.entries if entry[0].fallback_for is None]
            targets = []
            for entry in xml_family.entries:
                if entry[0].fallback_for and entry[0].fallback_for not in targets:
                    targets.append(entry[0].fallback_for)
            parts = [(xml_family.name, None, plain)] + [(None, target, [entry for entry in xml_family.entries
                                                                         if entry[0].fallback_for == target])
                                                        for target in targets]
            for name, target, entries in parts:
                if not entries:
                    continue
                family = WebFamily(name or "", target, xml_family.langs, xml_family.variant,
                                   [(FontData.load(path, face), face) for _font, path, face in entries],
                                   emoji_font=xml_family.role == EMOJI)
                if name:
                    self.named.setdefault(name, []).append(family)
                else:
                    self.fallbacks.append(family)
        for alias, target in font_list.aliases.items():
            for family in self.named.get(target, []):
                self.named.setdefault(alias, []).append(family)

    def skia_find(self, family_name, code, lang, elegant):
        """SkFontMgr_Android::onMatchFamilyStyleCharacter, one step of the search."""

        def usable(candidate):
            if lang and not any(tag.startswith(lang) for tag in candidate.langs):
                return False
            return candidate.serves(elegant) and candidate.covers(code)

        if family_name:
            for candidate in self.named.get(family_name, []):
                if usable(candidate):
                    return candidate
            for candidate in self.fallbacks:
                if candidate.target == family_name and usable(candidate):
                    return candidate
        for candidate in self.fallbacks:
            if not candidate.target and usable(candidate):
                return candidate
        for group in self.named.values():
            for candidate in group:
                if candidate.name != family_name and usable(candidate):
                    return candidate
        for candidate in self.fallbacks:
            if candidate.target and candidate.target != family_name and usable(candidate):
                return candidate
        return None

    def skia_match(self, family_name, code, langs):
        """The whole search: language tags from the last to the first, each up to its parent."""
        for name in ([family_name, ""] if family_name else [""]):
            for elegant in (True, False):
                for lang in reversed(langs):
                    while lang:
                        found = self.skia_find(name, code, lang, elegant)
                        if found is not None:
                            return found
                        lang = lang.rsplit("-", 1)[0] if "-" in lang else ""
                found = self.skia_find(name, code, "", elegant)
                if found is not None:
                    return found
        return None


def web_priority(code, selector, presentation):
    """Which kind of font the web engine asks for."""
    if selector == VS16:
        return "emoji"
    if selector == VS15:
        return "text"
    return "emoji" if code in presentation else "text"


def web_pick(web, generic, code, selector, priority, content_langs):
    """The family a web page ends up drawing a character with, and whether it is the page's own font.

    The page's own fonts come first. For a character with a selector they count only when they map
    the sequence. Otherwise the web engine asks the drawing library for the emoji font or for a text
    font, following the character and the selector. A font that has the bare character but not the
    sequence is passed over in the first round; when no font maps the sequence, the web engine goes
    through the fonts again and draws the bare character from the first that has it.
    """
    page = web.named.get(generic, [None])[0]
    if page is not None and page.covers(code, selector):
        return page, True
    name = "serif" if generic == "serif" else None
    if priority == "emoji":
        found = web.skia_match(name, code, ["und-Zsye"])
    else:
        found = web.skia_match(name, code, ["und-Zsym"])
        if found is not None and found.color:
            # The web engine asked for text and got a color font: it asks again without the emoji tags.
            found = web.skia_match(name, code, list(content_langs))
    if found is None:
        return LAST_RESORT, False
    if selector == 0 or found.covers(code, selector):
        return found, False
    if page is not None and page.covers(code):
        return page, True
    return (found if found.covers(code) else LAST_RESORT), False


def check_web(font_list, ios_table, emoji, sets, ios_codes, presentation, content_langs, show):
    """Three web pages (sans-serif, serif, monospace) against iOS."""
    report, web = Report(show), WebList(font_list)
    for generic in ("sans-serif", "serif", "monospace"):
        if generic not in web.named:
            report.add("the list has no family for " + generic, "%s: no %s family" % (font_list.name, generic))
            continue
        for code in sorted(emoji):
            if never_looked_up(code):
                continue
            expected = ios_table.get(code, ("emoji", "emoji", "emoji"))
            for index, (selector, form) in enumerate(FORMS):
                want = expected[index]
                if want == "none" and code in ios_codes:
                    want = "emoji"
                found, own_font = web_pick(web, generic, code, selector,
                                           web_priority(code, selector, presentation), content_langs)
                report.counts["picks compared"] += 1
                if found is LAST_RESORT:
                    if want == "emoji":
                        report.add(MISSING if code in ios_codes else LACKS, "web page in %s: U+%04X %s" % (generic, code, form))
                    continue
                if selector == VS15 and want == "text" and found.color:
                    # The web engine asks for the same fonts for a bare text-default character and for
                    # the same character with the text selector, so both cannot be right. The bare
                    # character, which is far more common, is the one that follows iOS.
                    report.add(WEB_ACCEPTED, "web page in %s: U+%04X text selector: emoji from %s"
                               % (generic, code, ", ".join(found.files)))
                    continue
                problem = judge(code, want, found, sets, own_font)
                if problem:
                    report.add(problem.split(",")[0], "%s, web page in %s: U+%04X %s: %s"
                               % (font_list.name, generic, code, form, problem))
    return report


# ---------------------------------------------------------------- fonts

def write_if_different(path, data):
    if os.path.exists(path) and open(path, "rb").read() == data:
        return False
    with open(path, "wb") as handle:
        handle.write(data)
    return True


def build_fonts(args):
    """Write the font files of the module into the output directory."""
    ios_table = read_ios_table(args.ios_table)
    emoji_data = ios_presentation.properties(args.emoji_data)
    emoji = emoji_data["Emoji"]
    sets = sets_of(ios_table, emoji_data)
    system = sets[0]
    edits, problems, lines, notes = OrderedDict(), [], [], []
    for path in args.font_list:
        listing = FontList(path, args.source)
        # Files the system image does not ship are skipped by the system, here as on the phone.
        notes += ["not on the phone, skipped by the system: " + line for line in listing.missing
                  if not line.endswith(SYMBOLS_FILE)]
        seen = set()
        for families in listing.typefaces().values():
            for family in families:
                if id(family) in seen:
                    continue
                seen.add(id(family))
                keep, selector_only = allowed(family.role, sets)
                for data, face in family.entries:
                    edit = edits.setdefault((data.name, face or 0), {"remove": set(), "selector": set(), "roles": Counter(),
                                                                     "codes": set(data.codes)})
                    edit["roles"][family.role] += 1
                    if keep is None:
                        continue
                    for selector in (VS15, VS16):
                        if data.sequences.get(selector):
                            problems.append("%s carries explicit mappings for U+%04X in %s; this tool cannot take those out"
                                            % (data.name, selector, family))
                    edit["remove"] |= edit["codes"] & emoji - keep
                    edit["selector"] |= edit["codes"] & selector_only
    for edit in edits.values():
        edit["remove"] = {code for code in edit["remove"] if not never_looked_up(code)}
        # A file that is also the main font of a typeface gets no text selector entries: the text
        # engine gives the own font of a typeface the right of way for a sequence it maps.
        if edit["roles"][PRIMARY]:
            edit["selector"] = set()
        edit["selector"] &= edit["remove"]
    # A font the rule leaves without a single character must not be shipped: the system would be
    # loading an empty font. Its families leave the lists instead.
    emptied = sorted({name for (name, _face), edit in edits.items() if edit["remove"] and
                      not [code for code in edit["codes"] - edit["remove"] if not never_looked_up(code)]})
    if emptied:
        problems.append("%s would be left without characters; take its families out of the lists first with: "
                        "ios_rule.py arrange %s <font lists>"
                        % (", ".join(emptied), " ".join("--without " + name for name in emptied)))
    if problems:
        for problem in problems[:args.show]:
            print("  " + problem)
        print("fonts: nothing written, %d problems" % len(problems))
        return 1
    os.makedirs(args.out_dir, exist_ok=True)
    produced = set()
    files = OrderedDict()
    for (name, face), edit in edits.items():
        if edit["remove"]:
            files.setdefault(name, OrderedDict())[face] = edit
    for name, faces in sorted(files.items()):
        source = next((os.path.join(directory, name) for directory in args.source
                       if os.path.exists(os.path.join(directory, name))), None)
        if source is None:
            problems.append("%s: no source file" % name)
            continue
        with open(source, "rb") as handle:
            raw = handle.read()
        roles = Counter()
        for edit in faces.values():
            roles.update(edit["roles"])
        role_text = ", ".join("%s x%d" % (role, count) for role, count in sorted(roles.items()))
        if raw[:4] == font_edit.COLLECTION_HEADER:
            out, removed = font_edit.strip_collection(
                raw, {face: (sorted(edit["remove"]), sorted(edit["selector"])) for face, edit in faces.items()})
            note = "; ".join("font %d without %d code points" % (face, len(codes)) for face, codes in sorted(removed.items()))
        elif len(faces) == 1 and 0 in faces:
            edit = faces[0]
            out, removed = font_edit.strip(raw, edit["remove"], edit["selector"])
            note = "%d code points out, %d kept for the text selector" % (len(removed), len(edit["selector"] & removed))
        else:
            problems.append("%s is not a collection but is listed with a face number" % name)
            continue
        written = write_if_different(os.path.join(args.out_dir, name), out)
        produced.add(name)
        lines.append("%s %s (%s): %s; %d bytes" % ("wrote" if written else "kept", name, role_text, note, len(out)))
    # The small family with the system text characters: the Latin font without everything else.
    with open(args.system, "rb") as handle:
        raw = handle.read()
    out, removed = font_edit.strip(raw, set(read_font(args.system)[0]) - system)
    target = os.path.join(args.out_dir, SYMBOLS_FILE)
    written = write_if_different(target, out)
    produced.add(SYMBOLS_FILE)
    kept = set(read_font(target)[0])
    if kept != system & set(read_font(args.system)[0]):
        problems.append("%s holds %s, expected the %d system text characters" % (SYMBOLS_FILE, _codes(kept), len(system)))
    lines.append("%s %s (%d characters of %s; %d bytes)"
                 % ("wrote" if written else "kept", SYMBOLS_FILE, len(kept), os.path.basename(args.system), len(out)))
    # The emoji font of iOS, copied unchanged.
    with open(args.emoji, "rb") as handle:
        raw = handle.read()
    written = write_if_different(os.path.join(args.out_dir, EMOJI_FILE), raw)
    produced.add(EMOJI_FILE)
    lines.append("%s %s (%d bytes, the iOS emoji font)" % ("wrote" if written else "kept", EMOJI_FILE, len(raw)))
    for line in notes + lines:
        print("  " + line)
    stale = sorted(set(os.listdir(args.out_dir)) - produced - set(args.keep))
    for name in stale:
        problems.append("%s is in %s but was not made by this tool" % (name, args.out_dir))
    for problem in problems:
        print("  " + problem)
    print("fonts: %d files made or kept, %d problems" % (len(produced), len(problems)))
    return 1 if problems else 0


# ---------------------------------------------------------------- arrange

# A family block with its indentation and, when it has one, the line break after it.
FAMILY_BLOCK = re.compile(r"[ \t]*<family(?=[\s>])[^>]*>.*?</family>[ \t]*\n?", re.S)
SYMBOLS_BLOCK = ('  <family>\n'
                 '    <font weight="400" style="normal">SFSymbols.ttf<axis tag="wght" stylevalue="400" />\n'
                 '    </font>\n'
                 '  </family>\n')


def opening(block):
    """The attributes of a family block's opening tag."""
    tag = block[block.index("<family"):]
    tag = tag[:tag.index(">") + 1]
    return ET.fromstring(tag[:-1] + "/>").attrib


def tags_of(attribs):
    return [tag for tag in attribs.get("lang", "").split(",") if tag]


def is_emoji(attribs, fonts=()):
    """Whether a family element is an emoji family, by its tag or by the fonts it lists."""
    return is_emoji_family(attribs.get("name"), tags_of(attribs), fonts)


def on_neutral_tag(block):
    """A family block with its opening tag replaced: every language tag gives way to "und"."""
    start = block.index("<family")
    end = block.index(">", start) + 1
    others = "".join(' %s="%s"' % (key, value) for key, value in opening(block).items() if key != "lang")
    return block[:start] + '<family lang="%s"%s>' % (NEUTRAL_TAG, others) + block[end:]


def is_plain_fallback(attribs):
    return not attribs.get("name") and attribs.get("ignore") != "true"


# The font file named between the tags of a font entry.
FONT_NAME = re.compile(r">\s*([^\s<>]+\.(?:ttf|ttc|otc|otf))")


def lists_font(element, without):
    """Whether a family element names one of the font files in "without"."""
    return element[0] == "family" and any(name in without for child in element[2] for name in FONT_NAME.findall(child.decode()))


def arrange(text, name, without=frozenset()):
    """The text of a font list with the system text family and the emoji families moved to the
    front of the fallback section, and without the families that name a font in "without" (a font
    the rule leaves without characters). Raises ValueError when the file has another shape."""
    if "<family-list" in text:
        raise ValueError("%s uses family-list, which this tool does not handle" % name)
    blocks = [(match.start(), match.end(), match.group(0)) for match in FAMILY_BLOCK.finditer(text)]
    written = len(re.findall(r"<family(?=[\s/>])", text))
    if written != len(blocks):
        raise ValueError("%s: %d families in the text, %d family blocks read" % (name, written, len(blocks)))
    emoji, symbols, rest, dropped = [], [], [], []
    for number, (start, end, block) in enumerate(blocks):
        attribs = opening(block)
        fonts = FONT_NAME.findall(block)
        ignored = attribs.get("ignore") == "true"
        if without.intersection(fonts):
            if is_emoji(attribs, fonts) and not ignored:
                raise ValueError("%s: the emoji family must not be taken out (%s)" % (name, ", ".join(fonts)))
            dropped.append((start, end))
        elif SYMBOLS_FILE in fonts:
            symbols.append((start, end))
        elif not ignored and is_emoji(attribs, fonts):
            emoji.append((start, end, on_neutral_tag(block), EMOJI_FILE in fonts, number))
        else:
            rest.append((start, block, attribs, fonts))
    emoji.sort(key=lambda item: (not item[3], item[4]))  # the emoji font of the module first
    gone = sorted(symbols + dropped + [(start, end) for start, end, _block, _first, _number in emoji])
    if not emoji:
        raise ValueError("%s: no emoji family" % name)
    target = next((start for start, _block, attribs, fonts in rest
                   if is_plain_fallback(attribs) and not is_emoji(attribs, fonts)), None)
    if target is None:
        raise ValueError("%s: no fallback family to put the emoji families in front of" % name)
    pieces, last = [], 0
    for start, end in gone:
        pieces.append(text[last:start])
        last = end
    pieces.append(text[last:])
    body = "".join(pieces)
    # The insertion point moves up by what was cut out in front of it.
    at = target - sum(end - start for start, end in gone if start < target)
    insertion = SYMBOLS_BLOCK + "".join(block if block.endswith("\n") else block + "\n"
                                        for _start, _end, block, _first, _number in emoji)
    return body[:at] + insertion + body[at:], len(emoji), len(symbols), len(dropped)


def elements(text):
    """Every element of a font list with its attributes and children, to compare two versions."""
    return [(node.tag, tuple(sorted(node.attrib.items())), tuple(ET.tostring(child) for child in node))
            for node in ET.fromstring(text)]


def verify_arranged(before, after, without=()):
    """Everything that must hold between a font list and its arranged copy. Returns problem lines."""
    without, problems = frozenset(without), []

    def attribs(element):
        return dict(element[1])

    def fonts(element):
        return [name for child in element[2] for name in FONT_NAME.findall(child.decode())]

    def emoji(element):
        return element[0] == "family" and attribs(element).get("ignore") != "true" \
            and is_emoji(attribs(element), fonts(element))

    def gone(element):
        return lists_font(element, without)

    def as_arranged(element):
        """An emoji family of the old list as the arranged list must hold it: on the tag "und"."""
        if not emoji(element) or emoji_style(tags_of(attribs(element))) != "emoji":
            return element
        kept = tuple(sorted((key, value) for key, value in element[1] if key != "lang"))
        return element[:1] + (kept + (("lang", NEUTRAL_TAG),),) + element[2:]

    old, new = [as_arranged(element) for element in elements(before)], elements(after)
    added = [element for element in new if element[0] == "family" and any(SYMBOLS_FILE.encode() in child for child in element[2])]
    if len(added) != 1:
        return ["expected exactly one new family with %s, found %d" % (SYMBOLS_FILE, len(added))]
    # The family with the system text characters is the only thing the arranged list may have in
    # addition (or it was there already); the only things it may lack are families with a font
    # that has no characters left, and all of those must be gone.
    if any(not gone(element) for element in Counter(old) - Counter(new)) \
            or Counter(new) - Counter(old) not in (Counter(), Counter(added)):
        problems.append("the other families of the list changed")
    if any(gone(element) for element in new):
        problems.append("a family with a font that has no characters left is still in the list")
    strip = lambda elements_: [element for element in elements_  # noqa: E731
                               if not emoji(element) and element != added[0] and not gone(element)]
    if strip(new) != strip(old):
        problems.append("the order of the other families changed")
    position = new.index(added[0])
    following = new[position + 1:position + 1 + sum(1 for element in new if emoji(element))]
    if not following or not all(emoji(element) for element in following):
        problems.append("the family with %s is not followed by the emoji families alone" % SYMBOLS_FILE)
    elif not any(EMOJI_FILE.encode() in child for child in following[0][2]):
        problems.append("the emoji family with the emoji font %s does not come first" % EMOJI_FILE)
    for element in following:
        tags = tags_of(attribs(element))
        if emoji_style(tags) == "emoji":
            problems.append("an emoji family still asks for the emoji style")
        elif [tag for tag in tags if tag != NEUTRAL_TAG]:
            problems.append("an emoji family still carries a language tag (%s)" % ", ".join(tags))
    after = new[position + 1 + len(following):position + 2 + len(following)]
    if after and (attribs(after[0]).get("name") or emoji(after[0])):
        problems.append("the emoji families are not in front of the fallback section")
    return problems


def run_arrange(args):
    problems, without = 0, set(args.without)
    for path in args.font_list:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        try:
            new, emoji, symbols, dropped = arrange(text, os.path.basename(path), without)
            again = arrange(new, os.path.basename(path), without)[:3]
            found = verify_arranged(text, new, without) \
                + ([] if again == (new, emoji, symbols) else ["arranging the result again changes it"])
        except (ValueError, ET.ParseError) as error:
            found = [str(error)]
            new, emoji, symbols, dropped = None, 0, 0, 0
        label = "%s: %d emoji families, %d existing %s famil%s, %d famil%s taken out" % (
            os.path.basename(path), emoji, symbols, SYMBOLS_FILE, "y" if symbols == 1 else "ies",
            dropped, "y" if dropped == 1 else "ies")
        if found:
            problems += 1
            print("  FAILED " + label)
            for problem in found:
                print("    " + problem)
        elif new == text:
            print("  already arranged " + label)
        elif args.dry_run:
            print("  would arrange " + label)
        else:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(new)
            print("  arranged " + label)
    print("arrange: %d problems" % problems)
    return 1 if problems else 0


# ---------------------------------------------------------------- command line

def parse_updated(values):
    updated = {}
    for value in values:
        name, _sep, target = value.partition("=")
        if not name or not target:
            raise ValueError("--updated takes NAME=FILE, got %r" % value)
        updated[name] = target
    return updated


def main():
    parser = argparse.ArgumentParser(prog="ios_rule.py", description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)

    def common(sub):
        sub.add_argument("ios_table")
        sub.add_argument("emoji_data")

    sets = commands.add_parser("sets", help="print the sets measured on iOS")
    common(sets)

    self_test = commands.add_parser("selftest", help="compare the font reader with fontTools")
    self_test.add_argument("font", nargs="+")

    check = commands.add_parser("check", help="compare the font lists with iOS")
    common(check)
    check.add_argument("font_list", nargs="+")
    check.add_argument("--font-dir", action="append", default=[], help="where the font files are; the first one that has a file wins")
    check.add_argument("--locale", action="append", default=[], help="the locale list of the text, as many as wanted (default: %s); each language alone is checked too" % ", ".join(DEFAULT_LOCALES))
    check.add_argument("--typeface", action="append", default=[], help="only these named typefaces")
    check.add_argument("--updated", action="append", default=[], help="NAME=FILE: a font downloaded under the PostScript name NAME")
    check.add_argument("--emoji", help="the iOS emoji font; checked to be the one the lists name")
    check.add_argument("--web", action="store_true", help="also follow what a web page gets")
    check.add_argument("--show", type=int, default=20, help="problem lines printed per kind (default 20)")

    fonts = commands.add_parser("fonts", help="build the font files of the module")
    fonts.add_argument("out_dir")
    common(fonts)
    fonts.add_argument("font_list", nargs="+")
    fonts.add_argument("--source", action="append", required=True, help="a directory with the original font files")
    fonts.add_argument("--emoji", required=True, help="the iOS emoji font")
    fonts.add_argument("--system", required=True, help="the Latin font of the module")
    fonts.add_argument("--keep", action="append", default=[], help="a file in the output directory that is not made by this tool")
    fonts.add_argument("--show", type=int, default=20)

    arrange_parser = commands.add_parser("arrange", help="move the emoji families to the front of the fallback section")
    arrange_parser.add_argument("--dry-run", action="store_true")
    arrange_parser.add_argument("--without", action="append", default=[],
                                help="a font file the rule leaves without characters: every family naming it is taken out")
    arrange_parser.add_argument("font_list", nargs="+")

    args = parser.parse_args()
    if args.command == "sets":
        ios_table = read_ios_table(args.ios_table)
        system, components, selector_text = sets_of(ios_table, ios_presentation.properties(args.emoji_data))
        for title, group in (("system text set (iOS draws the bare character as text)", system),
                             ("of which keycap components", components),
                             ("text selector text set (iOS draws text when U+FE0E follows)", selector_text)):
            print("%s: %d" % (title, len(group)))
            for start in range(0, len(group), 12):
                print("  " + " ".join("U+%04X" % code for code in sorted(group)[start:start + 12]))
        return 0
    if args.command == "selftest":
        return selftest(args.font)
    if args.command == "fonts":
        return build_fonts(args)
    if args.command == "arrange":
        return run_arrange(args)
    ios_table = read_ios_table(args.ios_table)
    emoji_data = ios_presentation.properties(args.emoji_data)
    emoji, presentation = emoji_data["Emoji"], emoji_data["Emoji_Presentation"]
    sets = sets_of(ios_table, emoji_data)
    ios_codes = set(read_font(args.emoji)[0]) if args.emoji else set()
    given = args.locale or DEFAULT_LOCALES
    # The locale list of the text, and then each of its languages alone, as an app or a text span
    # with one language would ask.
    locale_lists = [[Locale(tag) for tag in given]] + [[Locale(tag)] for tag in given]
    failures = 0
    for path in args.font_list:
        listing = FontList(path, args.font_dir, parse_updated(args.updated))
        print("== %s" % path)
        for line in listing.updates:
            print("  uses a downloaded font: " + line)
        for line in listing.missing:
            # Files the system image does not ship are skipped by the system, in the original
            # lists as in these; they are not a difference from iOS.
            print("  not on the phone, skipped by the system: " + line)
        problems = check_layout(listing, args.emoji, sets[0], emoji)
        problems += audit(listing, emoji, sets, args.show)
        native = check_native(listing, ios_table, emoji, sets, ios_codes, locale_lists, args.typeface, args.show)
        web = check_web(listing, ios_table, emoji, sets, ios_codes, presentation, ["zh-Hans", "zh-CN"], args.show) \
            if args.web and listing.name == "fonts.xml" else None
        for problem in problems[:args.show]:
            print("  " + problem)
        if len(problems) > args.show:
            print("  ... and %d more" % (len(problems) - args.show))
        print("  text of apps and the system: %d picks compared" % native.counts["picks compared"])
        native.dump()
        if web is not None:
            print("  web pages: %d picks compared" % web.counts["picks compared"])
            web.dump()
        count = len(problems) + native.failures((LACKS, STYLE_ACCEPTED)) \
            + (web.failures((WEB_ACCEPTED, LACKS)) if web is not None else 0)
        print("  %s" % ("differs from iOS in %d places" % count if count else "matches iOS"))
        failures += count
    print("check: %s" % ("differs from iOS in %d places" % failures if failures else "all lists match iOS"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
