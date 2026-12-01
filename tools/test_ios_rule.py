#!/usr/bin/env python3
"""Tests of tools/ios_rule.py: the font list part (arrange, verify_arranged) and the engine models.

Run with:  python3 -I tools/test_ios_rule.py
"""
import os
import re
import sys
import types
import unittest
import xml.etree.ElementTree as ET
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ios_rule  # noqa: E402

NAMED = ('  <family name="sans-serif">\n'
         '    <font weight="400" style="normal">Roboto-Regular.ttf</font>\n'
         '  </family>\n')
FALLBACK = ('  <family>\n'
            '    <font weight="400" style="normal">Roboto-Regular.ttf</font>\n'
            '  </family>\n')
CJK = ('  <family lang="zh-Hans">\n'
       '    <font weight="400" style="normal">NotoSansCJK-Regular.ttc</font>\n'
       '  </family>\n')
LEGACY = ('  <family lang="und-Zsye" ignore="true">\n'
          '    <font weight="400" style="normal">NotoColorEmojiLegacy.ttf</font>\n'
          '  </family>\n')
SYMBOLS = ('  <family lang="und-Zsym">\n'
           '    <font weight="400" style="normal">NotoSansSymbols-Regular-Subsetted2.ttf</font>\n'
           '  </family>\n')
# The emoji families as the phone ships them, and as arrange writes them: without the tag that
# asks for the emoji style. They keep the tag "und", which names no language, no script and no
# region: the text engine then scores them like a family without a tag, while the drawing library
# of the web engine still finds them when a page asks for emoji.
TAGGED = '<family lang="und-Zsye">'
NEUTRAL = '<family lang="und">'
EMOJI = ('  <family lang="und-Zsye">\n'
         '    <font weight="400" style="normal" postScriptName="AppleMFFMColorEmoji">NotoColorEmoji.ttf</font>\n'
         '  </family>\n')
FLAGS = ('  <family lang="und-Zsye">\n'
         '    <font weight="400" style="normal">NotoColorEmojiFlags.ttf</font>\n'
         '  </family>\n')
EMOJI_TAGGED, FLAGS_TAGGED = EMOJI, FLAGS
EMOJI, FLAGS = EMOJI.replace(TAGGED, NEUTRAL), FLAGS.replace(TAGGED, NEUTRAL)
ALIAS = '  <alias name="arial" to="sans-serif" />\n'
HEAD = '<?xml version="1.0" encoding="utf-8"?>\n<!-- a font list in the shape of the phone\'s -->\n<fontset>\n'
TAIL = '</fontset>\n'

# A list as the phone ships it: the emoji families among the fallback families.
LIST = HEAD + NAMED + FALLBACK + EMOJI_TAGGED + CJK + LEGACY + SYMBOLS + FLAGS_TAGGED + ALIAS + TAIL
# The same list after arrange: the system text family and the emoji families in front of the
# fallback section, the emoji font of the module first, and the emoji families on the tag "und".
ARRANGED = HEAD + NAMED + ios_rule.SYMBOLS_BLOCK + EMOJI + FLAGS + FALLBACK + CJK + LEGACY + SYMBOLS + ALIAS + TAIL


def files(text):
    """The font file of every family of a list in order; other elements by tag name."""
    out = []
    for tag, _attribs, children in ios_rule.elements(text):
        if tag == "family":
            out.append(re.search(rb">([^<]+)", children[0]).group(1).decode())
        else:
            out.append(tag)
    return out


class Arrange(unittest.TestCase):
    def setUp(self):
        self.before = LIST
        self.after = ios_rule.arrange(self.before, "list.xml")[0]

    def test_families_in_order_after_arranging(self):
        self.assertEqual(files(self.after), [
            "Roboto-Regular.ttf",                         # the named typeface
            "SFSymbols.ttf",                              # the system text characters
            "NotoColorEmoji.ttf",                         # the emoji font of the module
            "NotoColorEmojiFlags.ttf",                    # the other emoji family
            "Roboto-Regular.ttf",                         # from here the fallback section
            "NotoSansCJK-Regular.ttc",
            "NotoColorEmojiLegacy.ttf",                   # an ignored family stays where it is
            "NotoSansSymbols-Regular-Subsetted2.ttf",
            "alias"])

    def test_only_the_families_that_move_are_written_differently(self):
        # Moving blocks leaves every line as it was and adds the lines of the system text family,
        # except for the opening tag of the emoji families, which get the tag "und" in place of
        # their own: no other edit, no lost or doubled blank line.
        lines = Counter(self.before.split("\n"))
        lines["  " + TAGGED] -= 2
        lines["  " + NEUTRAL] += 2
        self.assertEqual(Counter(self.after.split("\n")),
                         lines + Counter(ios_rule.SYMBOLS_BLOCK.rstrip("\n").split("\n")))
        self.assertEqual(self.after.count("<family"), self.before.count("<family") + 1)

    def test_emoji_families_are_written_without_the_emoji_tag(self):
        self.assertEqual(self.after, ARRANGED)

    def test_an_emoji_family_keeps_none_of_its_language_tags(self):
        # The tag that asks for the emoji style goes, and so does every other language of the
        # family. A language would give the family the language score for requests in that
        # language, and it would draw characters that iOS draws with the system font: the emoji
        # font has the digits, as the bases of the keycaps.
        tagged = ('  <family lang="und-Zsye,ja">\n'
                  '    <font weight="400" style="normal">NotoColorEmojiFlags.ttf</font>\n'
                  '  </family>\n')
        before = LIST.replace(FLAGS_TAGGED, tagged)
        after = ios_rule.arrange(before, "list.xml")[0]
        self.assertEqual(after, ARRANGED)
        self.assertEqual(ios_rule.verify_arranged(before, after), [])

    def test_arranging_twice_changes_nothing(self):
        self.assertEqual(ios_rule.arrange(self.after, "list.xml")[0], self.after)

    def test_arranged_list_passes_the_check(self):
        self.assertEqual(ios_rule.verify_arranged(self.before, self.after), [])

    def test_checking_an_arranged_list_against_itself_passes(self):
        # The tool checks its result before it writes; a second run must be able to say that the
        # list is already arranged.
        self.assertEqual(ios_rule.verify_arranged(self.after, self.after), [])

    def test_families_with_a_font_that_has_no_characters_left_are_taken_out(self):
        # The text style family must lose every emoji-capable character; when nothing is left the
        # family leaves the list, so that the system never loads a font without characters.
        gone = {"NotoSansSymbols-Regular-Subsetted2.ttf"}
        after, emoji, symbols, dropped = ios_rule.arrange(self.before, "list.xml", without=gone)
        self.assertEqual(dropped, 1)
        self.assertEqual(files(after), [
            "Roboto-Regular.ttf", "SFSymbols.ttf", "NotoColorEmoji.ttf", "NotoColorEmojiFlags.ttf",
            "Roboto-Regular.ttf", "NotoSansCJK-Regular.ttc", "NotoColorEmojiLegacy.ttf", "alias"])
        self.assertEqual(ios_rule.verify_arranged(self.before, after, without=gone), [])
        # Arranging the result again, with or without the same file, changes nothing.
        self.assertEqual(ios_rule.arrange(after, "list.xml", without=gone)[:3], (after, 2, 1))
        self.assertEqual(ios_rule.arrange(after, "list.xml")[:3], (after, 2, 1))

    def test_every_family_listing_the_font_is_taken_out(self):
        # A font can be in more than one family; all of them go.
        second = ('  <family>\n'
                  '    <font weight="400" style="normal">NotoSansSymbols-Regular-Subsetted.ttf</font>\n'
                  '  </family>\n')
        before = HEAD + NAMED + FALLBACK + second + EMOJI + CJK + LEGACY + SYMBOLS + FLAGS + ALIAS + TAIL
        after = ios_rule.arrange(before, "list.xml", without={"Roboto-Regular.ttf"})[0]
        self.assertEqual(files(after), ["SFSymbols.ttf", "NotoColorEmoji.ttf", "NotoColorEmojiFlags.ttf",
                                        "NotoSansSymbols-Regular-Subsetted.ttf", "NotoSansCJK-Regular.ttc",
                                        "NotoColorEmojiLegacy.ttf", "NotoSansSymbols-Regular-Subsetted2.ttf",
                                        "alias"])
        self.assertEqual(ios_rule.verify_arranged(before, after, without={"Roboto-Regular.ttf"}), [])

    def test_an_emoji_family_is_never_taken_out(self):
        with self.assertRaises(ValueError):
            ios_rule.arrange(self.before, "list.xml", without={"NotoColorEmoji.ttf"})

    def test_family_list_files_are_refused(self):
        with self.assertRaises(ValueError):
            ios_rule.arrange(HEAD + "<family-list>\n" + EMOJI + "</family-list>\n" + TAIL, "list.xml")

    def test_lists_without_an_emoji_family_are_refused(self):
        with self.assertRaises(ValueError):
            ios_rule.arrange(HEAD + NAMED + FALLBACK + ALIAS + TAIL, "list.xml")


class VerifyFindsWrongLists(unittest.TestCase):
    """A list that differs from the arranged shape must never pass the check."""

    def check(self, text, before=LIST):
        return ios_rule.verify_arranged(before, text)

    def test_unarranged_list_is_reported(self):
        self.assertTrue(self.check(LIST))

    def test_list_without_the_system_text_family_is_reported(self):
        without = ARRANGED.replace(ios_rule.SYMBOLS_BLOCK, "")
        self.assertEqual(self.check(without),
                         ["expected exactly one new family with SFSymbols.ttf, found 0"])

    def test_two_system_text_families_are_reported(self):
        self.assertTrue(self.check(ARRANGED.replace(ios_rule.SYMBOLS_BLOCK, ios_rule.SYMBOLS_BLOCK * 2)))

    def test_changed_family_is_reported(self):
        self.assertIn("the other families of the list changed", self.check(ARRANGED.replace(CJK, CJK.replace('weight="400"', 'weight="500"'))))

    def test_dropped_family_is_reported(self):
        self.assertIn("the other families of the list changed", self.check(ARRANGED.replace(CJK, "")))

    def test_added_family_is_reported(self):
        self.assertIn("the other families of the list changed", self.check(ARRANGED.replace(ALIAS, FALLBACK + ALIAS)))

    def test_swapped_families_are_reported(self):
        self.assertIn("the order of the other families changed",
                      self.check(ARRANGED.replace(FALLBACK + CJK, CJK + FALLBACK)))

    def test_family_between_the_system_text_family_and_the_emoji_families_is_reported(self):
        text = ARRANGED.replace(ios_rule.SYMBOLS_BLOCK + EMOJI, ios_rule.SYMBOLS_BLOCK + CJK + EMOJI)
        self.assertIn("the family with SFSymbols.ttf is not followed by the emoji families alone", self.check(text))

    def test_emoji_family_behind_a_fallback_family_is_reported(self):
        text = ARRANGED.replace(FLAGS + FALLBACK, FALLBACK + FLAGS)
        self.assertIn("the family with SFSymbols.ttf is not followed by the emoji families alone", self.check(text))

    def test_emoji_families_behind_a_named_typeface_are_reported(self):
        text = HEAD + NAMED + ios_rule.SYMBOLS_BLOCK + EMOJI + FLAGS + NAMED + FALLBACK + CJK + LEGACY + SYMBOLS + ALIAS + TAIL
        self.assertIn("the emoji families are not in front of the fallback section", self.check(text))

    def test_family_with_a_font_that_has_no_characters_left_is_reported(self):
        gone = {"NotoSansSymbols-Regular-Subsetted2.ttf"}
        self.assertIn("a family with a font that has no characters left is still in the list",
                      ios_rule.verify_arranged(LIST, ARRANGED, without=gone))

    def test_taking_out_a_family_with_another_font_is_reported(self):
        gone = {"NotoSansSymbols-Regular-Subsetted2.ttf"}
        # Both the family that has to go and one that has to stay are missing.
        text = ARRANGED.replace(CJK, "").replace(SYMBOLS, "")
        self.assertIn("the other families of the list changed",
                      ios_rule.verify_arranged(LIST, text, without=gone))

    def test_other_emoji_font_first_is_reported(self):
        text = ARRANGED.replace(EMOJI + FLAGS, FLAGS + EMOJI)
        self.assertIn("the emoji family with the emoji font NotoColorEmoji.ttf does not come first", self.check(text))

    def test_emoji_family_that_still_asks_for_the_emoji_style_is_reported(self):
        # With the tag the text engine treats the family as its color emoji family, and that is
        # what the module's lists must avoid.
        text = ARRANGED.replace(EMOJI, EMOJI_TAGGED)
        self.assertIn("an emoji family still asks for the emoji style", self.check(text))
        self.assertTrue(self.check(ARRANGED.replace(FLAGS, FLAGS_TAGGED)))
        # A family that carries the tag in another form counts as asking too.
        asking = EMOJI.replace(NEUTRAL, '<family lang="en-u-em-emoji">')
        self.assertTrue(self.check(ARRANGED.replace(EMOJI, asking)))

    def test_emoji_family_with_another_language_tag_is_reported(self):
        # A language on an emoji family would let it take characters iOS draws with the system font.
        text = ARRANGED.replace(EMOJI, EMOJI.replace(NEUTRAL, '<family lang="ja">'))
        self.assertIn("an emoji family still carries a language tag (ja)", self.check(text))


class LanguageTags(unittest.TestCase):
    """The language tags as the text engine reads them."""

    def script(self, tag):
        return ios_rule.Locale(tag).script

    def test_chinese_gets_its_script_from_the_region(self):
        # ICU adds the likely script before the engine reads a tag; measured on the emulator: a
        # family tagged zh-Hans gets the full score for the requests of the first row, none for
        # those of the second.
        for tag in ("zh", "zh-CN", "zh-SG", "zh-Hans-CN", "zh-u-ca-chinese", "zh-CN-u-em-text"):
            self.assertEqual(self.script(tag), "Hans", tag)
        for tag in ("zh-TW", "zh-HK", "zh-MO", "zh-Hant", "zh-Hant-TW", "zh-Hant-HK"):
            self.assertEqual(self.script(tag), "Hant", tag)
        # A script that is written stays as it is.
        self.assertEqual(self.script("zh-Bopo-CN"), "Bopo")

    def test_japanese_korean_and_english_get_their_script(self):
        self.assertEqual(self.script("ja"), "Jpan")
        self.assertEqual(self.script("ja-JP"), "Jpan")
        self.assertEqual(self.script("ko"), "Kore")
        self.assertEqual(self.script("ko-KR"), "Kore")
        self.assertEqual(self.script("en-US"), "Latn")

    def test_the_script_gives_the_bits_the_engine_compares(self):
        self.assertEqual(ios_rule.Locale("zh-CN").bits, ios_rule.BITS["Hans"])
        self.assertEqual(ios_rule.Locale("ja").bits, ios_rule.BITS["Jpan"])
        self.assertEqual(ios_rule.Locale("ko-KR").bits, ios_rule.BITS["Kore"])
        self.assertEqual(ios_rule.Locale("en-US").bits, 0)

    def test_und_names_no_language_script_or_region(self):
        # Measured on the emulator: a family tagged "und" loses against a family with the language
        # of the request and against the font the text asked for; it wins only a request "und".
        for tag in ("zh-CN", "ja-JP", "en-US", "und-Zsye", "und-Zsym"):
            self.assertEqual(ios_rule.calc_score(ios_rule.Locale(tag), ["und"]), 0, tag)
        self.assertEqual(ios_rule.calc_score(ios_rule.Locale("und"), ["und"]), 3)


class Stub:
    """A family for the scoring tests: the characters it has, and nothing else.

    color is the flag the text engine reads from the family's language tag; emoji_font says that
    the family is one of the emoji fonts (it draws emoji with or without that flag)."""

    def __init__(self, codes=(), color=False, primary=False, langs=(), sequences=None,
                 emoji_font=None, files=()):
        self.codes, self.color, self.primary, self.langs = set(codes), color, primary, list(langs)
        self.sequences = sequences or {}
        self.emoji_font, self.files = (color if emoji_font is None else emoji_font), list(files)

    def covers(self, code, selector=0):
        if selector == 0:
            return code in self.codes
        entries = self.sequences.get(selector)
        return entries is not None and code in entries and (entries[code] is not None or code in self.codes)

    def system_only(self):
        return all(name in ios_rule.SYSTEM_FILES for name in self.files)


class StubData:
    """A font for the web search tests."""

    def __init__(self, name, codes, color=False):
        self.name, self.codes, self.color = name, set(codes), color

    def has(self, code, selector=0):
        return selector == 0 and code in self.codes


class TextEngineScoring(unittest.TestCase):
    """FontCollection::calcFamilyScore, as the text engine of Android 16 computes it."""

    def setUp(self):
        self.emoji = Stub({0x203C, 0x2764}, color=True, langs=["und-Zsye"])
        self.text = Stub({0x203C, 0x2764})
        self.japanese = Stub({0x2764}, langs=["ja"])
        self.hans = Stub({0x2764}, langs=["zh-Hans"])
        self.primary = Stub({0x2764}, primary=True)
        self.mapped = Stub({0x2764}, sequences={0xFE0E: {0x2764: 1201}, 0xFE0F: {0x2764: 1201}})
        self.mapping_alone = Stub(sequences={0xFE0E: {0x2764: 1201}})
        self.plain = [ios_rule.Locale("zh-CN")]

    def score(self, family, code, selector=0, requested=None):
        return ios_rule.family_score(family, code, selector, requested or self.plain)

    def test_bare_character_scores_alike_in_emoji_and_text_families(self):
        # The locale list does not ask for an emoji style, so neither kind gets an extra score.
        self.assertEqual(self.score(self.emoji, 0x203C), 1 << 29 | 1)
        self.assertEqual(self.score(self.emoji, 0x203C), self.score(self.text, 0x203C))

    def test_bare_character_with_the_emoji_style_of_the_list(self):
        asking = [ios_rule.Locale("zh-CN-u-em-emoji")]
        # The emoji family also gets the locale score of the matching emoji subtag (2).
        self.assertEqual(self.score(self.emoji, 0x203C, 0, asking), 2 << 29 | 2 << 1 | 1)
        self.assertEqual(self.score(self.text, 0x203C, 0, asking), 1 << 29 | 1)
        self.assertIs(ios_rule.pick([self.text, self.emoji], 0x203C, 0, asking), self.emoji)

    def test_bare_character_with_the_text_style_of_the_list(self):
        asking = [ios_rule.Locale("zh-CN"), ios_rule.Locale("en-US-u-em-text")]
        self.assertEqual(self.score(self.text, 0x203C, 0, asking), 2 << 29 | 1)
        self.assertEqual(self.score(self.emoji, 0x203C, 0, asking), 1 << 29 | 1)
        self.assertIs(ios_rule.pick([self.emoji, self.text], 0x203C, 0, asking), self.text)

    def test_first_family_wins_a_tie(self):
        self.assertIs(ios_rule.pick([self.emoji, self.text], 0x203C, 0, self.plain), self.emoji)
        self.assertIs(ios_rule.pick([self.text, self.emoji], 0x203C, 0, self.plain), self.text)

    def test_a_family_with_the_language_of_the_request_wins_over_the_emoji_family(self):
        # The engine adds the script to every tag, so a request "zh-CN" is one for Simplified
        # Chinese and a family tagged zh-Hans gets the full score. Measured on the emulator.
        self.assertGreater(self.score(self.hans, 0x2764), self.score(self.emoji, 0x2764))
        self.assertIs(ios_rule.pick([self.emoji, self.hans], 0x2764, 0, self.plain), self.hans)
        self.assertGreater(self.score(self.japanese, 0x2764, 0, [ios_rule.Locale("ja-JP")]),
                           self.score(self.emoji, 0x2764, 0, [ios_rule.Locale("ja-JP")]))

    def test_a_family_of_another_language_scores_nothing(self):
        # Japanese does not match a Chinese request: the scripts differ and their script bits do
        # not include each other. Traditional Chinese does not match Simplified Chinese either.
        # Measured on the emulator: with no Simplified Chinese family in the list, the font the
        # text asked for draws the character.
        self.assertEqual(self.score(self.japanese, 0x2764), self.score(self.emoji, 0x2764))
        self.assertIs(ios_rule.pick([self.emoji, self.japanese], 0x2764, 0, self.plain), self.emoji)
        traditional = [ios_rule.Locale("zh-TW")]
        self.assertEqual(self.score(self.hans, 0x2764, 0, traditional), self.score(self.emoji, 0x2764, 0, traditional))

    def test_the_font_the_text_asked_for_always_wins_what_it_has(self):
        self.assertEqual(self.score(self.primary, 0x2764), ios_rule.FIRST_FONT_SCORE)
        self.assertIs(ios_rule.pick([self.primary, self.emoji], 0x2764, 0, self.plain), self.primary)
        # Also for a sequence when the font maps it.
        mapped = Stub({0x2764}, primary=True, sequences={0xFE0E: {0x2764: 1201}})
        self.assertEqual(self.score(mapped, 0x2764, 0xFE0E), ios_rule.FIRST_FONT_SCORE)

    def test_emoji_selector(self):
        self.assertEqual(self.score(self.emoji, 0x2764, 0xFE0F), 2 << 29 | 1)
        self.assertEqual(self.score(self.text, 0x2764, 0xFE0F), 1 << 29 | 1)
        self.assertIs(ios_rule.pick([self.text, self.emoji], 0x2764, 0xFE0F, self.plain), self.emoji)

    def test_text_selector(self):
        self.assertEqual(self.score(self.text, 0x2764, 0xFE0E), 2 << 29 | 1)
        self.assertEqual(self.score(self.emoji, 0x2764, 0xFE0E), 1 << 29 | 1)
        self.assertIs(ios_rule.pick([self.emoji, self.text], 0x2764, 0xFE0E, self.plain), self.text)

    def test_a_mapped_sequence_outranks_everything_but_the_font_asked_for(self):
        self.assertEqual(self.score(self.mapped, 0x2764, 0xFE0E), 3 << 29 | 1)
        self.assertEqual(self.score(self.mapped, 0x2764, 0xFE0F), 3 << 29 | 1)
        self.assertIs(ios_rule.pick([self.text, self.mapped], 0x2764, 0xFE0E, self.plain), self.mapped)

    def test_a_family_that_maps_the_sequence_without_having_the_character(self):
        # Only the sequence reaches it; the bare character does not.
        self.assertEqual(self.score(self.mapping_alone, 0x2764), 0)
        self.assertEqual(self.score(self.mapping_alone, 0x2764, 0xFE0E), 3 << 29 | 1)
        self.assertIs(ios_rule.pick([self.emoji, self.mapping_alone], 0x2764, 0, self.plain), self.emoji)
        self.assertIs(ios_rule.pick([self.emoji, self.mapping_alone], 0x2764, 0xFE0E, self.plain), self.mapping_alone)

    def test_a_family_without_the_character_scores_nothing(self):
        self.assertEqual(self.score(self.japanese, 0x203C), 0)
        self.assertEqual(self.score(self.japanese, 0x203C, 0xFE0F), 0)
        self.assertIsNone(ios_rule.pick([self.japanese], 0x203C, 0, self.plain))

    def test_text_style_request_on_fonts_that_reach_the_character_through_the_selector_alone(self):
        # The way the module keeps its plain fallback fonts. A request for the text style still
        # shows the emoji for the bare character, as iOS does, and the text glyph for the sequence.
        asking = [ios_rule.Locale("zh-CN-u-em-text")]
        self.assertIs(ios_rule.pick([self.emoji, self.mapping_alone], 0x2764, 0, asking), self.emoji)
        self.assertIs(ios_rule.pick([self.emoji, self.mapping_alone], 0x2764, 0xFE0E, asking), self.mapping_alone)
        # With the bare character still in the text font the same request would show the text glyph.
        self.assertIs(ios_rule.pick([self.emoji, self.text], 0x2764, 0, asking), self.text)

    def test_a_family_with_a_language_wins_the_text_selector_over_the_font_the_text_asked_for(self):
        # The engine gives the own font of a typeface the right of way only for a sequence it
        # maps. The system font maps neither selector, so for "character + text selector" a family
        # with a matching language that still has the character comes out before it. That is why
        # a fallback family with a language must lose the keycap components too.
        asked = Stub({0x23}, primary=True)
        hans = Stub({0x23}, langs=["zh-Hans"])
        asking = [ios_rule.Locale("zh-CN")]
        self.assertIs(ios_rule.pick([asked, hans], 0x23, 0, asking), asked)
        self.assertIs(ios_rule.pick([asked, hans], 0x23, 0xFE0E, asking), hans)
        # Without the character in that family the own font draws it, as on iOS.
        self.assertIs(ios_rule.pick([asked, Stub({0x4E2D}, langs=["zh-Hans"])], 0x23, 0xFE0E, asking), asked)

    def test_an_emoji_font_family_without_the_tag_draws_like_any_other_family(self):
        # The emoji families of the module carry the tag "und", so the engine gives them no extra
        # score: an app asking for the emoji style gets the first family in the list.
        untagged = Stub({0x23}, emoji_font=True, langs=["und"], files=["NotoColorEmoji.ttf"])
        symbols = Stub({0x23}, files=["SFSymbols.ttf"])
        asking = [ios_rule.Locale("en-US-u-em-emoji")]
        self.assertFalse(untagged.color)
        self.assertIs(ios_rule.pick([symbols, untagged], 0x23, 0, asking), symbols)
        self.assertIs(ios_rule.pick([untagged, symbols], 0x23, 0, asking), untagged)
        # "Character + emoji selector" reaches the emoji font through the table that maps the
        # selector, which the iOS emoji font has for every character it draws.
        mapped = Stub({0x23}, emoji_font=True, langs=["und"], sequences={0xFE0F: {0x23: None}})
        self.assertIs(ios_rule.pick([symbols, mapped], 0x23, 0xFE0F, asking), mapped)
        # The tag "und" matches no language. A family with the language of the request comes before
        # the font the text asked for when the text selector follows the character; this one does not.
        asked = Stub({0x23}, primary=True)
        self.assertIs(ios_rule.pick([asked, untagged], 0x23, 0xFE0E, [ios_rule.Locale("en-US")]), asked)
        # For comparison, a family tagged with the language of the request does come before it.
        english = Stub({0x23}, langs=["en"])
        self.assertIs(ios_rule.pick([asked, english], 0x23, 0xFE0E, [ios_rule.Locale("en-US")]), english)


class Judge(unittest.TestCase):
    """The comparison of one pick with what iOS shows."""

    def setUp(self):
        self.sets = ({0x23, 0x30, 0x2708}, {0x23, 0x30}, {0x2764})

    def test_keycap_component_with_the_text_selector_from_a_font_with_a_language(self):
        # iOS draws the digit with its system font. The emulator drew it from PingFang because the
        # model let any text font draw a keycap component.
        hans = Stub({0x23}, langs=["zh-Hans"], files=["PF-VF-SC.ttf"])
        self.assertEqual(ios_rule.judge(0x23, "text", hans, self.sets),
                         "iOS shows the system font, the phone draws text from PF-VF-SC.ttf")
        # The font the text asked for draws what it has, and the system font is right.
        self.assertIsNone(ios_rule.judge(0x23, "text", Stub({0x23}, primary=True, files=["Roboto-Regular.ttf"]),
                                         self.sets, own_font=True))
        self.assertIsNone(ios_rule.judge(0x23, "text", Stub({0x23}, files=["SFSymbols.ttf"]), self.sets))

    def test_emoji_font_family_without_the_tag_is_reported_as_drawing_emoji(self):
        untagged = Stub({0x23}, emoji_font=True, langs=["und"], files=["NotoColorEmoji.ttf"])
        self.assertEqual(ios_rule.judge(0x23, "text", untagged, self.sets),
                         "iOS shows a text glyph, the phone draws emoji from NotoColorEmoji.ttf")
        self.assertEqual(ios_rule.judge(0x2764, "none", untagged, self.sets),
                         "iOS shows nothing, the phone draws emoji from NotoColorEmoji.ttf")
        self.assertIsNone(ios_rule.judge(0x2764, "emoji", untagged, self.sets))


class Roles(unittest.TestCase):
    """How a family of a font list gets its role, with and without the emoji language tag."""

    def family(self, xml):
        return ios_rule.ListFamily(ET.fromstring(xml), 0)

    def test_emoji_family_with_the_tag(self):
        self.assertEqual(self.family(EMOJI_TAGGED).role, ios_rule.EMOJI)
        self.assertEqual(self.family(FLAGS_TAGGED).role, ios_rule.EMOJI)

    def test_emoji_family_written_with_the_neutral_tag(self):
        self.assertEqual(self.family(EMOJI).role, ios_rule.EMOJI)
        self.assertEqual(self.family(FLAGS).role, ios_rule.EMOJI)

    def test_emoji_family_written_without_any_tag(self):
        self.assertEqual(self.family(EMOJI.replace(NEUTRAL, "<family>")).role, ios_rule.EMOJI)

    def test_the_neutral_tag_names_no_emoji_style(self):
        # "und" alone makes the engine neither give the family the color emoji flag nor the score
        # of a language.
        self.assertEqual(self.family(EMOJI).langs, ["und"])
        self.assertEqual(ios_rule.emoji_style(["und"]), "empty")
        self.assertEqual(ios_rule.role_of(self.family('<family lang="und"><font>NotoSansCJK-Regular.ttc</font></family>')),
                         ios_rule.LOCALE)

    def test_a_named_typeface_with_an_emoji_font_is_not_an_emoji_family(self):
        self.assertEqual(self.family(EMOJI.replace(NEUTRAL, '<family name="emoji">')).role, ios_rule.PRIMARY)

    def test_a_family_mixing_emoji_and_text_fonts_is_not_an_emoji_family(self):
        # It is a family with a language tag, or a plain one: both must lose every emoji-capable
        # character, and the audit reports the emoji font in it.
        mixed = EMOJI.replace("</font>\n", '</font>\n    <font weight="400" style="normal">Roboto-Regular.ttf</font>\n')
        self.assertEqual(self.family(mixed).role, ios_rule.LOCALE)
        self.assertEqual(self.family(mixed.replace(NEUTRAL, "<family>")).role, ios_rule.FALLBACK)

    def test_an_ignored_legacy_family_keeps_its_tag_and_its_role(self):
        legacy = self.family(LEGACY)
        self.assertEqual((legacy.role, legacy.ignore), (ios_rule.EMOJI, True))


class StyleRequest(unittest.TestCase):
    """What stays different from iOS when an app itself asks for the emoji style."""

    def setUp(self):
        self.emoji = Stub({0x23}, color=True, langs=["und-Zsye"])
        self.symbols = Stub({0x23})
        self.asking = [ios_rule.Locale("en-US-u-em-emoji")]
        self.plain = [ios_rule.Locale("en-US")]

    def test_emoji_font_for_a_character_ios_draws_as_text_is_accepted(self):
        # The text engine gives the emoji font every character it has once an app asks for the
        # emoji style, except the characters in the typeface's own font. iOS has no such request.
        self.assertTrue(ios_rule.style_exception("text", self.emoji, self.asking))

    def test_without_the_request_it_is_a_difference(self):
        self.assertFalse(ios_rule.style_exception("text", self.emoji, self.plain))

    def test_a_text_font_is_never_accepted(self):
        self.assertFalse(ios_rule.style_exception("emoji", self.symbols, self.asking))

    def test_emoji_the_app_asked_for_is_not_a_difference_at_all(self):
        self.assertFalse(ios_rule.style_exception("emoji", self.emoji, self.asking))


class FontRule(unittest.TestCase):
    """What a font file may keep, by the role its family has in the font list."""

    def setUp(self):
        # A system text set of four characters, two of them keycap components, and five characters
        # iOS draws as text with the text selector.
        self.sets = ({0x23, 0x30, 0x2708, 0x203C}, {0x23, 0x30}, {0x23, 0x30, 0x2708, 0x203C, 0x2764})

    def test_emoji_font_keeps_everything(self):
        self.assertEqual(ios_rule.allowed(ios_rule.EMOJI, self.sets), (None, set()))

    def test_text_style_font_loses_every_emoji_capable_character(self):
        self.assertEqual(ios_rule.allowed(ios_rule.TEXT_STYLE, self.sets), (set(), set()))

    def test_main_font_of_a_typeface_keeps_the_system_text_characters(self):
        self.assertEqual(ios_rule.allowed(ios_rule.PRIMARY, self.sets), ({0x23, 0x30, 0x2708, 0x203C}, set()))

    def test_fallback_font_with_a_language_loses_the_keycap_components_too(self):
        # For "character + text selector" the engine brings such a family before the typeface's
        # own font when it still has the character, and iOS draws the character with its system
        # font. So it loses every emoji-capable character, like the text style family.
        self.assertEqual(ios_rule.allowed(ios_rule.LOCALE, self.sets), (set(), set()))

    def test_plain_fallback_font_keeps_no_bare_character_that_ios_draws_as_emoji(self):
        # A bare character iOS draws as emoji must not be in any text font: a request for the text
        # style would bring it out of a text font before the emoji font. The system text characters
        # stay, as in a main font; among fallback families without a language the first one with the
        # character wins, and that is the family with the system text characters.
        bare, _selector = ios_rule.allowed(ios_rule.FALLBACK, self.sets)
        self.assertEqual(bare, {0x23, 0x30, 0x2708, 0x203C})

    def test_plain_fallback_font_keeps_the_text_selector_entries_outside_the_system_text_set(self):
        # The characters iOS draws as text with the text selector stay reachable through it, except
        # the system text characters: the system font draws those, with and without the selector.
        _bare, selector = ios_rule.allowed(ios_rule.FALLBACK, self.sets)
        self.assertEqual(selector, {0x2764})


class DrawingLibrarySearch(unittest.TestCase):
    """SkFontMgr_Android::onMatchFamilyStyleCharacter, the search the web engine relies on."""

    def family(self, name, codes, langs=(), variant=None, color=False):
        return ios_rule.WebFamily("", None, list(langs), variant, [(StubData(name, codes, color), None)])

    def test_family_without_variant_serves_the_elegant_and_the_compact_request(self):
        # A family without a variant attribute is both elegant and compact, so it is found in the
        # elegant round already: with its language tag, before a parent tag reaches other fonts.
        web = object.__new__(ios_rule.WebList)
        web.named, web.fallbacks = {}, [
            self.family("NotoSansDevanagari-VF.ttf", {0x23}, ["und-Deva"], "elegant"),
            self.family("NotoColorEmoji.ttf", {0x23}, ["und-Zsye"], None, color=True)]
        found = web.skia_match(None, 0x23, ["und-Zsye"])
        self.assertEqual(found.files, ["NotoColorEmoji.ttf"])
        web.fallbacks.reverse()
        self.assertEqual(web.skia_match(None, 0x23, ["und-Zsye"]).files, ["NotoColorEmoji.ttf"])

    def test_family_with_a_variant_serves_its_own_request_only(self):
        web = object.__new__(ios_rule.WebList)
        web.named, web.fallbacks = {}, [
            self.family("NotoSansDevanagari-VF.ttf", {0x915}, ["und-Deva"], "elegant"),
            self.family("NotoSansDevanagariUI-VF.ttf", {0x915}, ["und-Deva"], "compact")]
        self.assertEqual(web.skia_find(None, 0x915, "und-Deva", True).files, ["NotoSansDevanagari-VF.ttf"])
        self.assertEqual(web.skia_find(None, 0x915, "und-Deva", False).files, ["NotoSansDevanagariUI-VF.ttf"])

    def test_the_search_order_of_the_families(self):
        web = object.__new__(ios_rule.WebList)
        plain = self.family("SFSymbols.ttf", {0x23})
        emoji = self.family("NotoColorEmoji.ttf", {0x23}, ["und-Zsye"], None, color=True)
        web.named = {"sans-serif": [self.family("SysFont-Regular.ttf", {0x41})]}
        web.fallbacks = [plain, emoji]
        # No family named for the request has the character, the emoji tag selects the emoji family.
        self.assertEqual(web.skia_match("sans-serif", 0x23, ["und-Zsye"]).files, ["NotoColorEmoji.ttf"])
        # Without a matching tag the first family with the character is taken.
        self.assertEqual(web.skia_match("sans-serif", 0x23, ["zh-Hans"]).files, ["SFSymbols.ttf"])


class RuleReadBack(unittest.TestCase):
    """The audit reads the rule back from font files. It uses the font files of the module."""

    def setUp(self):
        fonts = os.path.join(HERE, "..", "module", "system", "fonts")
        downloads = os.path.join(HERE, "..", "build", "downloads")
        table = os.path.join(HERE, "..", "test", "fixtures", "ios-16.4-presentation.txt")
        data = os.path.join(downloads, "ucd", "emoji-data.txt")
        if not all(os.path.exists(path) for path in (os.path.join(fonts, "Symbola.ttf"), data, table)):
            self.skipTest("the module's font files and the downloaded Unicode data are not here")
        self.emoji_data = ios_rule.ios_presentation.properties(data)
        self.sets = ios_rule.sets_of(ios_rule.read_ios_table(table), self.emoji_data)
        self.fonts = fonts

    def listing(self, *families):
        listing = types.SimpleNamespace(name="test", named={}, ignored=[])
        listing.fallbacks = list(families)
        return listing

    def family(self, role, file):
        return types.SimpleNamespace(role=role, ignore=False, entries=[(None, os.path.join(self.fonts, file), None)])

    def audit(self, listing):
        return ios_rule.audit(listing, self.emoji_data["Emoji"],
                              ios_rule.sets_of(ios_rule.read_ios_table(
                                  os.path.join(HERE, "..", "test", "fixtures", "ios-16.4-presentation.txt")), self.emoji_data), 10)

    def test_symbol_font_in_a_plain_fallback_family_follows_the_rule(self):
        # It keeps the characters iOS draws as text with the text selector, and the three signs the
        # text engine would keep in the font of the text before them only through that selector.
        self.assertEqual(self.audit(self.listing(self.family(ios_rule.FALLBACK, "Symbola.ttf"),
                                                 self.family(ios_rule.FALLBACK, "NotoSansSymbols-Regular-Subsetted.ttf"))), [])

    def test_symbol_font_in_a_family_with_a_language_breaks_the_rule(self):
        self.assertTrue(self.audit(self.listing(self.family(ios_rule.LOCALE, "Symbola.ttf"))))

    def test_emoji_font_in_a_text_family_breaks_the_rule(self):
        self.assertTrue(self.audit(self.listing(self.family(ios_rule.FALLBACK, "NotoColorEmoji.ttf"))))

    def test_no_font_but_the_emoji_font_keeps_a_bare_character_that_ios_draws_as_emoji(self):
        system = self.sets[0]
        for name in sorted(os.listdir(self.fonts)):
            if name == ios_rule.EMOJI_FILE:
                continue
            codes, _sequences, _color = ios_rule.read_font(os.path.join(self.fonts, name))
            self.assertEqual(set(codes) & self.emoji_data["Emoji"] - system, set(), name)

    def test_symbol_fonts_reach_through_the_text_selector_what_they_had_of_the_text_selector_set(self):
        # The characters iOS draws as text with the text selector, outside the system text set, that
        # the original font had: each stays reachable through "character + U+FE0E" alone.
        wanted = self.sets[2] - self.sets[0]
        for name, original in (("Symbola.ttf", os.path.join(HERE, "..", "build", "backup", "module-1.1.0",
                                                            "system", "fonts", "Symbola.ttf")),
                               ("NotoSansSymbols-Regular-Subsetted.ttf",
                                os.path.join(HERE, "..", "build", "downloads", "phone-fonts", "system-fonts",
                                             "NotoSansSymbols-Regular-Subsetted.ttf"))):
            if not os.path.exists(original):
                self.skipTest("%s, the original font, is not here" % original)
            had = set(ios_rule.read_font(original)[0])
            codes, sequences, _color = ios_rule.read_font(os.path.join(self.fonts, name))
            self.assertEqual(set(sequences.get(ios_rule.VS15, {})), wanted & had, name)
            self.assertFalse(set(codes) & wanted & had, name)

    def test_font_that_is_a_main_font_and_a_fallback_keeps_the_main_font_rule(self):
        # Roboto is the main font of typefaces and the font of a plain fallback family. Its file
        # keeps the system text characters, as a main font does, and gets no text selector entries:
        # the text engine gives the own font of a typeface the right of way for a sequence it maps.
        original = os.path.join(HERE, "..", "build", "downloads", "phone-fonts", "system-fonts", "Roboto-Regular.ttf")
        if not os.path.exists(original):
            self.skipTest("%s, the original font, is not here" % original)
        codes, sequences, _color = ios_rule.read_font(os.path.join(self.fonts, "Roboto-Regular.ttf"))
        self.assertEqual(set(codes), set(ios_rule.read_font(original)[0]) - (self.emoji_data["Emoji"] - self.sets[0]))
        self.assertFalse(sequences.get(ios_rule.VS15))
        self.assertEqual(self.audit(self.listing(self.family(ios_rule.PRIMARY, "Roboto-Regular.ttf"),
                                                 self.family(ios_rule.FALLBACK, "Roboto-Regular.ttf"),
                                                 self.family(ios_rule.FALLBACK, "SFSymbols.ttf"))), [])


if __name__ == "__main__":
    unittest.main()
