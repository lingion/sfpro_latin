#!/usr/bin/env python3
"""Take characters out of a font's character maps without touching anything else.

usage: font_edit.py strip <font> <output> [--text-selector <list file>] <code point> [<code point> ...]
       font_edit.py strip-list <font> <output> [--text-selector <list file>] <list file>
       font_edit.py verify <original font> <stripped font> [--text-selector <list file>] <code point> [...]
       font_edit.py strip-collection <collection> <output> <face>:<list file>[:<text selector list file>] ...
       font_edit.py verify-collection <collection> <stripped collection> <face>:<list file>[:<text selector list file>] ...

Code points are written in hexadecimal. A list file holds one or more per line, separated by
spaces; what follows "#" on a line is a remark.

Every Unicode character map subtable of the font loses the listed code points, and so does the
table of variation sequences. Nothing else in the font changes: every other table is copied byte
for byte, the glyph outlines of the removed characters simply stop being reachable.

A code point in the text selector list (it has to be in the main list too) stays reachable
through the sequence "character + U+FE0E" alone: the table of variation sequences gets an entry
that maps this sequence to the glyph the bare character had. The bare character itself is gone.
A font that has no table of variation sequences gets one with just these entries.

Android's text engine reads a font only through its Unicode character maps (formats 4 and 12)
and its table of variation sequences (format 14), so a character removed there is gone for the
system, exactly as if the font had never had it. The text engine also has a short list of
characters that stay in the font of the text before them, female sign, male sign and the staff
of Aesculapius among them, as long as that font lists them. That is what the text selector
entries are for: the bare character leaves every text font, and the sequence with U+FE0E still
finds its text glyph.

A collection (.ttc) holds several fonts in one file that share most of their tables. There the
original bytes are left completely alone: the new character maps are appended at the end of the
file and the directory of each edited font points to them.

After writing, the tool reads the output back and checks all of this against the original. It
stops with an error when anything differs.
"""
import io
import struct
import sys

from fontTools.ttLib import TTFont
from fontTools.ttLib.tables._c_m_a_p import CmapSubtable

SFNT_HEADERS = (b"\x00\x01\x00\x00", b"true", b"OTTO")
COLLECTION_HEADER = b"ttcf"
COLLECTION_VERSIONS = (0x00010000, 0x00020000)
TEXT_SELECTOR = 0xFE0E
WHOLE_FILE_CHECKSUM = 0xB1B0AFBA


def parse_sfnt(raw, base=0):
    """Table directory of one TrueType or OpenType font: [tag, checksum, offset, length].

    Offsets count from the start of the file, as the format requires, also inside a collection.
    """
    if raw[base:base + 4] not in SFNT_HEADERS:
        raise ValueError("not a TrueType or OpenType font file (header %r)" % raw[base:base + 4])
    num_tables = struct.unpack(">H", raw[base + 4:base + 6])[0]
    first = base + 12
    return [list(struct.unpack(">4sIII", raw[first + 16 * i:first + 16 * i + 16]))
            for i in range(num_tables)]


def collection_faces(raw):
    """File offsets of the font directories of a TrueType collection."""
    if raw[:4] != COLLECTION_HEADER:
        raise ValueError("not a TrueType collection")
    version, count = struct.unpack(">II", raw[4:12])
    if version not in COLLECTION_VERSIONS:
        raise ValueError("unknown collection version 0x%08X" % version)
    return list(struct.unpack(">%dI" % count, raw[12:12 + 4 * count]))


def checksum(data):
    padded = data + b"\0" * (-len(data) % 4)
    return sum(struct.unpack(">%dI" % (len(padded) // 4), padded)) & 0xFFFFFFFF


def build(header, entries, tables):
    """A single font file: same header, same table order; lengths and offsets are recomputed."""
    out = bytearray(header) + bytearray(16 * len(entries))  # table directory filled in below
    offset = 12 + 16 * len(entries)
    body = bytearray()
    head_offset = None
    for i, (tag, _old_checksum, _old_offset, _old_length) in enumerate(entries):
        data = tables[tag]
        if tag == b"head":
            data = data[:8] + b"\0\0\0\0" + data[12:]  # checkSumAdjustment counts as zero
            head_offset = offset
        struct.pack_into(">4sIII", out, 12 + 16 * i, tag, checksum(data), offset, len(data))
        padding = -len(data) % 4
        body += data + b"\0" * padding
        offset += len(data) + padding
    out += body
    if head_offset is None:
        raise ValueError("the font has no head table")
    struct.pack_into(">I", out, head_offset + 8, (WHOLE_FILE_CHECKSUM - checksum(bytes(out))) & 0xFFFFFFFF)
    return bytes(out)


def directory_checksum(raw, directory):
    """The checksum rule of the format: the table directory plus the checksums it lists."""
    entries = parse_sfnt(raw, directory)
    total = checksum(raw[directory:directory + 12 + 16 * len(entries)])
    return (total + sum(entry[1] for entry in entries)) & 0xFFFFFFFF


def load(raw, face=None):
    """The font read with fontTools, every character map subtable unpacked."""
    font = TTFont(io.BytesIO(raw), fontNumber=face, lazy=True)
    for table in font["cmap"].tables:
        table.ensureDecompiled()
    return font


def unicode_maps(font):
    """(platform, encoding, format) -> {code point: glyph number} of every Unicode subtable.

    Glyph numbers are compared, not the names fontTools gives glyphs: a font without glyph
    names gets its names made up from the character map, so they change with every edit.
    """
    out = {}
    for table in font["cmap"].tables:
        if table.format != 14 and table.isUnicode():
            out[(table.platformID, table.platEncID, table.format)] = \
                {code: font.getGlyphID(name) for code, name in table.cmap.items()}
    return out


def variation_sequences(font):
    """{variation selector: {code point: glyph number or None}} of the format 14 subtable(s).

    None stands for "the glyph of the bare character".
    """
    out = {}
    for table in font["cmap"].tables:
        if table.format == 14:
            for selector, entries in table.uvsDict.items():
                out[selector] = {code: None if glyph is None else font.getGlyphID(glyph)
                                 for code, glyph in entries}
    return out


def edit(font, remove, selector_only):
    """Take the code points out of a loaded font. Returns those the font really had.

    The characters in "selector_only" get an explicit entry for U+FE0E pointing at the glyph the
    bare character had, unless the font already maps that sequence to a glyph of its own.
    """
    remove, selector_only = set(remove), set(selector_only)
    kept = {}
    for table in font["cmap"].tables:
        if table.format != 14 and table.isUnicode():
            for code in set(table.cmap) & selector_only:
                name = table.cmap[code]
                if kept.get(code, name) != name:
                    raise ValueError("the character maps disagree on the glyph of U+%04X" % code)
                kept[code] = name
    if selector_only - set(kept):
        raise ValueError("the font has no glyph for " + ", ".join(
            "U+%04X" % code for code in sorted(selector_only - set(kept))))

    removed = set()
    for table in font["cmap"].tables:
        if table.format == 14:
            for selector, entries in list(table.uvsDict.items()):
                removed.update(code for code, _glyph in entries if code in remove)
                table.uvsDict[selector] = [(code, glyph) for code, glyph in entries if code not in remove]
        elif table.isUnicode():
            for code in set(table.cmap) & remove:
                del table.cmap[code]
                removed.add(code)

    if kept:
        tables = [table for table in font["cmap"].tables if table.format == 14]
        if not tables:
            fresh = CmapSubtable.newSubtable(14)
            fresh.platformID, fresh.platEncID, fresh.language = 0, 5, 0xFF
            fresh.cmap, fresh.uvsDict = {}, {}
            font["cmap"].tables.append(fresh)
            tables = [fresh]
        for table in tables:
            entries = dict(table.uvsDict.get(TEXT_SELECTOR, []))
            for code, glyph in kept.items():
                if entries.get(code) is None:
                    entries[code] = glyph
            table.uvsDict[TEXT_SELECTOR] = sorted(entries.items())
    return removed


def strip(raw, remove, selector_only=()):
    """A single font without the given code points in its Unicode character maps.

    Returns the new file and the set of code points the font really had (the others were not
    in it). The result is verified before it is returned.
    """
    if raw[:4] == COLLECTION_HEADER:
        raise ValueError("this is a TrueType collection, use strip_collection")
    entries = parse_sfnt(raw)
    tables = {tag: raw[offset:offset + length] for tag, _c, offset, length in entries}
    if b"cmap" not in tables:
        raise ValueError("the font has no cmap table")
    font = load(raw)
    if not unicode_maps(font):
        raise ValueError("the font has no Unicode character map")
    removed = edit(font, remove, selector_only)
    if not removed:
        if selector_only:
            raise ValueError("the text selector entries were needed, but nothing was removed")
        return bytes(raw), set()
    new_tables = dict(tables)
    new_tables[b"cmap"] = font["cmap"].compile(font)
    out = build(raw[:12], entries, new_tables)
    problems, expected = verify(raw, out, remove, selector_only)
    if problems:
        raise ValueError("; ".join(problems))
    if expected != removed:
        raise ValueError("removed %d code points, the original had %d of them" % (len(removed), len(expected)))
    return out, removed


def strip_collection(raw, edits):
    """A TrueType collection with the listed code points taken out of some of its fonts.

    "edits" maps a font number of the collection to (code points to remove, text selector code
    points). Every byte of the original stays where it is: the new character maps are appended
    at the end of the file and the directory of each edited font points to them. When the
    original head checksum follows the rule of the format, the new one does too.
    Returns the new file and {font number: code points the font really had}.
    """
    faces = collection_faces(raw)
    out = bytearray(raw)
    removed_by_face = {}
    for face, (remove, selector_only) in sorted(edits.items()):
        if face not in range(len(faces)):
            raise ValueError("the collection has no font number %d (it has %d)" % (face, len(faces)))
        entries = parse_sfnt(raw, faces[face])
        cmap_entries = [i for i, entry in enumerate(entries) if entry[0] == b"cmap"]
        if len(cmap_entries) != 1:
            raise ValueError("font number %d has %d cmap tables" % (face, len(cmap_entries)))
        font = load(raw, face)
        if not unicode_maps(font):
            raise ValueError("font number %d has no Unicode character map" % face)
        removed = edit(font, remove, selector_only)
        removed_by_face[face] = removed
        if not removed:
            continue
        data = font["cmap"].compile(font)
        out += b"\0" * (-len(out) % 4)
        struct.pack_into(">4sIII", out, faces[face] + 12 + 16 * cmap_entries[0],
                         b"cmap", checksum(data), len(out), len(data))
        out += data
        update_checksum(raw, out, faces[face])
    out = bytes(out)
    problems, expected = verify_collection(raw, out, edits)
    if problems:
        raise ValueError("; ".join(problems))
    if expected != removed_by_face:
        raise ValueError("removed other code points than the original had")
    return out, removed_by_face


def update_checksum(raw, out, directory):
    """Bring head.checkSumAdjustment of one font up to date, if the original followed the rule."""
    before, after = parse_sfnt(raw, directory), parse_sfnt(bytes(out), directory)
    head = next((entry for entry in after if entry[0] == b"head"), None)
    if head is None:
        return
    offset = head[2]
    if struct.unpack_from(">I", raw, offset + 8)[0] == ((WHOLE_FILE_CHECKSUM - directory_checksum(raw, directory)) & 0xFFFFFFFF):
        struct.pack_into(">I", out, offset + 8,
                         (WHOLE_FILE_CHECKSUM - directory_checksum(bytes(out), directory)) & 0xFFFFFFFF)


def verify_maps(before_font, after_font, remove, selector_only=()):
    """What must hold between the character maps of an original font and its stripped copy.

    The copy must have exactly the code points of the original minus those of "remove" that the
    original had, in every Unicode character map subtable and in the variation sequences. The
    code points of "selector_only" must additionally be reachable through U+FE0E with the glyph
    the bare character had. Everything else keeps its glyph.
    Returns a list of problems and the set of code points that should have been removed.
    """
    problems = []
    remove, selector_only = set(remove), set(selector_only)
    before_maps, after_maps = unicode_maps(before_font), unicode_maps(after_font)
    before_sequences = variation_sequences(before_font)
    after_sequences = variation_sequences(after_font)
    had = set().union(*before_maps.values()) if before_maps else set()
    had_sequences = set().union(*(set(entries) for entries in before_sequences.values())) \
        if before_sequences else set()
    expected = remove & (had | had_sequences)

    if set(after_maps.keys()) != set(before_maps.keys()):
        problems.append("the set of Unicode character map subtables changed: %s became %s"
                        % (sorted(before_maps.keys()), sorted(after_maps.keys())))
    else:
        for key, before in before_maps.items():
            after = after_maps[key]
            if set(after.keys()) != set(before.keys()) - (remove & set(before.keys())):
                problems.append("subtable %s holds other code points than intended" % (key,))
            if any(before.get(cp) != after[cp] for cp in after):
                problems.append("subtable %s maps a kept code point to another glyph" % (key,))

    selectors = set(before_sequences) | (set() if not selector_only else {TEXT_SELECTOR})
    if set(after_sequences.keys()) != selectors:
        problems.append("the variation selectors are %s, expected %s"
                        % (sorted(after_sequences.keys()), sorted(selectors)))
    else:
        for selector, before in before_sequences.items():
            after = after_sequences[selector]
            keep = set(before) - (remove & set(before))
            if selector == TEXT_SELECTOR:
                keep |= selector_only & had
            if set(after.keys()) != keep:
                problems.append("variation selector U+%04X holds other code points than intended" % selector)
            for cp, glyph in after.items():
                if selector == TEXT_SELECTOR and cp in selector_only:
                    continue
                if cp in before and before[cp] != glyph:
                    problems.append("a kept variation sequence maps to another glyph")
        for cp in sorted(selector_only & had):
            glyph = after_sequences.get(TEXT_SELECTOR, {}).get(cp)
            original = before_sequences.get(TEXT_SELECTOR, {}).get(cp)
            if glyph is None:
                problems.append("U+%04X is no longer reachable with the text selector" % cp)
            elif original is not None:
                if glyph != original:
                    problems.append("U+%04X shows another glyph with the text selector than before" % cp)
            elif any(cp in table and table[cp] != glyph for table in before_maps.values()):
                problems.append("U+%04X shows another glyph with the text selector than the bare character did" % cp)
    return problems, expected


def verify(raw, out, remove, selector_only=()):
    """Everything that must hold between an original single font and its stripped copy.

    See verify_maps for the character maps. Beyond that every other table must be
    byte-identical, the table directory and the head checkSumAdjustment must be right.
    Returns a list of problems and the set of code points that should have been removed.
    """
    problems = []
    remove = set(remove)
    entries = parse_sfnt(raw)
    out_entries = parse_sfnt(out)
    if out[:12] != raw[:12]:
        problems.append("file header changed")
    if len(out_entries) != len(entries):
        problems.append("number of tables changed: %d became %d" % (len(entries), len(out_entries)))
    if [e[0] for e in out_entries] != [e[0] for e in entries]:
        problems.append("table order changed")
    else:
        for i, (tag, entry_checksum, offset, length) in enumerate(out_entries):
            data = out[offset:offset + length]
            # The head checksum is defined with checkSumAdjustment counted as zero.
            checked = data[:8] + b"\0\0\0\0" + data[12:] if tag == b"head" else data
            if checksum(checked) != entry_checksum:
                problems.append("directory checksum wrong for %r" % tag)
            _t, _c, old_offset, old_length = entries[i]
            old = raw[old_offset:old_offset + old_length]
            if tag == b"cmap":
                continue
            if tag == b"head":
                old, data = old[:8] + old[12:], data[:8] + data[12:]
            if old != data:
                problems.append("table %r differs from the original" % tag)
        for tag, _c, offset, length in out_entries:
            end = offset + length
            next_start = min([o for _t, _c2, o, _l2 in out_entries if o >= end] + [len(out)])
            if any(out[end:next_start]):
                problems.append("bytes after table %r are not zero" % tag)
    # The head checkSumAdjustment makes the checksum of the whole file 0xB1B0AFBA.
    head = next((e for e in out_entries if e[0] == b"head"), None)
    if head is not None:
        if checksum(out) != WHOLE_FILE_CHECKSUM:
            problems.append("head checkSumAdjustment is wrong")
    try:
        map_problems, expected = verify_maps(load(raw), load(out), remove, selector_only)
    except Exception as error:  # the copy does not even read back as a font
        map_problems, expected = ["cannot be read back: %s" % error], set()
    problems.extend(map_problems)
    return problems, expected


def verify_collection(raw, out, edits):
    """Everything that must hold between an original collection and its stripped copy.

    The original bytes must all be there, unchanged and in place; what follows may only be the
    new character maps (and zero padding). The directory of every font must be unchanged, except
    the cmap entry of an edited font, which must point at one of the new tables. Every table
    other than cmap and head must be byte-identical, head may only differ in checkSumAdjustment,
    and the character maps of each edited font must pass verify_maps.
    Returns a list of problems and {font number: code points that should have been removed}.
    """
    problems = []
    expected = {}
    faces = collection_faces(raw)
    new_tables = []
    adjustable = []  # byte ranges of the original that the edit is allowed to touch:
    for face, (remove, selector_only) in sorted(edits.items()):  # head.checkSumAdjustment and the
        if face not in range(len(faces)):  # cmap entry of the directory of each edited font
            problems.append("the collection has no font number %d" % face)
            continue
        for i, entry in enumerate(parse_sfnt(raw, faces[face])):
            if entry[0] == b"head":
                adjustable.append((entry[2] + 8, entry[2] + 12))
            elif entry[0] == b"cmap":
                adjustable.append((faces[face] + 12 + 16 * i, faces[face] + 28 + 16 * i))
    done = 0
    for start, end in sorted(adjustable) + [(len(raw), len(raw))]:
        if out[done:start] != raw[done:start]:
            problems.append("the original bytes of the collection were changed (byte %d onward)" % done)
            break
        done = end
    for face, (remove, selector_only) in sorted(edits.items()):
        if face not in range(len(faces)):
            continue
        before, after = parse_sfnt(raw, faces[face]), parse_sfnt(out, faces[face])
        if [entry[0] for entry in before] != [entry[0] for entry in after]:
            problems.append("font number %d: table order changed" % face)
            continue
        cmap_seen = False
        for i, (tag, old_checksum, old_offset, old_length) in enumerate(before):
            _tag, new_checksum, new_offset, new_length = after[i]
            if tag == b"cmap":
                cmap_seen = True
                if not (len(raw) <= new_offset and new_offset + new_length <= len(out) and new_offset % 4 == 0):
                    problems.append("font number %d: the new cmap table is not inside the appended data" % face)
                if checksum(out[new_offset:new_offset + new_length]) != new_checksum:
                    problems.append("font number %d: directory checksum wrong for the new cmap table" % face)
                new_tables.append((new_offset, new_length))
                continue
            if (new_checksum, new_offset, new_length) != (old_checksum, old_offset, old_length):
                problems.append("font number %d: directory entry of %r changed" % (face, tag))
            old = raw[old_offset:old_offset + old_length]
            new = out[new_offset:new_offset + new_length]
            if tag == b"head":
                old, new = old[:8] + old[12:], new[:8] + new[12:]
                stored = struct.unpack_from(">I", raw, old_offset + 8)[0]
                if stored == ((WHOLE_FILE_CHECKSUM - directory_checksum(raw, faces[face])) & 0xFFFFFFFF) and \
                        struct.unpack_from(">I", out, old_offset + 8)[0] != \
                        ((WHOLE_FILE_CHECKSUM - directory_checksum(out, faces[face])) & 0xFFFFFFFF):
                    problems.append("font number %d: head checkSumAdjustment is wrong" % face)
            if old != new:
                problems.append("font number %d: table %r differs from the original" % (face, tag))
        if not cmap_seen:
            problems.append("font number %d has no cmap table" % face)
        try:
            map_problems, expected_face = verify_maps(load(raw, face), load(out, face), remove, selector_only)
        except Exception as error:  # the copy does not even read back as a font
            map_problems, expected_face = ["cannot be read back: %s" % error], set()
        expected[face] = expected_face
        problems.extend("font number %d: %s" % (face, problem) for problem in map_problems)
    for face in range(len(faces)):
        if face in edits:
            continue
        if parse_sfnt(raw, faces[face]) != parse_sfnt(out, faces[face]):
            problems.append("font number %d: directory changed although it was not to be edited" % face)
    # The appended part: zero padding, then the new tables, none overlapping.
    appended = out[len(raw):]
    starts = sorted(offset - len(raw) for offset, _length in new_tables)
    if starts and any(appended[:starts[0]]):
        problems.append("bytes between the original file and the first new table are not zero")
    ends = sorted(offset - len(raw) + length for offset, length in new_tables)
    if any(end > start for end, start in zip(ends, starts[1:])):
        problems.append("new tables overlap")
    if ends and (len(appended) - ends[-1] > 3 or any(appended[ends[-1]:])):
        problems.append("unexpected bytes after the last new table")
    return problems, expected


def read_list(path):
    code_points = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            for word in line.split("#", 1)[0].split():
                code_points.append(int(word, 16))
    return code_points


def read_edits(args):
    """The "<face>:<list file>[:<text selector list file>]" arguments of the collection commands."""
    edits = {}
    for spec in args:
        parts = spec.split(":")
        if len(parts) not in (2, 3) or not parts[0].isdigit():
            return None
        edits[int(parts[0])] = (read_list(parts[1]), read_list(parts[2]) if len(parts) == 3 else [])
    return edits


def main():
    args = sys.argv[1:]
    selector_only = []
    if "--text-selector" in args:
        position = args.index("--text-selector")
        if position + 1 >= len(args):
            print(__doc__)
            return 2
        selector_only = read_list(args[position + 1])
        del args[position:position + 2]
    if not args:
        print(__doc__)
        return 2
    command = args[0]
    if command in ("strip", "verify") and len(args) >= 4:
        source, target, codes = args[1], args[2], [int(code, 16) for code in args[3:]]
    elif command == "strip-list" and len(args) == 4:
        source, target, codes = args[1], args[2], read_list(args[3])
    elif command in ("strip-collection", "verify-collection") and len(args) >= 4:
        source, target = args[1], args[2]
        edits = read_edits(args[3:])
        if edits is None:
            print(__doc__)
            return 2
        raw = open(source, "rb").read()
        if command == "verify-collection":
            out = open(target, "rb").read()
            problems, expected = verify_collection(raw, out, edits)
            if problems:
                print("FAILED: " + "; ".join(problems))
                return 1
            print("verified: %s is %s with %s taken out, everything else unchanged"
                  % (target, source, ", ".join("font %d without %d code points" % (face, len(codes))
                                               for face, codes in sorted(expected.items()))))
            return 0
        out, removed = strip_collection(raw, edits)
        with open(target, "wb") as handle:
            handle.write(out)
        print("%s: %d bytes written (original %d bytes), %s, verified"
              % (target, len(out), len(raw), ", ".join("font %d without %d code points" % (face, len(codes))
                                                       for face, codes in sorted(removed.items()))))
        return 0
    else:
        print(__doc__)
        return 2

    raw = open(source, "rb").read()
    if command == "verify":
        problems, removed = verify(raw, open(target, "rb").read(), codes, selector_only)
        if problems:
            print("FAILED: " + "; ".join(problems))
            return 1
        print("verified: %s is %s without %d code points, everything else unchanged"
              % (target, source, len(removed)))
        return 0
    out, removed = strip(raw, codes, selector_only)
    with open(target, "wb") as handle:
        handle.write(out)
    print("%s: %d bytes written (original %d bytes), %d code points removed, %d kept for the text selector, verified"
          % (target, len(out), len(raw), len(removed), len(set(selector_only) & removed)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
