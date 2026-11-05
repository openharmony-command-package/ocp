/*
 * Copyright (C) 2026 hqzing
 * SPDX-License-Identifier: 0BSD
 * Repository: https://github.com/hqzing/ohos-selfsign
 *
 * Licensed under the BSD Zero Clause License.
 *
 * Native ELF64 .codesign self-signing binary embedded in OCP (ocp-sign / binary-sign-tool).
 */

#define _DEFAULT_SOURCE
#include <dirent.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

typedef struct {
    uint32_t state[8];
    uint64_t bitlen;
    uint8_t  buf[64];
    size_t   buflen;
} SHA256_CTX;

static const uint32_t SHA256_K[64] = {
    0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
    0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
    0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
    0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
    0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
    0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
    0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
    0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2
};

#define ROTR32(x,n) (((x) >> (n)) | ((x) << (32 - (n))))
#define SHA_BIG_S0(x) (ROTR32(x,2)  ^ ROTR32(x,13) ^ ROTR32(x,22))
#define SHA_BIG_S1(x) (ROTR32(x,6)  ^ ROTR32(x,11) ^ ROTR32(x,25))
#define SHA_SMALL_S0(x) (ROTR32(x,7) ^ ROTR32(x,18) ^ ((x) >> 3))
#define SHA_SMALL_S1(x) (ROTR32(x,17) ^ ROTR32(x,19) ^ ((x) >> 10))
#define SHA_CH(e,f,g)  (((e) & (f)) ^ ((~(e)) & (g)))
#define SHA_MAJ(a,b,c) (((a) & (b)) ^ ((a) & (c)) ^ ((b) & (c)))

static void sha256_init(SHA256_CTX *c) {
    c->bitlen = 0; c->buflen = 0;
    c->state[0]=0x6a09e667; c->state[1]=0xbb67ae85; c->state[2]=0x3c6ef372; c->state[3]=0xa54ff53a;
    c->state[4]=0x510e527f; c->state[5]=0x9b05688c; c->state[6]=0x1f83d9ab; c->state[7]=0x5be0cd19;
}

static void sha256_block(SHA256_CTX *c, const uint8_t *p) {
    uint32_t w[64];
    uint32_t a, b, cc, d, e, f, g, h, t1, t2;
    int i;
    for (i = 0; i < 16; i++) {
        w[i] = ((uint32_t)p[i*4]) << 24 | ((uint32_t)p[i*4+1]) << 16
             | ((uint32_t)p[i*4+2]) << 8 | ((uint32_t)p[i*4+3]);
    }
    for (; i < 64; i++) {
        w[i] = SHA_SMALL_S1(w[i-2]) + w[i-7] + SHA_SMALL_S0(w[i-15]) + w[i-16];
    }
    a = c->state[0]; b = c->state[1]; cc = c->state[2]; d = c->state[3];
    e = c->state[4]; f = c->state[5]; g = c->state[6]; h = c->state[7];
    for (i = 0; i < 64; i++) {
        t1 = h + SHA_BIG_S1(e) + SHA_CH(e, f, g) + SHA256_K[i] + w[i];
        t2 = SHA_BIG_S0(a) + SHA_MAJ(a, b, cc);
        h = g; g = f; f = e; e = d + t1; d = cc; cc = b; b = a; a = t1 + t2;
    }
    c->state[0] += a; c->state[1] += b; c->state[2] += cc; c->state[3] += d;
    c->state[4] += e; c->state[5] += f; c->state[6] += g; c->state[7] += h;
}

static void sha256_update(SHA256_CTX *c, const uint8_t *data, size_t len) {
    c->bitlen += (uint64_t)len * 8;
    while (len--) {
        c->buf[c->buflen++] = *data++;
        if (c->buflen == 64) { sha256_block(c, c->buf); c->buflen = 0; }
    }
}

static void sha256_final(SHA256_CTX *c, uint8_t out[32]) {
    uint64_t bits = c->bitlen;
    size_t i = c->buflen;
    c->buf[i++] = 0x80;
    if (i > 56) { while (i < 64) c->buf[i++] = 0; sha256_block(c, c->buf); i = 0; }
    while (i < 56) c->buf[i++] = 0;
    for (i = 0; i < 8; i++) c->buf[56 + i] = (uint8_t)(bits >> (56 - 8*i));
    sha256_block(c, c->buf);
    for (i = 0; i < 8; i++) {
        out[i*4]   = (uint8_t)(c->state[i] >> 24);
        out[i*4+1] = (uint8_t)(c->state[i] >> 16);
        out[i*4+2] = (uint8_t)(c->state[i] >> 8);
        out[i*4+3] = (uint8_t)(c->state[i]);
    }
}

static void sha256(const uint8_t *data, size_t len, uint8_t out[32]) {
    SHA256_CTX c; sha256_init(&c); sha256_update(&c, data, len); sha256_final(&c, out);
}

static uint16_t read_u16(const uint8_t *p, size_t len, size_t off) {
    uint16_t v = 0;
    if (off + 2 <= len) { uint8_t b[2]; memcpy(b, p + off, 2); v = (uint16_t)b[0] | ((uint16_t)b[1] << 8); }
    return v;
}
static uint32_t read_u32(const uint8_t *p, size_t len, size_t off) {
    uint32_t v = 0;
    if (off + 4 <= len) { uint8_t b[4]; memcpy(b, p + off, 4);
        v = (uint32_t)b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24); }
    return v;
}
static uint64_t read_u64(const uint8_t *p, size_t len, size_t off) {
    uint64_t v = 0;
    if (off + 8 <= len) { uint8_t b[8]; memcpy(b, p + off, 8);
        for (int i = 0; i < 8; i++) v |= (uint64_t)b[i] << (8 * i); }
    return v;
}
static void write_u16(uint8_t *p, size_t off, uint16_t v) {
    p[off] = v & 0xff; p[off+1] = (v >> 8) & 0xff;
}
static void write_u32(uint8_t *p, size_t off, uint32_t v) {
    p[off]=v&0xff; p[off+1]=(v>>8)&0xff; p[off+2]=(v>>16)&0xff; p[off+3]=(v>>24)&0xff;
}
static void write_u64(uint8_t *p, size_t off, uint64_t v) {
    for (int i = 0; i < 8; i++) p[off+i] = (uint8_t)(v >> (8 * i));
}

static uint64_t align_up(uint64_t v, uint64_t a) { return ((v + a - 1) / a) * a; }

static const size_t DESC_SIZE = 256;
static const size_t PAGE_SIZE = 4096;
static const uint32_t FLAG_SELF_SIGN = 0x10;
static const uint32_t FS_VERITY_DESCRIPTOR_TYPE = 1;

static const size_t E_TYPE = 0x10;
static const size_t E_SHOFF = 0x28;
static const size_t E_SHENTSIZE = 0x3a;
static const size_t E_SHNUM = 0x3c;
static const size_t E_SHSTRNDX = 0x3e;

static const char CODESIGN_NAME[10] = ".codesign\0";

static const char *parse_elf_header_check(const uint8_t *elf, size_t elf_len,
                                          uint64_t *e_shoff, uint16_t *e_shentsize,
                                          uint16_t *e_shnum, uint16_t *e_shstrndx) {
    if (elf_len < 64 || memcmp(elf, "\x7f""ELF", 4) != 0 || elf[4] != 2) {
        return "not ELF64";
    }
    uint64_t shoff = read_u64(elf, elf_len, E_SHOFF);
    uint16_t shentsize = read_u16(elf, elf_len, E_SHENTSIZE);
    uint16_t shnum = read_u16(elf, elf_len, E_SHNUM);
    uint16_t shstrndx = read_u16(elf, elf_len, E_SHSTRNDX);
    if (shentsize < 64 || shoff == 0 || shnum == 0 || (uint64_t)shstrndx >= (uint64_t)shnum) {
        return "ELF has no usable section header table";
    }
    if (shoff > elf_len || shnum > (elf_len - shoff) / shentsize) {
        return "section header table out of bounds";
    }
    *e_shoff = shoff;
    *e_shentsize = shentsize;
    *e_shnum = shnum;
    *e_shstrndx = shstrndx;
    return NULL;
}

static int parse_elf_header(const uint8_t *elf, size_t elf_len,
                            uint64_t *e_shoff, uint16_t *e_shentsize,
                            uint16_t *e_shnum, uint16_t *e_shstrndx) {
    const char *err = parse_elf_header_check(elf, elf_len, e_shoff, e_shentsize,
                                             e_shnum, e_shstrndx);
    if (err) {
        fprintf(stderr, "error: %s\n", err);
        return -1;
    }
    return 0;
}

static int64_t find_section_by_name(const uint8_t *elf, size_t elf_len,
                                    uint64_t e_shoff, uint16_t e_shentsize,
                                    uint16_t e_shnum, uint16_t e_shstrndx,
                                    const char *name) {
    size_t name_len = strlen(name) + 1;
    size_t shstr_e = (size_t)e_shoff + (size_t)e_shstrndx * e_shentsize;
    uint64_t shstr_off = read_u64(elf, elf_len, shstr_e + 24);
    uint64_t shstr_sz = read_u64(elf, elf_len, shstr_e + 32);
    if (shstr_off > elf_len || shstr_sz > elf_len - shstr_off) return -1;
    for (uint16_t i = 0; i < e_shnum; i++) {
        size_t e = (size_t)e_shoff + (size_t)i * e_shentsize;
        uint32_t name_off = read_u32(elf, elf_len, e);
        if ((uint64_t)name_off + name_len <= shstr_sz) {
            if (memcmp(elf + shstr_off + name_off, name, name_len) == 0) {
                return (int64_t)e;
            }
        }
    }
    return -1;
}

static int has_codesign_section(const uint8_t *elf, size_t elf_len) {
    uint64_t e_shoff; uint16_t e_shentsize, e_shnum, e_shstrndx;
    if (parse_elf_header(elf, elf_len, &e_shoff, &e_shentsize, &e_shnum, &e_shstrndx) < 0) return 0;
    return find_section_by_name(elf, elf_len, e_shoff, e_shentsize, e_shnum,
                                e_shstrndx, CODESIGN_NAME) >= 0 ? 1 : 0;
}

static uint16_t new_shstrndx(uint16_t old_shstrndx, size_t cs_idx) {
    return cs_idx < old_shstrndx ? (uint16_t)(old_shstrndx - 1) : old_shstrndx;
}

static int strip_codesign(uint8_t **buf, size_t *buf_len) {
    uint8_t *elf = *buf;
    size_t elf_len = *buf_len;
    uint64_t e_shoff; uint16_t e_shentsize, e_shnum, e_shstrndx;
    if (parse_elf_header(elf, elf_len, &e_shoff, &e_shentsize, &e_shnum, &e_shstrndx) < 0) return -1;

    int64_t cs_entry_off = find_section_by_name(elf, elf_len, e_shoff, e_shentsize,
                                                e_shnum, e_shstrndx, CODESIGN_NAME);
    if (cs_entry_off < 0) return 0;
    size_t cs_idx = ((size_t)cs_entry_off - (size_t)e_shoff) / e_shentsize;

    size_t shstr_e = (size_t)e_shoff + (size_t)e_shstrndx * e_shentsize;
    size_t shstr_off = (size_t)read_u64(elf, elf_len, shstr_e + 24);
    size_t shstr_sz = (size_t)read_u64(elf, elf_len, shstr_e + 32);
    if (shstr_off > elf_len || shstr_sz > elf_len - shstr_off) {
        fprintf(stderr, "error: shstrtab out of bounds\n");
        return -1;
    }

    uint32_t cs_name_off = read_u32(elf, elf_len, (size_t)cs_entry_off);
    size_t cs_name_len = sizeof(CODESIGN_NAME);
    size_t new_shstr_sz = shstr_sz;
    uint8_t *new_shstr = malloc(shstr_sz);
    if (!new_shstr) { fprintf(stderr, "error: out of memory\n"); return -1; }
    memcpy(new_shstr, elf + shstr_off, shstr_sz);
    if (cs_name_off + cs_name_len <= shstr_sz) {
        memmove(new_shstr + cs_name_off, new_shstr + cs_name_off + cs_name_len,
                shstr_sz - cs_name_off - cs_name_len);
        new_shstr_sz -= cs_name_len;
    }

    uint16_t new_shnum = e_shnum - 1;
    size_t new_sht_bytes = (size_t)new_shnum * e_shentsize;
    uint8_t *new_sht = malloc(new_sht_bytes);
    if (!new_sht) { free(new_shstr); fprintf(stderr, "error: out of memory\n"); return -1; }
    size_t dst = 0;
    for (uint16_t i = 0; i < e_shnum; i++) {
        if (i == cs_idx) continue;
        memcpy(new_sht + dst, elf + (size_t)e_shoff + (size_t)i * e_shentsize, e_shentsize);
        dst += e_shentsize;
    }

    size_t cs_sec_off = (size_t)read_u64(elf, elf_len, (size_t)cs_entry_off + 24);
    size_t keep_len = cs_sec_off < elf_len ? cs_sec_off : elf_len;
    size_t new_shstr_off = keep_len;
    size_t new_sht_off = (size_t)align_up(new_shstr_off + new_shstr_sz, 8);
    size_t new_total = new_sht_off + new_sht_bytes;

    uint8_t *out = calloc(1, new_total ? new_total : 1);
    if (!out) { free(new_shstr); free(new_sht); fprintf(stderr, "error: out of memory\n"); return -1; }
    if (keep_len) memcpy(out, elf, keep_len);
    memcpy(out + new_shstr_off, new_shstr, new_shstr_sz);
    memcpy(out + new_sht_off, new_sht, new_sht_bytes);
    free(new_shstr);
    free(new_sht);

    size_t shstr_entry_off_in_new = (size_t)new_shstrndx(e_shstrndx, cs_idx) * e_shentsize;
    write_u64(out, new_sht_off + shstr_entry_off_in_new + 24, new_shstr_off);
    write_u64(out, new_sht_off + shstr_entry_off_in_new + 32, new_shstr_sz);

    for (uint16_t i = 0; i < new_shnum; i++) {
        size_t e = new_sht_off + (size_t)i * e_shentsize;
        uint32_t noff = read_u32(out, new_total, e);
        if (noff > cs_name_off) write_u32(out, e, noff - (uint32_t)cs_name_len);
    }

    write_u64(out, E_SHOFF, new_sht_off);
    write_u16(out, E_SHNUM, new_shnum);
    if (cs_idx < e_shstrndx) write_u16(out, E_SHSTRNDX, e_shstrndx - 1);

    free(*buf);
    *buf = out;
    *buf_len = new_total;
    return 1;
}

static int inject_codesign_section(const uint8_t *elf, size_t elf_len,
                                   uint8_t **out, size_t *out_len,
                                   uint64_t *cs_off_out) {
    uint64_t e_shoff; uint16_t e_shentsize, e_shnum, e_shstrndx;
    if (parse_elf_header(elf, elf_len, &e_shoff, &e_shentsize, &e_shnum, &e_shstrndx) < 0) return -1;

    size_t shstr_e = (size_t)e_shoff + (size_t)e_shstrndx * e_shentsize;
    uint64_t shstr_off = read_u64(elf, elf_len, shstr_e + 24);
    uint64_t shstr_sz = read_u64(elf, elf_len, shstr_e + 32);
    if (shstr_off > elf_len || shstr_sz > elf_len - shstr_off) {
        fprintf(stderr, "error: shstrtab out of bounds\n");
        return -1;
    }

    uint64_t cur_end = e_shoff + (uint64_t)e_shnum * e_shentsize;
    for (uint16_t i = 0; i < e_shnum; i++) {
        size_t e = (size_t)e_shoff + (size_t)i * e_shentsize;
        uint32_t sh_type = read_u32(elf, elf_len, e + 4);
        uint64_t off = read_u64(elf, elf_len, e + 24);
        uint64_t sz = sh_type == 8 ? 0 : read_u64(elf, elf_len, e + 32);
        if (off + sz > cur_end) cur_end = off + sz;
    }
    if (elf_len > cur_end) cur_end = elf_len;
    uint64_t cs_off = align_up(cur_end, PAGE_SIZE);

    size_t name_len = sizeof(CODESIGN_NAME);
    size_t new_shstr_sz = (size_t)shstr_sz + name_len;
    uint8_t *new_shstr = malloc(new_shstr_sz);
    if (!new_shstr) { fprintf(stderr, "error: out of memory\n"); return -1; }
    memcpy(new_shstr, elf + shstr_off, (size_t)shstr_sz);
    memcpy(new_shstr + shstr_sz, CODESIGN_NAME, name_len);
    uint32_t cs_shname = (uint32_t)shstr_sz;

    uint64_t new_shstr_off = cs_off + PAGE_SIZE;
    uint64_t new_sht_off = align_up(new_shstr_off + new_shstr_sz, 8);
    uint16_t new_shnum = e_shnum + 1;
    size_t new_total = (size_t)new_sht_off + (size_t)new_shnum * e_shentsize;

    uint8_t *buf = calloc(1, new_total);
    if (!buf) { free(new_shstr); fprintf(stderr, "error: out of memory\n"); return -1; }

    size_t copy_len = elf_len < new_total ? elf_len : new_total;
    if (copy_len > cs_off) copy_len = (size_t)cs_off;
    if (copy_len) memcpy(buf, elf, copy_len);

    memcpy(buf + new_shstr_off, new_shstr, new_shstr_sz);
    memcpy(buf + new_sht_off, elf + (size_t)e_shoff, (size_t)e_shnum * e_shentsize);
    free(new_shstr);

    size_t cs_e = (size_t)new_sht_off + (size_t)e_shnum * e_shentsize;
    write_u32(buf, cs_e + 0, cs_shname);
    write_u32(buf, cs_e + 4, 1);
    write_u64(buf, cs_e + 24, cs_off);
    write_u64(buf, cs_e + 32, PAGE_SIZE);
    write_u64(buf, cs_e + 48, PAGE_SIZE);

    size_t shstr_e_new = (size_t)new_sht_off + (size_t)e_shstrndx * e_shentsize;
    write_u64(buf, shstr_e_new + 24, new_shstr_off);
    write_u64(buf, shstr_e_new + 32, new_shstr_sz);

    write_u64(buf, E_SHOFF, new_sht_off);
    write_u16(buf, E_SHNUM, new_shnum);

    *out = buf;
    *out_len = new_total;
    *cs_off_out = cs_off;
    return 0;
}

static void merkle_root_hash(const uint8_t *data, size_t len,
                             uint64_t cs_off, uint64_t cs_len,
                             uint8_t root[32],
                             uint8_t **mid_out, size_t *mid_len_out) {
    const size_t PAGE = 4096, H = 32;
    uint8_t page[PAGE];
    uint8_t *mid = NULL;
    size_t mid_len = 0;
    *mid_out = NULL;
    *mid_len_out = 0;
    if (len == 0) {
        memset(page, 0, PAGE); sha256(page, PAGE, root); return;
    }
    size_t npages = (len + PAGE - 1) / PAGE;
    uint8_t *cur = malloc(npages * H);
    size_t cs_page_begin = (size_t)(cs_off / PAGE);
    size_t cs_page_end   = (size_t)((cs_off + cs_len + PAGE - 1) / PAGE);
    for (size_t i = 0; i < npages; i++) {
        if (cs_len > 0 && i >= cs_page_begin && i < cs_page_end) {
            memset(cur + i * H, 0, H);
            continue;
        }
        memset(page, 0, PAGE);
        size_t off = i * PAGE;
        size_t n = (off + PAGE <= len) ? PAGE : (len - off);
        memcpy(page, data + off, n);
        sha256(page, PAGE, cur + i * H);
    }
    if (npages == 1) { memcpy(root, cur, H); free(cur); return; }
    size_t ncur = npages;
    while (ncur * H > PAGE) {
        size_t packed = ncur * H;
        size_t next_pages = (packed + PAGE - 1) / PAGE;
        uint8_t *next = malloc(next_pages * H);
        for (size_t i = 0; i < next_pages; i++) {
            memset(page, 0, PAGE);
            size_t off = i * PAGE;
            size_t n = (off + PAGE <= packed) ? PAGE : (packed - off);
            memcpy(page, cur + off, n);
            sha256(page, PAGE, next + i * H);
        }
        if (next_pages * H > PAGE) {
            uint8_t *grown = realloc(mid, mid_len + next_pages * H);
            if (grown) {
                mid = grown;
                memcpy(mid + mid_len, next, next_pages * H);
                mid_len += next_pages * H;
            }
        }
        free(cur);
        cur = next; ncur = next_pages;
    }
    memset(page, 0, PAGE);
    memcpy(page, cur, ncur * H);
    sha256(page, PAGE, root);
    free(cur);
    *mid_out = mid;
    *mid_len_out = mid_len;
}

static void build_descriptor(uint8_t *out,
                             uint32_t sign_size, uint64_t file_size,
                             const uint8_t root[32], uint32_t flags) {
    memset(out, 0, 256);
    out[0] = 1;
    out[1] = 1;
    out[2] = 12;
    out[3] = 0;
    write_u32(out, 4, sign_size);
    write_u64(out, 8, file_size);
    memcpy(out + 16, root, 32);
    write_u32(out, 112, flags);
    out[255] = 3;
}

static int sign_elf(const uint8_t *elf, size_t elf_len, int force,
                    uint8_t **out, size_t *out_len) {
    if (elf_len < 64 || memcmp(elf, "\x7f""ELF", 4) != 0 || elf[4] != 2) {
        fprintf(stderr, "error: not ELF64\n");
        return -1;
    }
    uint8_t *buf = malloc(elf_len ? elf_len : 1);
    if (!buf) { fprintf(stderr, "error: out of memory\n"); return -1; }
    memcpy(buf, elf, elf_len);
    size_t buf_len = elf_len;
    int cleaned = 0;
    if (has_codesign_section(buf, buf_len)) {
        if (!force) {
            free(buf);
            fprintf(stderr, "error: already has a .codesign section; strip first or use --force\n");
            return 1;
        }
        cleaned = strip_codesign(&buf, &buf_len);
        if (cleaned < 0) { free(buf); return -1; }
    }

    uint8_t *tmp = NULL; size_t tmp_len = 0; uint64_t cs_off = 0;
    if (inject_codesign_section(buf, buf_len, &tmp, &tmp_len, &cs_off) < 0) {
        free(buf); return -1;
    }
    free(buf);

    uint8_t root[32];
    uint8_t *mid = NULL; size_t mid_len = 0;
    merkle_root_hash(tmp, tmp_len, cs_off, PAGE_SIZE, root, &mid, &mid_len);

    uint8_t desc_for_digest[256];
    build_descriptor(desc_for_digest, 0, (uint64_t)tmp_len, root, FLAG_SELF_SIGN);

    uint8_t signature[32];
    sha256(desc_for_digest, DESC_SIZE, signature);

    uint8_t desc_on_disk[256];
    build_descriptor(desc_on_disk, 32, (uint64_t)tmp_len, root, FLAG_SELF_SIGN);

    uint8_t payload[8 + 256 + 32];
    write_u32(payload, 0, FS_VERITY_DESCRIPTOR_TYPE);
    write_u32(payload, 4, (uint32_t)(DESC_SIZE + 32));
    memcpy(payload + 8, desc_on_disk, DESC_SIZE);
    memcpy(payload + 8 + DESC_SIZE, signature, 32);

    if (cs_off + sizeof(payload) > tmp_len) { free(mid); free(tmp); return -1; }
    memcpy(tmp + cs_off, payload, sizeof(payload));
    size_t tail = mid_len;
    if (tail > PAGE_SIZE - sizeof(payload)) tail = PAGE_SIZE - sizeof(payload);
    if (tail) memcpy(tmp + cs_off + sizeof(payload), mid, tail);
    free(mid);

    *out = tmp;
    *out_len = tmp_len;
    (void)cleaned;
    return 0;
}

static int check_selfsign(const uint8_t *elf, size_t elf_len, const char **reason) {
    *reason = NULL;
    uint64_t e_shoff; uint16_t e_shentsize, e_shnum, e_shstrndx;
    if (parse_elf_header_check(elf, elf_len, &e_shoff, &e_shentsize,
                               &e_shnum, &e_shstrndx) != NULL) {
        *reason = "not ELF64"; return 0;
    }

    int64_t cs_entry_off = find_section_by_name(elf, elf_len, e_shoff, e_shentsize,
                                                e_shnum, e_shstrndx, CODESIGN_NAME);
    if (cs_entry_off < 0) { *reason = "no .codesign section"; return 0; }
    uint64_t cs_off = read_u64(elf, elf_len, (size_t)cs_entry_off + 24);
    uint64_t cs_size = read_u64(elf, elf_len, (size_t)cs_entry_off + 32);
    const size_t payload_len = 8 + DESC_SIZE + 32;
    if (cs_size < payload_len || cs_off > elf_len || payload_len > elf_len - cs_off) {
        *reason = "bad ElfSignInfo header"; return 0;
    }

    if (read_u32(elf, elf_len, (size_t)cs_off) != FS_VERITY_DESCRIPTOR_TYPE ||
        read_u32(elf, elf_len, (size_t)cs_off + 4) != (uint32_t)(DESC_SIZE + 32)) {
        *reason = "bad ElfSignInfo header"; return 0;
    }

    const uint8_t *desc = elf + cs_off + 8;
    const uint8_t *sig = elf + cs_off + 8 + DESC_SIZE;

    if (desc[0] != 1 || desc[1] != 1 || desc[2] != 12 || desc[255] != 3) {
        *reason = "unsupported descriptor fields"; return 0;
    }

    if (read_u32(desc, DESC_SIZE, 4) != 32) { *reason = "signSize mismatch"; return 0; }
    if (read_u64(desc, DESC_SIZE, 8) != (uint64_t)elf_len) {
        *reason = "fileSize mismatch"; return 0;
    }

    uint8_t root[32];
    uint8_t *mid = NULL; size_t mid_len = 0;
    merkle_root_hash(elf, elf_len, cs_off, PAGE_SIZE, root, &mid, &mid_len);
    free(mid);
    if (memcmp(desc + 16, root, 32) != 0) { *reason = "merkle root mismatch"; return 0; }

    uint8_t desc0[256];
    memcpy(desc0, desc, DESC_SIZE);
    memset(desc0 + 4, 0, 4);
    uint8_t expect[32];
    sha256(desc0, DESC_SIZE, expect);
    if (memcmp(sig, expect, 32) != 0) { *reason = "signature mismatch"; return 0; }

    return 1;
}

static int sign_file_atomic(const char *path, int force) {
    FILE *f = fopen(path, "rb");
    if (!f) { perror(path); return -1; }
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (sz < 0) { fclose(f); return -1; }
    uint8_t *raw = malloc(sz > 0 ? (size_t)sz : 1);
    if (!raw) { fclose(f); return -1; }
    if (sz > 0 && fread(raw, 1, (size_t)sz, f) != (size_t)sz) { free(raw); fclose(f); return -1; }
    fclose(f);

    uint8_t *signed_buf = NULL; size_t signed_len = 0;
    int rc = sign_elf(raw, (size_t)sz, force, &signed_buf, &signed_len);
    free(raw);
    if (rc != 0) return rc;

    struct stat st;
    mode_t mode = 0;
    if (stat(path, &st) == 0) mode = st.st_mode & 07777;

    char tmp_path[4096];
    snprintf(tmp_path, sizeof(tmp_path), "%s.ohos-signing.%ld.tmp",
             path, (long)getpid());
    remove(tmp_path);
    f = fopen(tmp_path, "wb");
    if (!f) { free(signed_buf); perror(tmp_path); return -1; }
    if (signed_len && fwrite(signed_buf, 1, signed_len, f) != signed_len) {
        fclose(f); remove(tmp_path); free(signed_buf); return -1;
    }
    fclose(f);
    if (mode) chmod(tmp_path, mode);
    if (rename(tmp_path, path) != 0) {
        remove(tmp_path); free(signed_buf); perror("rename"); return -1;
    }
    free(signed_buf);
    return 0;
}

static int is_signable_elf_file(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    uint8_t hdr[64];
    size_t n = fread(hdr, 1, sizeof(hdr), f);
    fclose(f);
    if (n < 64 || memcmp(hdr, "\x7f""ELF", 4) != 0 || hdr[4] != 2 || hdr[5] != 1) {
        return 0;
    }
    uint16_t elf_type = read_u16(hdr, sizeof(hdr), E_TYPE);
    return (elf_type == 2 || elf_type == 3) ? 1 : 0;
}

static int sign_directory_recursive(const char *dir_path, int force, size_t *signed_count) {
    DIR *dir = opendir(dir_path);
    if (!dir) { perror(dir_path); return -1; }
    struct dirent *entry;
    while ((entry = readdir(dir)) != NULL) {
        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) continue;
        if (strstr(entry->d_name, ".ohos-signing.") != NULL) continue;
        char child[4096];
        int written = snprintf(child, sizeof(child), "%s/%s", dir_path, entry->d_name);
        if (written < 0 || (size_t)written >= sizeof(child)) {
            closedir(dir);
            return -1;
        }
        struct stat st;
        if (lstat(child, &st) != 0) continue;
        if (S_ISLNK(st.st_mode)) continue;
        if (S_ISDIR(st.st_mode)) {
            if (sign_directory_recursive(child, force, signed_count) != 0) {
                closedir(dir);
                return -1;
            }
        } else if (S_ISREG(st.st_mode) && is_signable_elf_file(child)) {
            int rc = sign_file_atomic(child, force);
            if (rc != 0 && rc != 1) {
                closedir(dir);
                return -1;
            }
            (*signed_count)++;
        }
    }
    closedir(dir);
    return 0;
}

static int sign_in_to_out(const char *in_path, const char *out_path, int force) {
    if (strcmp(in_path, out_path) == 0) {
        int rc = sign_file_atomic(in_path, force);
        if (rc == 1) return 3;
        if (rc != 0) return 2;
        printf("selfsign ok: %s (in-place, %s)\n", in_path, force ? "force" : "append-only");
        return 0;
    }
    FILE *f = fopen(in_path, "rb");
    if (!f) { perror(in_path); return 2; }
    fseek(f, 0, SEEK_END); long sz = ftell(f); fseek(f, 0, SEEK_SET);
    if (sz < 0) { fclose(f); return 2; }
    uint8_t *raw = malloc(sz > 0 ? (size_t)sz : 1);
    if (!raw) { fclose(f); return 2; }
    if (sz > 0 && fread(raw, 1, (size_t)sz, f) != (size_t)sz) { free(raw); fclose(f); return 2; }
    fclose(f);
    uint8_t *signed_buf = NULL; size_t signed_len = 0;
    int rc = sign_elf(raw, (size_t)sz, force, &signed_buf, &signed_len);
    free(raw);
    if (rc == 1) return 3;
    if (rc != 0) return 2;
    struct stat st;
    mode_t mode = 0;
    if (stat(in_path, &st) == 0) mode = st.st_mode & 07777;
    FILE *o = fopen(out_path, "wb");
    if (!o) { free(signed_buf); perror(out_path); return 2; }
    if (signed_len && fwrite(signed_buf, 1, signed_len, o) != signed_len) { fclose(o); free(signed_buf); return 2; }
    fclose(o);
    if (mode) chmod(out_path, mode);
    free(signed_buf);
    printf("selfsign ok: %s -> %s (%zu bytes)\n", in_path, out_path, signed_len);
    return 0;
}

int main(int argc, char **argv) {
    /* Compatibility mode for OpenHarmony SDK `binary-sign-tool sign -inFile <in> -outFile <out> -selfSign 1` */
    if (argc >= 2 && strcmp(argv[1], "sign") == 0) {
        const char *in_path = NULL, *out_path = NULL;
        for (int i = 2; i < argc; i++) {
            if ((strcmp(argv[i], "-inFile") == 0 || strcmp(argv[i], "-in") == 0) && i + 1 < argc) {
                in_path = argv[++i];
            } else if ((strcmp(argv[i], "-outFile") == 0 || strcmp(argv[i], "-out") == 0) && i + 1 < argc) {
                out_path = argv[++i];
            } else if (strcmp(argv[i], "-selfSign") == 0 && i + 1 < argc) {
                ++i;
            }
        }
        if (!in_path) {
            fprintf(stderr, "usage: %s sign -inFile <input_elf> [-outFile <output_elf>] [-selfSign 1]\n", argv[0]);
            return 1;
        }
        if (!out_path) out_path = in_path;
        return sign_in_to_out(in_path, out_path, 1);
    }

    int force = 0, strip_only = 0, check_only = 0;
    const char *in_path = NULL, *out_path = NULL;
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--force") == 0 || strcmp(argv[i], "-f") == 0) force = 1;
        else if (strcmp(argv[i], "--strip") == 0) strip_only = 1;
        else if (strcmp(argv[i], "--check") == 0) check_only = 1;
        else if (!in_path) in_path = argv[i];
        else if (!out_path) out_path = argv[i];
        else { fprintf(stderr, "usage: %s <input_elf_or_dir> [output_elf] [--force] [--strip] [--check]\n", argv[0]); return 1; }
    }
    if (!in_path) {
        fprintf(stderr, "usage: %s <input_elf_or_dir> [output_elf] [--force] [--strip] [--check]\n", argv[0]);
        return 1;
    }

    struct stat st;
    if (!check_only && !strip_only && !out_path && stat(in_path, &st) == 0 && S_ISDIR(st.st_mode)) {
        size_t count = 0;
        if (sign_directory_recursive(in_path, 1, &count) != 0) {
            return 2;
        }
        printf("selfsign dir ok: %s (%zu ELF64 files)\n", in_path, count);
        return 0;
    }

    if (check_only) {
        if (force || strip_only || out_path) {
            fprintf(stderr, "usage: %s <input_elf> [--check]\n", argv[0]);
            return 1;
        }
        FILE *f = fopen(in_path, "rb");
        if (!f) { perror(in_path); return 2; }
        fseek(f, 0, SEEK_END); long sz = ftell(f); fseek(f, 0, SEEK_SET);
        if (sz < 0) { fclose(f); return 2; }
        uint8_t *raw = malloc(sz > 0 ? (size_t)sz : 1);
        if (!raw) { fclose(f); return 2; }
        if (sz > 0 && fread(raw, 1, (size_t)sz, f) != (size_t)sz) { free(raw); fclose(f); return 2; }
        fclose(f);
        const char *reason = NULL;
        int ok = check_selfsign(raw, (size_t)sz, &reason);
        free(raw);
        if (ok) { printf("check ok: %s\n", in_path); return 0; }
        fprintf(stderr, "check failed: %s (%s)\n", in_path, reason);
        return 1;
    }

    if (!out_path) out_path = in_path;

    if (strip_only) {
        uint8_t *raw = NULL; size_t raw_len = 0;
        FILE *f = fopen(in_path, "rb");
        if (!f) { perror(in_path); return 2; }
        fseek(f, 0, SEEK_END); long sz = ftell(f); fseek(f, 0, SEEK_SET);
        if (sz < 0) { fclose(f); return 2; }
        raw = malloc(sz > 0 ? (size_t)sz : 1);
        if (!raw) { fclose(f); return 2; }
        if (sz > 0 && fread(raw, 1, (size_t)sz, f) != (size_t)sz) { free(raw); fclose(f); return 2; }
        fclose(f);
        raw_len = (size_t)sz;
        int rc = strip_codesign(&raw, &raw_len);
        if (rc < 0) { free(raw); return 2; }
        if (rc == 0) { printf("no .codesign section to strip: %s\n", in_path); free(raw); return 0; }
        FILE *o = fopen(out_path, "wb");
        if (!o) { free(raw); perror(out_path); return 2; }
        if (raw_len && fwrite(raw, 1, raw_len, o) != raw_len) { fclose(o); free(raw); return 2; }
        fclose(o);
        free(raw);
        printf("strip ok: %s -> %s (%zu bytes)\n", in_path, out_path, raw_len);
        return 0;
    }

    return sign_in_to_out(in_path, out_path, force);
}
