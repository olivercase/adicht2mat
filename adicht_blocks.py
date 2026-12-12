"""Decode Blocks_0 of an .adicht (format v29) into int16 channel arrays. Derived from decompiled
BlockDataBase::ReadBlobHeader, Pack::UnpackBytes (PackBits RLE), DataMunger<Int16>::Unmunge/UnmungeBlock."""
import struct, numpy as np
def unpack_bytes(src, off, n):
    out = bytearray(); p = off
    while len(out) < n:
        c = src[p]; c = c - 256 if c > 127 else c
        if c < 0: out += bytes([src[p + 1]]) * (1 - c); p += 2
        else: out += src[p + 1:p + 2 + c]; p += 2 + c
    return bytes(out[:n])
def unmunge(tmp, nsamp, bitorder=0):
    G = (nsamp + 31) >> 5
    w = np.frombuffer(tmp, '<u4', G * 17).reshape(17, G)           # plane k, group g
    bits = ((w[:, :, None] >> np.arange(32, dtype=np.uint32)) & 1).astype(np.uint64)   # [k,g,j]
    k = np.arange(17, dtype=np.uint64) if bitorder == 0 else np.arange(16, -1, -1, dtype=np.uint64)
    v = (bits << k[:, None, None]).sum(0).reshape(-1)[:nsamp].astype(np.int64)          # sample = g*32+j
    d = np.where(v & 1, -(v >> 1), v >> 1)
    return np.cumsum(d).astype(np.int16)    # int32 accumulator truncated to int16 on store
def blobs(bl):
    p = 4
    while p + 16 <= len(bl):
        n, ck, m, fl = struct.unpack_from('<iiiI', bl, p); assert n + m == 0
        yield p, n, ck, fl; p += 16 + n - 12
def decode_blob(bl, p, n, fl, bitorder=0):
    if fl & 0x80000000 and (fl & 0xff00) == 0x100 and (fl & 0xff) != 4:   # raw int16 (flags 0x80000100)
        return np.frombuffer(bl, '<i2', (n - 12) // 2, p + 16).copy()
    unp = struct.unpack_from('<I', bl, p + 16)[0]; ns = unp // 2
    tmp = unpack_bytes(bl, p + 20, ((ns + 31) >> 5) * 68)
    return unmunge(tmp, ns, bitorder)
