#!/usr/bin/env python3
"""Change the font directory inside a serialized Android font map.

usage: fontmap_rewrite.py <font map in> <font map out> <old directory/> <new directory/>

A font map is the block of memory system_server hands to every app process. It holds, for each
font, the file path and the set of characters the font covered when system_server built the map.
A test that builds the map from candidate files needs the candidates under a directory of its
own, so the paths in that map point into the test directory. This tool rewrites them to the
paths the module will install, which must be written with the same number of characters: the
lengths stored in the map stay correct and nothing else moves.
"""
import sys


def main():
    args = sys.argv[1:]
    if len(args) != 4:
        print(__doc__)
        return 2
    source, target, old, new = args
    for prefix in (old, new):
        if not prefix.endswith("/"):
            print("not a directory with a closing slash: " + prefix)
            return 2
    old_bytes = old.encode("utf-8")
    new_bytes = new.encode("utf-8")
    if len(old_bytes) != len(new_bytes):
        print("the two directories differ in length (%d and %d characters): the map could not be patched in place"
              % (len(old_bytes), len(new_bytes)))
        return 2
    with open(source, "rb") as handle:
        data = handle.read()
    count = data.count(old_bytes)
    patched = data.replace(old_bytes, new_bytes)
    if len(patched) != len(data):
        print("the size of the map changed")
        return 1
    with open(target, "wb") as handle:
        handle.write(patched)
    print("FONTMAP-REWRITTEN %s: %d paths, %s to %s, %d bytes" % (target, count, old, new, len(patched)))
    return 0 if count > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
