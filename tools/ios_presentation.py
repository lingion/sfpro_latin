#!/usr/bin/env python3
"""How iOS presents every emoji-capable character: the list to probe and the table made from it.

usage:
  ios_presentation.py strings <emoji-data.txt> <output list>
  ios_presentation.py table <emoji-data.txt> <probe output> <output table>

"strings" writes the strings the probe lays out: every character with the Emoji property,
bare, with VS15 (text presentation requested) and with VS16 (emoji presentation requested),
and a few multi-character emoji sequences.

"table" reads what Apple's text engine answered for each string (the output of
tools/probe/ctprobe.m run on iOS, the "engine-default" column) and writes one line per
character:
    <code point> <default presentation property> bare=<result> vs15=<result> vs16=<result>
A result is "emoji" when the emoji font supplied the glyph, "text:<PostScript name>" when
another font supplied a glyph, and "none" when nothing was drawn. The default presentation
property is "emoji" for characters with Emoji_Presentation, "component" for emoji components
(digits, skin tones, regional indicators and the like) and "text" for the rest.
"""
import re
import sys
from collections import Counter

VS15, VS16 = 0xFE0E, 0xFE0F
SEQUENCES = [
    "23 FE0F 20E3", "31 FE0F 20E3", "2A FE0F 20E3", "23 20E3",
    "1F468 200D 1F469 200D 1F467", "1F44D 1F3FD", "1F9D1 1F3FB 200D 1F91D 200D 1F9D1 1F3FF",
    "1F1E8 1F1F3", "1F1E8", "1F3F3 FE0F 200D 1F308", "2764 FE0F 200D 1F525",
    "00A9 FE0F", "00A9 FE0E", "2764 FE0F", "2764 FE0E", "1F600 FE0E", "26A1 FE0E", "2795 FE0E",
    "2B06 FE0E", "1F21A FE0E",
]


def properties(path):
    """The Emoji, Emoji_Presentation and Emoji_Component sets of a Unicode emoji-data file."""
    found = {"Emoji": set(), "Emoji_Presentation": set(), "Emoji_Component": set()}
    for line in open(path, encoding="utf-8"):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = [part.strip() for part in line.split(";")]
        if len(parts) < 2 or parts[1] not in found:
            continue
        if ".." in parts[0]:
            first, last = parts[0].split("..")
            found[parts[1]].update(range(int(first, 16), int(last, 16) + 1))
        else:
            found[parts[1]].add(int(parts[0], 16))
    return found


def write_strings(emoji_data, output):
    emoji = sorted(properties(emoji_data)["Emoji"])
    with open(output, "w", encoding="us-ascii") as handle:
        handle.write("# bare: every character with the Emoji property\n")
        for code in emoji:
            handle.write("%04X\n" % code)
        handle.write("# VS15: the same characters with the text presentation selector\n")
        for code in emoji:
            handle.write("%04X FE0E\n" % code)
        handle.write("# VS16: the same characters with the emoji presentation selector\n")
        for code in emoji:
            handle.write("%04X FE0F\n" % code)
        handle.write("# sequences\n")
        for sequence in SEQUENCES:
            handle.write(sequence + "\n")
    return 0


def result(fonts):
    """One probe cell as a result word."""
    if not fonts:
        return "none"
    names = [re.sub(r"\*\d+$", "", font) for font in fonts.split(",")]
    if any("AppleColorEmoji" in name for name in names):
        return "emoji"
    return "text:" + "+".join(names)


def write_table(emoji_data, probe_output, output):
    found = properties(emoji_data)
    emoji, presentation, component = found["Emoji"], found["Emoji_Presentation"], found["Emoji_Component"]
    cells = {}
    for line in open(probe_output, encoding="utf-8"):
        if not re.match(r"^[0-9A-F ]+\s+engine-default:", line):
            continue
        parts = re.split(r"\s*(?:engine-default|system\+cascade|file\+cascade):", line.rstrip("\n"))
        if len(parts) != 4:
            continue
        cells[parts[0].strip()] = parts[1].strip()
    missing = 0
    counts = Counter()
    with open(output, "w", encoding="us-ascii") as handle:
        for code in sorted(emoji):
            key = "%04X" % code
            try:
                bare = result(cells[key])
                vs15 = result(cells[key + " FE0E"])
                vs16 = result(cells[key + " FE0F"])
            except KeyError:
                missing += 1
                continue
            if code in presentation:
                default = "emoji"
            elif code in component:
                default = "component"
            else:
                default = "text"
            counts[(default, bare, vs15, vs16)] += 1
            handle.write("%s %s bare=%s vs15=%s vs16=%s\n" % (key, default, bare, vs15, vs16))
    print("characters in the table: %d, missing in the probe output: %d" % (sum(counts.values()), missing))
    for key, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        print("  %4d  default=%s bare=%s vs15=%s vs16=%s" % ((count,) + key))
    return 0 if not missing else 1


def main():
    args = sys.argv[1:]
    if len(args) == 3 and args[0] == "strings":
        return write_strings(args[1], args[2])
    if len(args) == 4 and args[0] == "table":
        return write_table(args[1], args[2], args[3])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
