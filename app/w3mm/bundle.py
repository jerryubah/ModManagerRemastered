"""Reads the file table of a Witcher 3 bundle ("POTATO70") without touching the data.

Two table layouts exist. Local mods use version 3 (0x140 bytes per file); the game itself
and REDkit since the next-gen update use version 5 (0x130 bytes, 64-bit offsets). Only the
table is read, so even a multi-gigabyte bundle costs one small read.
"""

import os
import struct

MAGIC = b"POTATO70"
HEADER = 0x20
MAX_TABLE = 96 << 20   # a table bigger than this is damage, not data


class BundleError(Exception):
    pass


def read_index(path):
    """[(depot path with backslashes, size, crc)] of a bundle. Raises BundleError when it is not one."""
    try:
        with open(path, "rb") as f:
            head = f.read(HEADER)
            if len(head) < HEADER or head[:8] != MAGIC:
                raise BundleError("not a Witcher 3 bundle")
            table_size = struct.unpack_from("<I", head, 0x10)[0]
            version = struct.unpack_from("<H", head, 0x14)[0]
            entry = {3: 0x140, 5: 0x130}.get(version)
            if entry is None:
                # unknown header: tell the layouts apart by which one divides the table
                entry = 0x140 if table_size % 0x140 == 0 else 0x130 if table_size % 0x130 == 0 else None
                version = 3 if entry == 0x140 else 5
            if entry is None or table_size > MAX_TABLE or table_size % entry:
                raise BundleError("the bundle's file table is damaged")
            table = f.read(table_size)
    except OSError as exc:
        raise BundleError(str(exc))
    if len(table) != table_size:
        raise BundleError("the bundle is cut short")
    files = []
    try:
        actual = os.path.getsize(path)
    except OSError:
        actual = None
    for base in range(0, table_size, entry):
        raw_name = table[base:base + 0x100].split(b"\0", 1)[0]
        if not raw_name:
            continue
        try:
            name = raw_name.decode("utf-8")
        except UnicodeDecodeError:
            name = raw_name.decode("latin-1")
        if version == 5:
            size = struct.unpack_from("<I", table, base + 0x118)[0]
            crc = struct.unpack_from("<I", table, base + 0x120)[0]
        else:
            size, packed, offset = struct.unpack_from("<III", table, base + 0x114)
            crc = struct.unpack_from("<I", table, base + 0x138)[0]
            # version 3 keeps each file's place in the bundle: data past the end of the file means the
            # bundle lost its tail (an interrupted download or copy)
            if actual is not None and packed and offset + packed > actual:
                raise BundleError("the bundle is cut short: it is %d bytes long, but its own list puts %s at byte %d"
                                  % (actual, name.replace("/", "\\").rsplit("\\", 1)[-1], offset + packed))
        files.append((name.replace("/", "\\"), size, crc))
    return files


def read_rows(path):
    """[{'name', 'size', 'packed', 'offset'}] of a bundle, one per file, in the bundle's own order."""
    try:
        with open(path, "rb") as f:
            head = f.read(HEADER)
            if len(head) < HEADER or head[:8] != MAGIC:
                raise BundleError("not a Witcher 3 bundle")
            table_size = struct.unpack_from("<I", head, 0x10)[0]
            version = struct.unpack_from("<H", head, 0x14)[0]
            entry = {3: 0x140, 5: 0x130}.get(version)
            if entry is None or table_size > MAX_TABLE or table_size % entry:
                raise BundleError("the bundle's file table is damaged")
            table = f.read(table_size)
    except OSError as exc:
        raise BundleError(str(exc))
    if len(table) != table_size:
        raise BundleError("the bundle is cut short")
    rows = []
    for base in range(0, table_size, entry):
        raw_name = table[base:base + 0x100].split(b"\0", 1)[0]
        if not raw_name:
            continue
        name = raw_name.decode("latin-1").replace("/", "\\")
        if version == 5:
            offset, size, packed = struct.unpack_from("<QII", table, base + 0x110)
        else:
            size, packed, offset = struct.unpack_from("<III", table, base + 0x114)
        rows.append({"name": name, "size": size, "packed": packed, "offset": offset})
    return rows


def read_table(path):
    """{lower-case depot path: {'name', 'size', 'packed', 'offset'}} of a bundle: where each file lies in it."""
    return {row["name"].casefold(): row for row in read_rows(path)}
