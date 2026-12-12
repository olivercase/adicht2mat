"""Minimal reader for the ADInstruments compound container (format v29 as observed).
Derived from decompiled StorageAllocator::ClusterRead / ReadMapOnly / RootStorageInfo::ReadDiskInfo.
cluster c (c>=2) lives at file offset (c-2)*4096 + 0x200 ; chain table entry c = (next, prev|0x80000000)."""
import struct
CL = 4096; HDR = 0x200; BASE = 2
class Container:
    def __init__(self, path):
        self.f = open(path, 'rb'); self.f.seek(0); h = self.f.read(HDR)
        self.name = h[:0x36].decode('utf-16le').rstrip('\0'); self.version = struct.unpack_from('<I', h, 0x80)[0]
        assert self.version >= 0x16
        self.CL = 1 << struct.unpack_from('<I', h, 0x98)[0]
        self.count = struct.unpack_from('<I', h, 0x9c)[0]          # chain-table entries (0..count-1)
        self.table_cluster = struct.unpack_from('<I', h, 0xac)[0]  # first cluster of the chain table
        self.root_dir_cluster = struct.unpack_from('<I', h, 0x100)[0]
        b = self.read(self.table_cluster, self.count * 8)
        t = struct.unpack('<%dI' % (2 * self.count), b)
        self.next = [t[2 * i] for i in range(self.count)]; self.prev = [t[2 * i + 1] for i in range(self.count)]
    def off(self, c): return (c - BASE) * self.CL + HDR
    def read(self, c, n):
        self.f.seek(self.off(c)); return self.f.read(n)
    def chain(self, first, size):
        need = (size + self.CL - 1) // self.CL; out = []; c = first
        while c and len(out) < need: out.append(c); c = self.next[c]
        return out
    def stream(self, first, size):
        cl = self.chain(first, size)
        return b''.join(self.read(c, self.CL) for c in cl)[:size], cl
    def entries(self, cluster):
        d = self.read(cluster, self.CL)
        for o in range(0, self.CL - 0xa0 + 1, 0xa0):
            e = d[o:o + 0xa0]; nm = e[8:0x48].decode('utf-16le', 'replace').split('\0')[0]
            if nm:
                a, size, b = struct.unpack_from('<QQQ', e, 0x50); yield nm, struct.unpack_from('<I', e, 0x94)[0], a, size, b
