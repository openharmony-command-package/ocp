#!/usr/bin/env python3
# Copyright (C) 2026 hqzing
# SPDX-License-Identifier: 0BSD
# Repository: https://github.com/hqzing/ohos-selfsign
#
# Licensed under the BSD Zero Clause License.

"""Lightweight OpenHarmony ELF64 ad-hoc self-signing utility (.codesign / fs-verity)."""

import hashlib
import os
from pathlib import Path
import struct
import sys

DESC_SIZE = 256
PAGE_SIZE = 4096
FLAG_SELF_SIGN = 0x10
FS_VERITY_DESCRIPTOR_TYPE = 1
HASH_OUT = 32

E_TYPE = 0x10
E_SHOFF, E_SHENTSIZE, E_SHNUM, E_SHSTRNDX = 0x28, 0x3A, 0x3C, 0x3E
ET_EXEC, ET_DYN = 2, 3

CODESIGN_NAME = b".codesign\x00"


def sha256(b: bytes) -> bytes:
    return hashlib.sha256(b).digest()


def read_u16(buf: bytes, off: int) -> int:
    return struct.unpack_from("<H", buf, off)[0]


def read_u32(buf: bytes, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def read_u64(buf: bytes, off: int) -> int:
    return struct.unpack_from("<Q", buf, off)[0]


def write_u16(buf: bytearray, off: int, v: int) -> None:
    struct.pack_into("<H", buf, off, v)


def write_u32(buf: bytearray, off: int, v: int) -> None:
    struct.pack_into("<I", buf, off, v)


def write_u64(buf: bytearray, off: int, v: int) -> None:
    struct.pack_into("<Q", buf, off, v)


def align_up(v: int, a: int) -> int:
    return (v + a - 1) // a * a


def is_signable_elf_header(header: bytes) -> bool:
    if len(header) < 64 or header[:4] != b"\x7fELF" or header[4] != 2 or header[5] != 1:
        return False
    elf_type = read_u16(header, E_TYPE)
    return elf_type in (ET_EXEC, ET_DYN)


def parse_elf_header(elf: bytes) -> tuple[int, int, int, int]:
    if len(elf) < 64 or elf[:4] != b"\x7fELF" or elf[4] != 2:
        raise ValueError("not ELF64")
    e_shoff = read_u64(elf, E_SHOFF)
    e_shentsize = read_u16(elf, E_SHENTSIZE)
    e_shnum = read_u16(elf, E_SHNUM)
    e_shstrndx = read_u16(elf, E_SHSTRNDX)
    if e_shentsize < 64 or e_shoff == 0 or e_shnum == 0 or e_shstrndx >= e_shnum:
        raise ValueError("ELF has no usable section header table")
    if e_shoff > len(elf) or e_shnum > (len(elf) - e_shoff) // e_shentsize:
        raise ValueError("section header table out of bounds")
    return e_shoff, e_shentsize, e_shnum, e_shstrndx


def find_section_by_name(
    elf: bytes,
    e_shoff: int,
    e_shentsize: int,
    e_shnum: int,
    e_shstrndx: int,
    name: bytes,
) -> int:
    name_len = len(name)
    shstr_e = e_shoff + e_shstrndx * e_shentsize
    shstr_off = read_u64(elf, shstr_e + 24)
    shstr_sz = read_u64(elf, shstr_e + 32)
    if shstr_off + shstr_sz > len(elf):
        return -1
    for i in range(e_shnum):
        e = e_shoff + i * e_shentsize
        name_off = read_u32(elf, e)
        if name_off + name_len <= shstr_sz:
            if elf[shstr_off + name_off : shstr_off + name_off + name_len] == name:
                return e
    return -1


def has_codesign_section(elf: bytes) -> bool:
    try:
        e_shoff, e_shentsize, e_shnum, e_shstrndx = parse_elf_header(elf)
    except ValueError:
        return False
    return (
        find_section_by_name(
            elf, e_shoff, e_shentsize, e_shnum, e_shstrndx, CODESIGN_NAME
        )
        >= 0
    )


def _new_shstrndx(old_shstrndx: int, cs_idx: int) -> int:
    return old_shstrndx - 1 if cs_idx < old_shstrndx else old_shstrndx


def strip_codesign(buf: bytearray) -> tuple[bool, bytearray]:
    elf = bytes(buf)
    e_shoff, e_shentsize, e_shnum, e_shstrndx = parse_elf_header(elf)

    cs_entry_off = find_section_by_name(
        elf, e_shoff, e_shentsize, e_shnum, e_shstrndx, CODESIGN_NAME
    )
    if cs_entry_off < 0:
        return False, bytearray(elf)
    cs_idx = (cs_entry_off - e_shoff) // e_shentsize

    shstr_e = e_shoff + e_shstrndx * e_shentsize
    shstr_off = read_u64(elf, shstr_e + 24)
    shstr_sz = read_u64(elf, shstr_e + 32)
    if shstr_off + shstr_sz > len(elf):
        raise ValueError("shstrtab out of bounds")

    cs_name_off = read_u32(elf, cs_entry_off)
    cs_name_len = len(CODESIGN_NAME)
    new_shstr = bytearray(elf[shstr_off : shstr_off + shstr_sz])
    if cs_name_off + cs_name_len <= shstr_sz:
        del new_shstr[cs_name_off : cs_name_off + cs_name_len]
    new_shstr_sz = len(new_shstr)

    new_shnum = e_shnum - 1
    new_sht = bytearray()
    for i in range(e_shnum):
        if i == cs_idx:
            continue
        e = e_shoff + i * e_shentsize
        new_sht += elf[e : e + e_shentsize]

    cs_sec_off = read_u64(elf, cs_entry_off + 24)
    keep_len = min(cs_sec_off, len(elf))
    new_shstr_off = keep_len
    new_sht_off = align_up(new_shstr_off + new_shstr_sz, 8)
    new_total = new_sht_off + new_shnum * e_shentsize

    out = bytearray(new_total)
    out[0:keep_len] = elf[0:keep_len]
    out[new_shstr_off : new_shstr_off + new_shstr_sz] = new_shstr
    out[new_sht_off : new_sht_off + new_shnum * e_shentsize] = new_sht

    shstr_entry_off_in_new = _new_shstrndx(e_shstrndx, cs_idx) * e_shentsize
    write_u64(out, new_sht_off + shstr_entry_off_in_new + 24, new_shstr_off)
    write_u64(out, new_sht_off + shstr_entry_off_in_new + 32, new_shstr_sz)

    for i in range(new_shnum):
        e = new_sht_off + i * e_shentsize
        noff = read_u32(out, e)
        if noff > cs_name_off:
            write_u32(out, e, noff - cs_name_len)

    write_u64(out, E_SHOFF, new_sht_off)
    write_u16(out, E_SHNUM, new_shnum)
    if cs_idx < e_shstrndx:
        write_u16(out, E_SHSTRNDX, e_shstrndx - 1)

    return True, out


def inject_codesign_section(elf: bytes) -> tuple[bytes, int]:
    e_shoff, e_shentsize, e_shnum, e_shstrndx = parse_elf_header(elf)

    shstr_e = e_shoff + e_shstrndx * e_shentsize
    shstr_off = read_u64(elf, shstr_e + 24)
    shstr_sz = read_u64(elf, shstr_e + 32)
    if shstr_off + shstr_sz > len(elf):
        raise ValueError("shstrtab out of bounds")

    cur_end = e_shoff + e_shnum * e_shentsize
    for i in range(e_shnum):
        e = e_shoff + i * e_shentsize
        sh_type = read_u32(elf, e + 4)
        off = read_u64(elf, e + 24)
        sz = 0 if sh_type == 8 else read_u64(elf, e + 32)
        if off + sz > cur_end:
            cur_end = off + sz
    if len(elf) > cur_end:
        cur_end = len(elf)
    cs_off = align_up(cur_end, PAGE_SIZE)

    new_shstr = bytearray(elf[shstr_off : shstr_off + shstr_sz])
    new_shstr += CODESIGN_NAME
    new_shstr_sz = len(new_shstr)
    cs_shname = shstr_sz

    new_shstr_off = cs_off + PAGE_SIZE
    new_sht_off = align_up(new_shstr_off + new_shstr_sz, 8)
    new_shnum = e_shnum + 1
    new_total = new_sht_off + new_shnum * e_shentsize

    buf = bytearray(new_total)
    copy_len = min(len(elf), new_total, cs_off)
    buf[0:copy_len] = elf[0:copy_len]

    buf[new_shstr_off : new_shstr_off + new_shstr_sz] = new_shstr
    buf[new_sht_off : new_sht_off + e_shnum * e_shentsize] = elf[
        e_shoff : e_shoff + e_shnum * e_shentsize
    ]

    cs_e = new_sht_off + e_shnum * e_shentsize
    write_u32(buf, cs_e + 0, cs_shname)
    write_u32(buf, cs_e + 4, 1)
    write_u64(buf, cs_e + 24, cs_off)
    write_u64(buf, cs_e + 32, PAGE_SIZE)
    write_u64(buf, cs_e + 48, PAGE_SIZE)

    shstr_e_new = new_sht_off + e_shstrndx * e_shentsize
    write_u64(buf, shstr_e_new + 24, new_shstr_off)
    write_u64(buf, shstr_e_new + 32, new_shstr_sz)

    write_u64(buf, E_SHOFF, new_sht_off)
    write_u16(buf, E_SHNUM, new_shnum)

    return bytes(buf), cs_off


def merkle_root_hash(data: bytes, cs_off: int, cs_len: int) -> tuple[bytes, bytes]:
    if len(data) == 0:
        return sha256(bytes(PAGE_SIZE)), b""

    npages = (len(data) + PAGE_SIZE - 1) // PAGE_SIZE
    cs_page_begin = cs_off // PAGE_SIZE
    cs_page_end = (cs_off + cs_len + PAGE_SIZE - 1) // PAGE_SIZE

    hashes = bytearray()
    for i in range(npages):
        if cs_len > 0 and cs_page_begin <= i < cs_page_end:
            hashes += bytes(HASH_OUT)
            continue
        page = data[i * PAGE_SIZE : (i + 1) * PAGE_SIZE]
        if len(page) < PAGE_SIZE:
            page = page + bytes(PAGE_SIZE - len(page))
        hashes += sha256(page)

    if npages == 1:
        return bytes(hashes[:HASH_OUT]), b""

    cur = bytes(hashes)
    mid = bytearray()
    while len(cur) > PAGE_SIZE:
        nxt = bytearray()
        for i in range(0, len(cur), PAGE_SIZE):
            page = cur[i : i + PAGE_SIZE]
            if len(page) < PAGE_SIZE:
                page = page + bytes(PAGE_SIZE - len(page))
            nxt += sha256(page)
        if len(nxt) > PAGE_SIZE:
            mid += nxt
        cur = bytes(nxt)
    return sha256(cur + bytes(PAGE_SIZE - len(cur))), bytes(mid)


def build_descriptor(sign_size: int, file_size: int, root: bytes, flags: int) -> bytes:
    d = bytearray(DESC_SIZE)
    d[0] = 1
    d[1] = 1
    d[2] = 12
    d[3] = 0
    d[4:8] = sign_size.to_bytes(4, "little")
    d[8:16] = file_size.to_bytes(8, "little")
    d[16 : 16 + 32] = root
    d[112:116] = flags.to_bytes(4, "little")
    d[255] = 3
    return bytes(d)


def sign_elf(elf: bytes, force: bool) -> bytes:
    if len(elf) < 64 or elf[:4] != b"\x7fELF" or elf[4] != 2:
        raise ValueError("not ELF64")

    buf = bytearray(elf)
    if has_codesign_section(buf):
        if not force:
            raise ValueError("already has a .codesign section; strip first or use --force")
        buf = strip_codesign(buf)[1]

    tmp, cs_off = inject_codesign_section(bytes(buf))
    file_size = len(tmp)

    root, mid = merkle_root_hash(tmp, cs_off, PAGE_SIZE)

    desc_for_digest = build_descriptor(0, file_size, root, FLAG_SELF_SIGN)
    signature = sha256(desc_for_digest)
    assert len(signature) == HASH_OUT
    desc_on_disk = build_descriptor(32, file_size, root, FLAG_SELF_SIGN)

    payload = bytearray()
    payload += FS_VERITY_DESCRIPTOR_TYPE.to_bytes(4, "little")
    payload += (DESC_SIZE + HASH_OUT).to_bytes(4, "little")
    payload += desc_on_disk
    payload += signature

    tmp = bytearray(tmp)
    tmp[cs_off : cs_off + len(payload)] = payload
    tail = mid[: PAGE_SIZE - len(payload)]
    tmp[cs_off + len(payload) : cs_off + len(payload) + len(tail)] = tail
    return bytes(tmp)


def check_selfsign(elf: bytes) -> tuple[bool, str | None]:
    try:
        e_shoff, e_shentsize, e_shnum, e_shstrndx = parse_elf_header(elf)
    except ValueError:
        return False, "not ELF64"

    cs_entry_off = find_section_by_name(
        elf, e_shoff, e_shentsize, e_shnum, e_shstrndx, CODESIGN_NAME
    )
    if cs_entry_off < 0:
        return False, "no .codesign section"
    cs_off = read_u64(elf, cs_entry_off + 24)
    cs_size = read_u64(elf, cs_entry_off + 32)
    payload_len = 8 + DESC_SIZE + HASH_OUT
    if cs_size < payload_len or cs_off + payload_len > len(elf):
        return False, "bad ElfSignInfo header"

    if (
        read_u32(elf, cs_off) != FS_VERITY_DESCRIPTOR_TYPE
        or read_u32(elf, cs_off + 4) != DESC_SIZE + HASH_OUT
    ):
        return False, "bad ElfSignInfo header"

    desc = elf[cs_off + 8 : cs_off + 8 + DESC_SIZE]
    sig = elf[cs_off + 8 + DESC_SIZE : cs_off + payload_len]

    if desc[0] != 1 or desc[1] != 1 or desc[2] != 12 or desc[255] != 3:
        return False, "unsupported descriptor fields"

    if read_u32(desc, 4) != HASH_OUT:
        return False, "signSize mismatch"
    if read_u64(desc, 8) != len(elf):
        return False, "fileSize mismatch"

    root, _mid = merkle_root_hash(elf, cs_off, PAGE_SIZE)
    if desc[16 : 16 + HASH_OUT] != root:
        return False, "merkle root mismatch"

    desc0 = bytearray(desc)
    desc0[4:8] = bytes(4)
    if sig != sha256(bytes(desc0)):
        return False, "signature mismatch"

    return True, None


def sign_file_atomic(path: str | os.PathLike, force: bool = True) -> None:
    path_str = str(path)
    with open(path_str, "rb") as f:
        raw = f.read()
    signed = sign_elf(raw, force)

    mode = None
    try:
        mode = os.stat(path_str).st_mode & 0o7777
    except OSError:
        pass

    tmp_path = f"{path_str}.ohos-signing.{os.getpid()}.tmp"
    try:
        os.remove(tmp_path)
    except OSError:
        pass
    with open(tmp_path, "wb") as f:
        f.write(signed)
    if mode is not None:
        os.chmod(tmp_path, mode)
    os.replace(tmp_path, path_str)


def sign_directory(root_dir: str | os.PathLike, force: bool = True) -> int:
    """Recursively self-sign all ELF64 executables and shared libraries in root_dir."""
    root = Path(root_dir)
    count = 0
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            with path.open("rb") as f:
                header = f.read(64)
        except OSError:
            continue
        if not is_signable_elf_header(header):
            continue
        sign_file_atomic(path, force=force)
        count += 1
    return count
