#!/usr/bin/env python3
"""Compare two glyph sets written by EmojiRenderTest --glyphset.

usage: glyphset_diff.py <before.txt> <after.txt>

A line is "cp" (the default typeface can draw the code point) or "cp fe0f" (it can draw the
code point followed by VS16). The test passes when nothing that could be drawn before is lost.
Lines that appear only in the second file are listed: they are characters or emoji sequences a
new font adds.
"""
import sys


def read(path):
    with open(path, encoding="ascii") as handle:
        return {line.strip() for line in handle if line.strip()}


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    before = read(sys.argv[1])
    after = read(sys.argv[2])
    lost = sorted(before - after)
    gained = sorted(after - before)
    print("before: %d lines, after: %d lines" % (len(before), len(after)))
    print("lost: %d %s" % (len(lost), " ".join(lost[:60])))
    gained_plain = [line for line in gained if " " not in line]
    gained_vs16 = [line for line in gained if " fe0f" in line]
    print("gained: %d code points (%s)" % (len(gained_plain), " ".join(gained_plain[:60])))
    print("gained: %d code points that now follow VS16" % len(gained_vs16))
    if lost:
        print("GLYPHSET FAIL")
        return 1
    print("GLYPHSET PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
