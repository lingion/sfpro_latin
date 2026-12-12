#!/usr/bin/env python3
"""Print the characters a font can draw, one per line as hex code points.

usage: font_code_points.py <font>          every code point of the Unicode cmap subtables
       font_code_points.py --vs16 <font>   every "code point FE0F" pair of the font's cmap
                                          format 14 table, default and explicit mappings alike
"""
import sys

from fontTools.ttLib import TTFont


def main():
    args = sys.argv[1:]
    vs16 = "--vs16" in args
    paths = [arg for arg in args if arg != "--vs16"]
    if len(paths) != 1:
        print(__doc__)
        return 2
    font = TTFont(paths[0], lazy=True)
    if vs16:
        for table in font["cmap"].tables:
            if table.format == 14:
                mappings = [code_point for code_point, glyph in table.uvsDict.get(0xFE0F, [])]
                for code_point in sorted(mappings):
                    print("%04X FE0F" % code_point)
    else:
        code_points = set()
        for table in font["cmap"].tables:
            if table.isUnicode() and table.format != 14:
                code_points.update(table.cmap)
        for code_point in sorted(code_points):
            print("%04X" % code_point)
    font.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
