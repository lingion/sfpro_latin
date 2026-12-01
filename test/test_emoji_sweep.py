#!/usr/bin/env python3
"""Tests for test/emoji_sweep.py, the writer of the emoji contract test's sweep lists.

Run from anywhere: /usr/local/bin/python3 -I test/test_emoji_sweep.py
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, HERE)

import emoji_sweep  # noqa: E402
import ios_presentation  # noqa: E402
import ios_rule  # noqa: E402

TABLE = os.path.join(ROOT, "test", "fixtures", "ios-16.4-presentation.txt")
DATA = os.path.join(ROOT, "build", "downloads", "ucd", "emoji-data.txt")
FONT = os.path.join(ROOT, "module", "system", "fonts", "NotoColorEmoji.ttf")

# bare, with the text selector, with the emoji selector
IOS = {"#": (0x23, ("text", "text", "emoji")),          # a system text character (keycap component)
       "sun": (0x2603, ("emoji", "text", "emoji")),      # text only behind the text selector
       "heart": (0x2764, ("emoji", "text", "emoji")),
       "plane": (0x2708, ("text", "text", "emoji")),     # a system text character
       "new": (0x1FAE9, ("emoji", "none", "emoji")),     # iOS 16.4 has no text form at all
       "gone": (0x1FAFA, ("none", "none", "none"))}      # iOS 16.4 has no glyph at all


class EmojiLines(unittest.TestCase):
    def setUp(self):
        self.table = {code: forms for code, forms in IOS.values()}
        self.emoji = set(self.table)
        # The emoji font of the module has everything but the last one.
        self.codes = {code for name, (code, _) in IOS.items() if name != "gone"}

    def lines(self):
        return emoji_sweep.emoji_lines(self.table, self.emoji, self.codes, ["1F1E8 1F1F3"])

    def test_a_character_ios_draws_as_an_emoji_is_swept_bare(self):
        self.assertIn("2603", self.lines())
        self.assertIn("1FAE9", self.lines())

    def test_everything_the_emoji_font_has_is_swept_with_the_emoji_selector(self):
        with_vs16 = {line.split()[0] for line in self.lines() if line.endswith(" FE0F")}
        self.assertEqual(with_vs16, {"0023", "2603", "2764", "2708", "1FAE9"})

    def test_the_text_selector_is_swept_only_where_ios_still_draws_an_emoji(self):
        with_vs15 = {line.split()[0] for line in self.lines() if line.endswith(" FE0E")}
        self.assertEqual(with_vs15, {"1FAE9"})

    def test_a_system_text_character_is_not_swept_bare(self):
        bare = {line for line in self.lines() if " " not in line}
        self.assertEqual(bare, {"2603", "2764", "1FAE9"})

    def test_sequences_are_swept_as_they_are(self):
        self.assertIn("1F1E8 1F1F3", self.lines())

    def test_a_character_the_emoji_font_lacks_is_left_out(self):
        self.assertNotIn("1FAFA", self.lines())

    def test_lines_are_sorted_by_character_with_the_sequences_at_the_end(self):
        self.assertEqual(["0023 FE0F", "2603", "2603 FE0F", "2708 FE0F", "2764", "2764 FE0F",
                          "1FAE9", "1FAE9 FE0E", "1FAE9 FE0F", "1F1E8 1F1F3"], self.lines())


class TextLines(unittest.TestCase):
    def test_the_system_text_characters_come_bare_and_with_the_text_selector(self):
        lines = emoji_sweep.text_lines({code: forms for code, forms in IOS.values()})
        self.assertEqual([line for line in lines if line.startswith("W ") and line.endswith(" FE0E")],
                         ["W 0023 FE0E", "W 2708 FE0E"])
        self.assertEqual([line for line in lines if line.startswith("W ") and not line.endswith(" FE0E")],
                         ["W 0023", "W 2708"])

    def test_the_text_symbols_come_once_behind_the_text_selector(self):
        lines = emoji_sweep.text_lines({code: forms for code, forms in IOS.values()})
        self.assertEqual([line for line in lines if line.startswith("Q ")], ["Q 2603 FE0E", "Q 2764 FE0E"])

    def test_a_character_without_a_text_form_is_not_listed(self):
        lines = emoji_sweep.text_lines({code: forms for code, forms in IOS.values()})
        self.assertEqual(6, len(lines))


@unittest.skipUnless(os.path.exists(TABLE) and os.path.exists(DATA) and os.path.exists(FONT),
                     "the measured iOS table, the Unicode emoji data or the module's emoji font is missing")
class MeasuredTable(unittest.TestCase):
    def setUp(self):
        self.table = ios_rule.read_ios_table(TABLE)
        self.emoji = ios_presentation.properties(DATA)["Emoji"]
        self.codes = emoji_sweep.font_codes(FONT)

    def test_the_text_sweep_holds_the_37_system_characters_twice_and_the_151_text_symbols_once(self):
        lines = emoji_sweep.text_lines(self.table)
        bare = [line for line in lines if line.startswith("W ") and not line.endswith(" FE0E")]
        with_selector = [line for line in lines if line.endswith(" FE0E") and line.startswith("W ")]
        text = [line for line in lines if line.startswith("Q ")]
        self.assertEqual((37, 37, 151), (len(bare), len(with_selector), len(text)))
        system, _, _ = ios_rule.sets_of(self.table, {"Emoji_Component": set()})
        self.assertEqual(system, {int(line.split()[1], 16) for line in bare})
        self.assertFalse({int(line.split()[1], 16) for line in text} & system)

    def test_the_emoji_sweep_starts_each_line_with_a_character_of_the_emoji_font(self):
        lines = emoji_sweep.emoji_lines(self.table, self.emoji, self.codes, [])
        self.assertEqual(1501, len(self.codes))
        for line in lines:
            first = int(line.split()[0], 16)
            self.assertIn(first, self.codes)
            self.assertIn(first, self.emoji)

    def test_bare_lines_are_the_characters_ios_draws_as_an_emoji_when_they_are_bare(self):
        lines = emoji_sweep.emoji_lines(self.table, self.emoji, self.codes, [])
        bare = {int(line, 16) for line in lines if " " not in line}
        self.assertEqual({code for code in self.codes if self.table.get(code, ("none",) * 3)[0] == "emoji"}, bare)


if __name__ == "__main__":
    sys.exit(unittest.main())
