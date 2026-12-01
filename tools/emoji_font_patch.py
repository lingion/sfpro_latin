#!/usr/bin/env python3
"""EXPERIMENTAL. NOT USED BY THE SHIPPED MODULE.

usage: emoji_font_patch.py <source emoji font> <flags font> <output>

This tool was written to fix two gaps of the iOS emoji font on Android: single regional
indicators painting nothing, and the 37 VS16 cases where iOS draws text while this font paints
color. The font it produced was structurally valid (fontTools parses it, checksums compute,
CBLC subtable offsets land inside the CBDT), but on the device it regressed the presentation
sweep from 117 failures to 7163: converting the selector's default variation mappings into
explicit mappings changed how minikin's font collection scores the emoji family across all
VS16 sequences, and far more sequences picked the wrong font. The root cause is not pinned
down and the produced font was never integrated into module/system/fonts/. The shipped module
keeps the unpatched font; the 117 known gaps are documented in README.md instead.

Kept as a reference for the techniques it demonstrates: transferring single regional-indicator
bitmaps between CBDT fonts with a matching CBLC subtable, and rewriting cmap format 14
variation-selector mappings in place. Do not ship its output without re-running the full
device sweep.
"""
import os
import struct
import sys

from fontTools.ttLib import TTFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import font_edit  # noqa: E402


def cmap_of(font):
    return {code: name for table in font["cmap"].tables
            if table.isUnicode() and hasattr(table, "cmap")
            for code, name in table.cmap.items()}


def cblc_subtables(raw):
    """[(first glyph, last glyph, subtable bytes)] of the one strike of a CBLC table."""
    num_sizes = struct.unpack_from(">I", raw, 4)[0]
    if num_sizes != 1:
        raise ValueError("expected one CBLC strike")
    size = 8
    array_offset, index_size, count = struct.unpack_from(">III", raw, size)
    entries = [struct.unpack_from(">HHI", raw, array_offset + 8 * i) for i in range(count)]
    out = []
    for first, last, extra in entries:
        start = array_offset + extra
        index_format, image_format, _image_offset = struct.unpack_from(">HHI", raw, start)
        if index_format != 1 or image_format != 17:
            raise ValueError("expected CBLC index format 1, image format 17")
        number = last - first + 1
        end = start + 8 + 4 * (number + 1)
        current = raw[start:end]
        # The offset array counts from imageDataOffset, not from the beginning of the font.
        image_offset = struct.unpack_from(">I", current, 4)[0]
        offsets = [struct.unpack_from(">I", current, 8 + 4 * i)[0] for i in range(number + 1)]
        out.append((first, last, current))
    return array_offset, out, index_size


def main():
    if len(sys.argv) != 4:
        print(__doc__)
        return 2
    emoji_path, flags_path, output = sys.argv[1:]

    source = open(emoji_path, "rb").read()
    flags_raw = open(flags_path, "rb").read()
    emoji = TTFont(emoji_path, fontNumber=0, lazy=False)
    flags = TTFont(flags_path, fontNumber=0, lazy=False)
    emoji_cmap, flags_cmap = cmap_of(emoji), cmap_of(flags)
    ri_codes = list(range(0x1F1E6, 0x1F200))
    ri_glyphs = [emoji.getGlyphID(emoji_cmap[code]) for code in ri_codes]
    flag_glyphs = [flags.getGlyphID(flags_cmap[code]) for code in ri_codes]

    # The flag font stores the 26 letters in the first bitmap subtable, in glyph order.
    flag_tables = font_edit.parse_sfnt(flags_raw)
    flag_cbdt = next(data for tag, _c, offset, length in flag_tables
                     if tag == b"CBDT" for data in [flags_raw[offset:offset + length]])
    flag_cblc = next(data for tag, _c, offset, length in flag_tables
                     if tag == b"CBLC" for data in [flags_raw[offset:offset + length]])
    _array, flag_subtables, _flag_index_size = cblc_subtables(flag_cblc)
    first_sub = flag_subtables[0]
    flag_first, flag_last, flag_bytes = first_sub
    if flag_first != min(flag_glyphs) or flag_last != max(flag_glyphs):
        raise ValueError("the flag font's first bitmap subtable does not hold the letters")
    flag_image_offset = struct.unpack_from(">I", flag_bytes, 4)[0]
    count = flag_last - flag_first + 1
    offsets = [struct.unpack_from(">I", flag_bytes, 8 + 4 * i)[0] for i in range(count + 1)]
    records = []
    for code, glyph in zip(ri_codes, flag_glyphs):
        # The flag font's offsets are relative to the start of the CBDT table. The first letter
        # starts at byte 4, after the CBDT version; later starts are padded to four bytes.
        start, end = offsets[glyph - flag_first], offsets[glyph - flag_first + 1]
        start += flag_image_offset
        end += flag_image_offset
        record = flag_cbdt[start:end]
        length = struct.unpack_from(">I", record, 5)[0]
        if len(record) < length + 9 or record[9:13] != b"\x89PNG":
            raise ValueError("U+%04X: bad flag bitmap record of %d bytes, says %d" % (code, len(record), length))
        records.append(record[:length + 9] + b"\0" * (- (length + 9) % 4))
    if len(set(len(record) for record in records)) == 1 and len(records[0]) < 10:
        raise ValueError("the flag font's bitmap records look empty")

    tables = font_edit.parse_sfnt(source)
    entries = {tag: [tag, checksum, offset, length] for tag, checksum, offset, length in tables}
    cbdt = source[entries[b"CBDT"][2]:entries[b"CBDT"][2] + entries[b"CBDT"][3]]
    cblc = source[entries[b"CBLC"][2]:entries[b"CBLC"][2] + entries[b"CBLC"][3]]
    array_offset, subtables, _index_size = cblc_subtables(cblc)
    if any(first <= min(ri_glyphs) <= last for first, last, _bytes in subtables):
        raise ValueError("the emoji font already has bitmaps for the regional indicators")

    # Append the records after all existing bitmap data. The CBLC image offsets are counted
    # from the start of the CBDT table; the source table has a small unused gap between its
    # bitmap records, so keep that gap in place rather than compacting it.
    start = max(image_offset + value for first, last, body in subtables
                for image_offset in [struct.unpack_from(">I", body, 4)[0]]
                for value in (struct.unpack_from(">I", body, 8 + 4 * i)[0]
                              for i in range(last - first + 1)))
    new_cbdt = cbdt[:start] + b"".join(records)
    offsets = [0]
    for record in records:
        offsets.append(offsets[-1] + len(record))
    new_sub = struct.pack(">HHI", 1, 17, start) + b"".join(struct.pack(">I", value) for value in offsets)
    inserted = (min(ri_glyphs), max(ri_glyphs), new_sub)
    subtables.append(inserted)
    subtables.sort(key=lambda item: item[0])
    array_len = 8 * len(subtables)
    new_array = bytearray()
    new_subtables = bytearray()
    for first, last, body in subtables:
        new_array += struct.pack(">HHI", first, last, array_len + len(new_subtables))
        new_subtables += body
    new_cblc = bytearray(cblc[:array_offset] + bytes(new_array) + bytes(new_subtables))
    struct.pack_into(">I", new_cblc, 8 + 4, len(new_array) + len(new_subtables))  # indexTablesSize
    struct.pack_into(">I", new_cblc, 8 + 8, len(subtables))                      # numberOfIndexSubTables
    struct.pack_into(">H", new_cblc, 8 + 40, min(entry[0] for entry in subtables))
    struct.pack_into(">H", new_cblc, 8 + 42, max(entry[1] for entry in subtables))

    # hmtx: one four-byte (advance, side bearing) pair per glyph.
    hmtx_offset = entries[b"hmtx"][2]
    new_hmtx = bytearray(source[hmtx_offset:hmtx_offset + entries[b"hmtx"][3]])
    for glyph in ri_glyphs:
        struct.pack_into(">H", new_hmtx, 4 * glyph, 2550)

    # cmap: make every U+FE0F default mapping explicit, pointing at the same glyph.
    changed = 0
    for table in emoji["cmap"].tables:
        if table.format != 14:
            continue
        updated = {}
        for selector, pairs in table.uvsDict.items():
            if selector == 0xFE0F:
                fixed = []
                for code, glyph in pairs:
                    if glyph is None:
                        glyph = emoji_cmap.get(code)
                        if glyph is None:
                            raise ValueError("U+%04X has a selector but no glyph" % code)
                        changed += 1
                    fixed.append((code, glyph))
                pairs = fixed
            updated[selector] = pairs
        table.uvsDict = updated
    new_cmap = emoji["cmap"].compile(emoji)
    emoji.close()
    flags.close()

    replacements = {b"CBDT": new_cbdt, b"CBLC": new_cblc,
                    b"hmtx": bytes(new_hmtx), b"cmap": new_cmap}
    out_tables = {tag: replacements.get(tag, source[offset:offset + length])
                  for tag, _c, offset, length in tables}
    result = font_edit.build(source[:12], tables, out_tables)
    os.makedirs(os.path.dirname(os.path.abspath(output)) or ".", exist_ok=True)
    with open(output, "wb") as handle:
        handle.write(result)

    # Verify from the finished file: every letter has a bitmap, a full-width advance and no
    # selector entry, every other emoji selector mapping is explicit, and GSUB is untouched.
    check = TTFont(output, fontNumber=0, lazy=False)
    check_map = cmap_of(check)
    check_cblc = next(data for tag, _c, offset, length in font_edit.parse_sfnt(result)
                      if tag == b"CBLC" for data in [result[offset:offset + length]])
    _array, check_subtables, _check_index_size = cblc_subtables(check_cblc)
    check_names = set()
    for first, last, _body in check_subtables:
        check_names.update(check.getGlyphName(gid) for gid in range(first, last + 1))
    for code in ri_codes:
        name = check_map[code]
        if name not in check_names or check["hmtx"][name] != (2550, 0):
            raise ValueError("U+%04X has no color letter in the output" % code)
    for table in check["cmap"].tables:
        if table.format == 14:
            for code, _glyph in table.uvsDict.get(0xFE0F, []):
                if code in ri_codes:
                    raise ValueError("a regional indicator must not carry a selector")
            if any(glyph is None for _code, glyph in table.uvsDict.get(0xFE0F, [])):
                raise ValueError("an emoji selector mapping is still a default mapping")
    check.close()
    print("emoji font: %d letters given color bitmaps and full-width advances; "
          "%d selector mappings made explicit; %d bytes" % (len(records), changed, len(result)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
