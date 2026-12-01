#!/usr/bin/env python3
"""Write the sweep lists of the emoji contract test (test/EmojiRenderTest.java).

usage: emoji_sweep.py <iOS presentation table> <emoji-data.txt> <emoji font>
                      <emoji sweep out> <text sweep out>

The emoji sweep holds everything iOS draws as an emoji, one sample per line as hex code points:
every character written bare that iOS draws as an emoji, every character with VS15 and with VS16
that iOS draws as an emoji that way, and every sequence the emoji font draws as one glyph.
The text sweep holds the lines that start with their category: the 37 characters iOS draws with
its system font, bare and with VS15 (category W), and the characters it draws as a text symbol
behind VS15 (category Q).
Characters the emoji font lacks are left out. Where iOS 16.4 draws no text form at all and a
newer iOS draws an emoji, the emoji counts.
"""
import itertools
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))

from fontTools.ttLib import TTFont  # noqa: E402

import ios_presentation  # noqa: E402
import ios_rule  # noqa: E402
from ligature_sequences import ligature_sequences  # noqa: E402


def emoji_lines(table, emoji, codes, sequences):
    """Sweep lines for the emoji-capable characters of "codes": the table gives for each
    character (bare, with VS15, with VS16) what iOS draws."""
    lines = []
    for code in sorted(emoji & codes):
        bare, text, color = table.get(code, ("none", "none", "none"))
        if bare == "emoji":
            lines.append("%04X" % code)
        if text == "emoji" or (text == "none" and bare == "emoji"):
            lines.append("%04X FE0E" % code)
        if color == "emoji":
            lines.append("%04X FE0F" % code)
    return lines + list(sequences)


def text_lines(table):
    """Sweep lines for the text forms: "W <codes>" and "Q <codes>"."""
    system, _, selector_text = ios_rule.sets_of(table, {"Emoji_Component": set()})
    lines = ["W %04X" % code for code in sorted(system)]
    lines += ["W %04X FE0E" % code for code in sorted(system)]
    lines += ["Q %04X FE0E" % code for code in sorted(selector_text - system)]
    return lines


def font_codes(path):
    """Every code point the Unicode character tables of a font map."""
    font = TTFont(path, lazy=True)
    codes = set()
    for table in font["cmap"].tables:
        if table.isUnicode() and table.format != 14:
            codes.update(table.cmap)
    font.close()
    return codes


def main():
    args = sys.argv[1:]
    if len(args) != 5:
        print(__doc__)
        return 2
    table_path, data_path, font_path, emoji_out, text_out = args
    table = ios_rule.read_ios_table(table_path)
    emoji = ios_presentation.properties(data_path)["Emoji"]
    found, subtables = ligature_sequences(TTFont(font_path, lazy=True))
    sequences = sorted(" ".join("%04X" % code for code in sequence) for sequence in found)
    emoji_lines_out = emoji_lines(table, emoji, font_codes(font_path), sorted(sequences))
    with open(emoji_out, "w", encoding="ascii") as out:
        out.write("# Everything iOS draws as an emoji, as hex code points, one sample per line.\n")
        out.write("# %d lines: characters bare, with VS15 and with VS16, then %d sequences of %d ligature subtables.\n"
                  % (len(emoji_lines_out), len(sequences), subtables))
        out.writelines(line + "\n" for line in emoji_lines_out)
    text_lines_out = text_lines(table)
    with open(text_out, "w", encoding="ascii") as out:
        out.write("# The text forms, one sample per line: W = drawn with the system font, Q = a text symbol behind VS15.\n")
        out.writelines(line + "\n" for line in text_lines_out)
    bare = sum(1 for line in emoji_lines_out if " " not in line)
    print("emoji sweep: %d lines (%d characters bare, %d with VS15, %d with VS16, %d sequences); text sweep: %d lines"
          % (len(emoji_lines_out), bare,
             sum(1 for line in emoji_lines_out if line.endswith(" FE0E")),
             sum(1 for line in emoji_lines_out if line.endswith(" FE0F")),
             len(sequences), len(text_lines_out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
