#!/usr/bin/env python3
"""List the sequences a color emoji font draws as one glyph.

usage: ligature_sequences.py <font> <output>

Writes one sequence per line as hex code points: every ligature substitution of the font's GSUB
table, turned back into characters with the font's Unicode cmap.
"""
import itertools
import sys
from collections import defaultdict

from fontTools.ttLib import TTFont


def ligature_sequences(font):
    """(sequences, number of ligature subtables): every sequence of characters, as a tuple of
    code points, that the font's GSUB table draws as one glyph."""
    characters = defaultdict(list)
    for table in font["cmap"].tables:
        if table.isUnicode():
            for code_point, glyph in table.cmap.items():
                if code_point not in characters[glyph]:
                    characters[glyph].append(code_point)
    sequences = set()
    lookups = 0
    for lookup in font["GSUB"].table.LookupList.Lookup:
        for sub_table in lookup.SubTable:
            table = getattr(sub_table, "ExtSubTable", sub_table)
            ligatures = getattr(table, "ligatures", None)
            if not ligatures:
                continue
            lookups += 1
            for first, candidates in ligatures.items():
                for ligature in candidates:
                    names = [first] + list(ligature.Component)
                    if any(name not in characters for name in names):
                        continue
                    for sequence in itertools.product(*(characters[name] for name in names)):
                        sequences.add(sequence)
    return sequences, lookups


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    font = TTFont(sys.argv[1], lazy=True)
    sequences, lookups = ligature_sequences(font)
    font.close()
    with open(sys.argv[2], "w", encoding="ascii") as out:
        out.write("# Sequences drawn as one glyph by %s\n" % sys.argv[1])
        for sequence in sorted(sequences):
            out.write(" ".join("%04X" % code_point for code_point in sequence) + "\n")
    print("ligature sequences: %d in %d ligature subtables" % (len(sequences), lookups))
    return 0


if __name__ == "__main__":
    sys.exit(main())
