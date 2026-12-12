#!/usr/bin/env python3
"""List the arrays in a MATLAB Level 1 (v4) .mat file and check LabChart plugin layout.
usage: parse_v4_mat.py FILE.mat"""
import struct, sys
import numpy as np
P = {0: ('<f8', 'double'), 1: ('<f4', 'single'), 2: ('<i4', 'int32'), 3: ('<i2', 'int16'), 4: ('<u2', 'uint16'), 5: ('u1', 'uint8')}
def read(path):
    out = {}; order = []
    with open(path, 'rb') as f:
        while True:
            h = f.read(20)
            if len(h) < 20: break
            t, m, n, imagf, nl = struct.unpack('<5i', h)
            name = f.read(nl).rstrip(b'\0').decode('latin1')
            M, O, p, T = t // 1000, (t // 100) % 10, (t // 10) % 10, t % 10
            dt, dname = P[p]
            raw = np.frombuffer(f.read(m * n * np.dtype(dt).itemsize), dtype=dt)
            if imagf: f.read(m * n * np.dtype(dt).itemsize)
            a = raw.reshape((m, n), order='F')
            if T == 1: a = np.array([''.join(chr(int(c)) for c in r).strip() for r in a]) if p == 0 else a
            out[name] = a; order.append((name, t, dname, m, n, 'text' if T == 1 else 'numeric', f.tell()))
            if M or O: print('WARNING: non-little-endian / non-full matrix', name, t)
    return out, order
if __name__ == '__main__':
    d, order = read(sys.argv[1])
    for name, t, dn, m, n, kind, pos in order: print(f'{name:22s} type={t:<3d} {dn:7s} {kind:7s} {m} x {n}  (ends at byte {pos})')
    if 'data' in d:
        a = d['data']; print('\nsingle-matrix data shape:', a.shape)
        if 'datastart' in d and 'dataend' in d:
            ds, de = d['datastart'], d['dataend']
            print('datastart:\n', ds, '\ndataend:\n', de)
            print('channel-contiguous check (each channel range length per block):\n', de - ds + 1)
        print('NaN count in data:', int(np.isnan(a).sum()) if a.dtype.kind == 'f' else 'n/a')
