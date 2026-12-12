#!/usr/bin/env python3
"""adicht2mat v1 - LabChart 8 .adicht -> MATLAB v4 .mat (LabChart 'normal format', 32-bit float).

Independent re-implementation based on reverse-engineering of LabChart 8.1.13 (ExportImport plugin + reader).
Validated profile: container version 29, Map version 7, 9 stored inputs, one Blocks_0 stream, 400 Hz,
single record, float32 export.  Anything else prints a warning.  See the sidecar <out>.notes.txt for limitations.

Usage:  adicht2mat.py in.adicht out.mat [--channels all|1-9,12] [--calculated 2,4,5,7,10-12]
                       [--bp-shift N] [--shift CH=N ...] [--no-notch] [--notch-q Q]
"""
import argparse, os, re, struct, sys
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import adicht_container as ac
import adicht_blocks as ab

KNOWN_CALCULATED_TITLES = {"HR", "Systolic", "Diastolic", "Respiration Rate", "Max CO", "Integral"}
VALIDATED = dict(container_version=29, file_version=3, map_version=7, stored_inputs=9, rate=400.0)


def parse_ranges(s, n):
    out = []
    for part in s.split(','):
        part = part.strip()
        if not part: continue
        if '-' in part:
            a, b = part.split('-'); out += list(range(int(a), int(b) + 1))
        else: out.append(int(part))
    bad = [x for x in out if not 1 <= x <= n]
    if bad: raise SystemExit(f"channel numbers out of range 1..{n}: {bad}")
    return out


def neg_strings(m, start):
    """length-prefixed UTF-16 strings: int32 -(n+1), n chars, NUL."""
    i, out = start, []
    while i < len(m) - 8:
        L = struct.unpack_from('<i', m, i)[0]
        if -80 < L < -1:
            n = -L - 1; e = i + 4 + 2 * n
            if e + 2 <= len(m) and m[e:e + 2] == b'\0\0':
                s = m[i + 4:e].decode('utf-16le', 'replace')
                if s and all(ord(ch) >= 32 for ch in s):
                    out.append((i, s)); i = e + 2; continue
        i += 1
    return out


def read_file(path, warn):
    c = ac.Container(path)
    if c.version != VALIDATED['container_version']:
        warn(f"container version {c.version} (validated: {VALIDATED['container_version']})")
    ents = {nm: (a, s) for nm, t, a, s, b in c.entries(c.root_dir_cluster)}
    blocks_streams = [n for n in ents if n.startswith('Blocks_')]
    if blocks_streams != ['Blocks_0']:
        warn(f"data streams {blocks_streams} (validated: exactly Blocks_0) - multi-record files are NOT supported")
    if 'Map' not in ents or 'Blocks_0' not in ents: raise SystemExit("no Map/Blocks_0 stream: not a LabChart 8 file?")
    m = c.stream(*ents['Map'])[0]
    bl = c.stream(*ents['Blocks_0'])[0]
    return c, m, bl


def parse_map(m, warn, sizes=()):
    if m[0x12:0x12 + 24] != b'ADInstruments Chart Data':
        raise SystemExit("Map does not start with the ADInstruments Chart Data id")
    fver, mver, nchan = struct.unpack_from('<3H', m, 0x2b)
    if fver != VALIDATED['file_version']: warn(f"file version {fver} (validated: 3)")
    if mver != VALIDATED['map_version']: warn(f"map version {mver} (validated: 7)")
    # inputs
    srcs = [x.start() - 4 for x in re.finditer('ChannelDataSource'.encode('utf-16le'), m)]
    inputs = []; forbid = []
    for p in srcs:
        q = m.rfind(bytes.fromhex('0100001b8003'), 0, p)
        rec = m[q:p]; idx = struct.unpack_from('<I', rec, 9)[0]
        xs = m.find('<_ChannelSetup'.encode('utf-16le'), p); xe = m.find('</_ChannelSetup>'.encode('utf-16le'), xs)
        forbid.append((q, xe + 34))
        xml = m[xs:xe].decode('utf-16le', 'replace')
        tag = lambda t: (re.search(r'<%s[^>]*>([^<]*)</%s>' % (t, t), xml) or [None, None])[1]
        lsb = struct.unpack_from('<d', rec, 0x49)[0] if len(rec) > 0x51 else None
        gain, off = (struct.unpack_from('<d', rec, 0x7b)[0], struct.unpack_from('<d', rec, 0x83)[0]) if len(rec) > 0x8b else (1.0, 0.0)
        us = neg_strings(rec, 0x8b) if len(rec) > 0x8b else []
        rate = re.match(r'\s*([\d.]+)\s*(k?)', tag('SpeedIndex') or '')
        inputs.append(dict(index=idx, lsb=lsb, gain=gain, offset=off, unit=(us[0][1] if us else 'V'),
                           mains_on=(tag('SetMainsFilter') or '').strip() == 'On',
                           notch=(tag('MainsNotch') or '').strip(), rate=(float(rate.group(1)) * (1000 if rate.group(2) else 1)) if rate else None,
                           short=len(rec) < 0x8b, _pos=p))
    runs = []   # a new run of stored inputs starts whenever the input index returns to 0
    for d in inputs:
        if not runs or d['index'] == 0: runs.append([d])
        else: runs[-1].append(d)
    valid = lambda d: d['lsb'] is not None and 1e-12 < abs(d['lsb']) < 1e3
    for d in (x for rn in runs for x in rn):
        if not valid(d): d['lsb'] = None
    for ri in range(1, len(runs)):   # an input record without a scale (short record) inherits the previous valid one for the same input
        for d in runs[ri]:
            if d['lsb'] is None:
                prev = [e for rn in runs[:ri] for e in rn if e['index'] == d['index'] and e['lsb'] is not None]
                if prev: d.update(lsb=prev[-1]['lsb'], gain=prev[-1]['gain'], offset=prev[-1]['offset'], unit=prev[-1]['unit'], inherited=True)
    inputs = runs[0] if runs else []
    # record start times: <u32 tickrate><u32 0><double unix time>; the first record's is at 0x4e
    t0 = struct.unpack_from('<d', m, 0x4e)[0]
    ticks = {int(i['rate']) for r_ in runs for i in r_ if i['rate']} | {struct.unpack_from('<I', m, 0x46)[0]}
    recs = []
    for x in re.finditer(rb'(?=(....)\x00\x00\x00\x00(........))', m, re.S):
        t_ = struct.unpack('<d', x.group(2))[0]
        if x.start() >= 0x40 and 9e8 < t_ < 4e9 and struct.unpack('<I', x.group(1))[0] in ticks and abs(t_ - t0) < 2 * 86400: recs.append((x.start() + 8, t_))
    if not recs or recs[0][0] != 0x4e: warn("start-time double not found at the validated position; blocktimes will be a placeholder"); recs = [(0x4e, None)] + recs
    if any(recs[i][1] and recs[i + 1][1] and recs[i + 1][1] < recs[i][1] for i in range(len(recs) - 1)): warn("record start times not increasing")
    # titles: the nchan strings just before 'Channel <nchan+1>'
    allstr = neg_strings(m, srcs[-1] if srcs else 0x40)
    names = [t_ for _, t_ in allstr]
    anchor = f"Channel {nchan + 1}"
    if anchor in names and names.index(anchor) >= nchan: ai = names.index(anchor); titles = names[ai - nchan:ai]; title_pos = allstr[ai - nchan][0]
    else: titles = names[-nchan:]; title_pos = allstr[-nchan][0] if len(allstr) >= nchan else len(m)
    if len(titles) < nchan: raise SystemExit("could not read the channel titles")
    # comments: located in each record's block list; block index counted from that record's start
    pk = [b'\x80\x3e'] + [struct.pack('<H', v) for v in sizes if v < 16000]
    markers = [x.start() for x in re.finditer(rb'\x03\x00\x00\x00(..)\x00\x00', m, re.S) if x.group(1) in pk]
    first_in = m.rfind(bytes.fromhex('0100001b8003'), 0, srcs[0]) if srcs else len(m)
    R = len(recs); comments = []; nmark = []
    for r in range(R):
        lo = recs[r][0]
        hi = recs[r + 1][0] if r + 1 < R else (title_pos if R > 1 else first_in)
        if r == 0: hi = min(hi, first_in)
        mk = [q for q in markers if lo <= q < hi]; nmark.append(len(mk))
        for x in re.finditer(rb'(..)(..)\x01\x00\x00\x80(....)(....)', m[lo:hi], re.S):
            ch, tk = struct.unpack('<hH', x.group(1) + x.group(2)); L = struct.unpack('<I', x.group(3))[0]; neg = struct.unpack('<i', x.group(4))[0]
            if not (1 < L < 400 and neg == -L and (ch == -1 or 0 <= ch < nchan)): continue
            if any(fa <= lo + x.start() < fb for fa, fb in forbid): continue   # inside an input record, not a comment
            e = x.end() + 2 * (L - 1)
            if m[lo + e:lo + e + 2] != b'\0\0': continue
            txt = m[lo + x.end():lo + e].decode('utf-16le', 'replace')
            if not txt or any(ord(c_) < 32 for c_ in txt): continue
            blk = sum(1 for q in mk if q < lo + x.start()) - 1
            comments.append((ch, r, blk * 16000 + tk, txt))
    return dict(nchan=nchan, unix=[t_ for _, t_ in recs], inputs=inputs, runs=runs, rec_pos=[p_ for p_, _ in recs], titles=titles, comments=comments,
                nblocks_markers=sum(nmark), marker_counts=nmark)


def decode_blobs(bl, warn):
    bs = list(ab.blobs(bl)); dec = []; bad = 0
    for p, n, ck, fl in bs:
        x = ab.decode_blob(bl, p, n, fl); dec.append(x)
        if fl & 0x80000000 and (fl & 0xff) != 4 and int(x.astype(np.int64).sum()) & 0xffffffff != ck & 0xffffffff: bad += 1
    if bad: warn(f"{bad} raw blob checksum mismatches")
    return dec


def text_matrix(rows, width=None):
    width = width or max(len(r) for r in rows)
    return np.array([[ord(ch) for ch in r.ljust(width)] for r in rows], dtype=np.float64)


def write_v4(f, name, arr, kind):
    """kind: 'f32' (type 10), 'f64' (type 0), 'text' (type 1, chars as doubles)."""
    arr = np.atleast_2d(arr)
    mr, nc = arr.shape
    t, dt = {'f32': (10, '<f4'), 'f64': (0, '<f8'), 'text': (1, '<f8')}[kind]
    f.write(struct.pack('<5i', t, mr, nc, 0, len(name) + 1)); f.write(name.encode() + b'\0')
    f.write(np.asarray(arr, dtype=dt).T.tobytes())  # column-major


def piece_len(p): return p[1] if isinstance(p, tuple) else len(p)


def iter_chunks(pieces, step=1 << 22):
    """yield float32 chunks; ('nan', n) pieces are generated lazily so NaN channels cost no memory."""
    for p in pieces:
        if isinstance(p, tuple):
            n = p[1]
            while n > 0: c_ = min(n, step); yield np.full(c_, np.nan, np.float32); n -= c_
        else:
            for i in range(0, len(p), step): yield p[i:i + step]


def write_v73(path, arrays, pieces, total, notes_write):
    """MATLAB v7.3 (HDF5). Same variable names/order as the v4 output; 'data' is gzip-compressed (NaN channels shrink to almost nothing)."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pydeps'))
    import h5py, time
    with h5py.File(path, 'w', userblock_size=512) as h:
        ds = h.create_dataset('data', shape=(total, 1), dtype='<f4', chunks=(min(total, 1 << 20), 1), compression='gzip', compression_opts=1, shuffle=True)
        ds.attrs.create('MATLAB_class', np.bytes_('single')); pos = 0
        for ch in iter_chunks(pieces): ds[pos:pos + len(ch), 0] = ch; pos += len(ch)
        assert pos == total
        for name, arr, kind in arrays:
            arr = np.atleast_2d(arr)
            if arr.size == 0:
                d = h.create_dataset(name, data=np.array(arr.shape[::-1], dtype='<u8')); d.attrs.create('MATLAB_empty', np.uint32(1))
                d.attrs.create('MATLAB_class', np.bytes_('char' if kind == 'text' else 'double')); continue
            if kind == 'text':
                d = h.create_dataset(name, data=arr.T.astype('<u2')); d.attrs.create('MATLAB_class', np.bytes_('char')); d.attrs.create('MATLAB_int_decode', np.int32(2))
            else:
                d = h.create_dataset(name, data=arr.T.astype('<f8')); d.attrs.create('MATLAB_class', np.bytes_('double'))
    hdr = (f"MATLAB 7.3 MAT-file, Platform: MACI64, Created on: {time.strftime('%a %b %d %H:%M:%S %Y')} HDF5 schema 1.00 .").encode().ljust(116)[:116]
    with open(path, 'r+b') as f: f.write(hdr + bytes(8) + b'\x00\x02IM')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('inp'); ap.add_argument('out')
    ap.add_argument('--channels', default='all', help="exported display channels, e.g. all | 1-9,12 (export dialog choice is not stored in the file)")
    ap.add_argument('--calculated', default=None, help="channels written as NaN (LabChart calculations); default: channels without a stored input plus known titles")
    ap.add_argument('--bp-shift', type=int, default=0, help="advance the 'Blood Pressure' channel by N samples (100 reproduces LabChart's file for the validated recording)")
    ap.add_argument('--shift', action='append', default=[], metavar='CH=N', help="advance channel CH by N samples")
    ap.add_argument('--no-notch', action='store_true', help="do not apply the approximate 50/60 Hz mains notch")
    ap.add_argument('--notch-q', type=float, default=10.0)
    ap.add_argument('--format', default='auto', choices=['auto', 'v4', 'v73'], help='auto: v4 (LabChart-identical) unless the output is too large for it, then v7.3 (HDF5)')
    ap.add_argument('--allow-large', action='store_true', help='allow outputs between 2 GiB and the v4 element limit')
    ap.add_argument('--force', action='store_true', help='write output even when the file is outside the validated profile')
    a = ap.parse_args()
    warns = []
    def warn(s): warns.append(s); print("WARNING:", s, file=sys.stderr)

    c, m, bl = read_file(a.inp, warn)
    dec = decode_blobs(bl, warn)
    mp = parse_map(m, warn, {len(x) for x in dec if len(x) < 16000})
    nchan, titles, runs = mp['nchan'], mp['titles'], mp['runs']
    R = len(mp['unix']); counts = mp['marker_counts']
    # an input set is stored in the record whose Map region contains it; records without one inherit the previous record's
    rp = mp['rec_pos']; cur = -1; run_of = []
    for r in range(R):
        hi = rp[r + 1] if r + 1 < R else float('inf')
        cands = [j for j, rn in enumerate(runs) if rp[r] <= rn[0]['_pos'] < hi]
        cur = cands[-1] if cands else max(cur, 0)
        run_of.append(cur)
    if len(runs) > 1 or R > 1: notes_struct = f"input sets {len(runs)} assigned to records as {[x + 1 for x in run_of]}"
    nrs = [len(runs[run_of[r]]) for r in range(R)]
    if any(nr != VALIDATED['stored_inputs'] for nr in nrs): warn(f"stored inputs per record {sorted(set(nrs))} (validated: 9)")
    # records: the Map's per-record block counts give the number of blob rounds of each record
    if len(counts) == R and sum(c_ * n_ for c_, n_ in zip(counts, nrs)) == len(dec):
        blob_ranges, q = [], 0
        for r in range(R): blob_ranges.append((q, q + counts[r] * nrs[r])); q += counts[r] * nrs[r]
    else:
        msg = f"Map lists {R} record(s) with blocks {counts} x inputs {nrs} but the data has {len(dec)} blobs - structure not understood"
        if not a.force or len(set(nrs)) != 1: raise SystemExit("ERROR: " + msg + (" (--force cannot guess this layout)" if a.force else "; outside the validated profile"))
        warn(msg + " - splitting records at short blob rounds"); nr = nrs[0]; blob_ranges = []; q0 = 0
        for i in range(0, len(dec), nr):
            if len(dec[i]) < 16000: blob_ranges.append((q0, i + nr)); q0 = i + nr
        if q0 < len(dec): blob_ranges.append((q0, len(dec)))
        R = len(blob_ranges); nrs = [nr] * R; run_of = [0] * R
    rec_slots, ns = [], []
    for r, (lo_, hi_) in enumerate(blob_ranges):
        sl = [np.concatenate(dec[lo_ + k:hi_:nrs[r]]) for k in range(nrs[r])]
        if len({len(x) for x in sl}) != 1: raise SystemExit(f"record {r + 1}: stored inputs have different lengths")
        rec_slots.append(sl); ns.append(len(sl[0]))
    inputs_of = [runs[run_of[r]] for r in range(R)]
    nst = max(nrs)
    rate_of = [max((i['rate'] or 0) for i in inputs_of[r]) for r in range(R)]
    if set(rate_of) != {VALIDATED['rate']}: warn(f"sample rates {sorted(set(rate_of))} Hz (validated: 400 Hz only)")
    rate = max(rate_of)

    exported = parse_ranges(a.channels, nchan) if a.channels != 'all' else list(range(1, nchan + 1))
    if a.calculated is not None: calc = set(parse_ranges(a.calculated, nchan))
    else: calc = {k for k in range(1, nchan + 1) if k > nst or titles[k - 1] in KNOWN_CALCULATED_TITLES}
    # pre-flight size check: MATLAB v4 stores element counts as int32 and >2 GiB v4 files are unreliable in MATLAB -> automatic switch to v7.3 (HDF5)
    n_el = sum(ns[r] for r in range(R) for k in exported if k <= max(nrs) or k in calc); est = n_el * 4 + 2_000_000
    too_big = n_el >= 2**31 - 1 or (est > 2**31 - 2**24 and not a.allow_large)
    fmt = a.format if a.format != 'auto' else ('v73' if too_big else 'v4')
    if fmt == 'v4' and too_big:
        raise SystemExit(f"ERROR: v4 output would be ~{est/2**30:.2f} GiB / {n_el:,} samples (limit 2^31-1 samples, 2 GiB advised). Use --format v73 (or auto), or fewer --channels.")
    if fmt == 'v73': print(f"output ~{est/2**30:.1f} GiB uncompressed -> MATLAB v7.3 (HDF5, gzip)", file=sys.stderr)
    shifts = {}
    for s in a.shift:
        k, v = s.split('='); shifts[int(k)] = int(v)
    if a.bp_shift:
        bp = [k for k in range(1, nchan + 1) if titles[k - 1] == 'Blood Pressure']
        if not bp: warn("--bp-shift given but no 'Blood Pressure' channel")
        for k in bp: shifts[k] = a.bp_shift

    # a channel is exported in a record if its stored input exists there, or (calculated channel) unless the channel just before it is a
    # stored input missing from that record (inferred from one file: 'Integral' is absent when 'mSNA' has no input)
    def present(k, r): return k <= nrs[r] or (k in calc and not (nrs[r] < k - 1 <= nst))
    notes, rangemin, rangemax, units, clipped = [], np.zeros(nchan), np.zeros(nchan), {}, {}
    chdata = {}   # k -> list of per-record float32 arrays
    from scipy.signal import iirnotch, filtfilt
    for k in exported:
        out, how_parts, sc0, off0, unit = [], set(), None, None, None
        usable = [r for r in range(R) if k <= nrs[r] and inputs_of[r][k - 1]['lsb'] is not None]
        if k in calc or not usable:
            if k not in calc and k <= nst: warn(f"ch{k}: input record has no scale; written as NaN")
            chdata[k] = [('nan', ns[r]) if present(k, r) else None for r in range(R)]; units[k] = 'n/a'
            notes.append(f"ch{k} {titles[k-1]}: NaN (LabChart calculation or no stored input, not reproduced)")
            continue
        clipped[k] = 0
        for r in range(R):
            if not present(k, r): out.append(None); how_parts.add(f"not exported in record {r + 1} (no input)"); continue
            if r not in usable: out.append(('nan', ns[r])); how_parts.add(f"NaN in record {r + 1} (no scale)"); continue
            inp = inputs_of[r][k - 1]; x = rec_slots[r][k - 1]
            sc = inp['lsb'] * inp['gain']; sc0 = sc if sc0 is None else sc0; off0 = inp['offset'] if off0 is None else off0; unit = unit or inp['unit']
            if (sc, inp['offset']) != (sc0, off0): how_parts.add(f"scale differs in record {r + 1}")
            clipped[k] += int((np.abs(x.astype(np.int32)) >= 32767).sum())
            y = x.astype(np.float64) * sc + inp['offset']
            rt = inp['rate'] or rate
            if inp['mains_on'] and re.search(r'(50|60)\s*Hz', inp['notch'] or '') and not a.no_notch and len(y) > 40:
                f0 = 50.0 if '50' in inp['notch'] else 60.0; b_, a_ = iirnotch(f0, a.notch_q, rt); y = filtfilt(b_, a_, y)
                how_parts.add(f"{f0:g} Hz notch (Q={a.notch_q:g}) per record - APPROXIMATION of LabChart's mains filter")
            if shifts.get(k):
                s_ = shifts[k]; y = np.concatenate([y[s_:], np.full(min(s_, len(y)), y[-1])])[:len(y)]; how_parts.add(f"advanced {shifts[k]} samples per record (last value repeated)")
            out.append(y.astype(np.float32))
        how = f"stored input {k} x {sc0:.6g} + {off0:.6g}" + "".join("; " + h for h in sorted(how_parts))
        if clipped[k]: how += f"; {clipped[k]} clipped samples (|raw|>=32767) left as stored"
        chdata[k] = out; units[k] = unit
        notes.append(f"ch{k} {titles[k-1]}: {how}")
        rangemin[k - 1] = -32000 * sc0 + off0; rangemax[k - 1] = 32000 * sc0 + off0

    uniq = []
    for k in exported:
        if k in units and units[k] not in uniq and any(chdata[k][r] is not None for r in range(R)): uniq.append(units[k])
    unittextmap = np.full((nchan, R), -1.0); datastart = np.full((nchan, R), -1.0); dataend = np.full((nchan, R), -1.0)
    samplerate = np.zeros((nchan, R)); rmin = np.zeros((nchan, R)); rmax = np.zeros((nchan, R)); pos = 1; pieces = []
    for r in range(R):
        for k in exported:
            if chdata[k][r] is None: continue
            datastart[k - 1, r] = pos; dataend[k - 1, r] = pos + ns[r] - 1; pos += ns[r]; samplerate[k - 1, r] = rate_of[r]; pieces.append(chdata[k][r])
            unittextmap[k - 1, r] = uniq.index(units[k]) + 1; rmin[k - 1, r] = rangemin[k - 1]; rmax[k - 1, r] = rangemax[k - 1]

    # comments: rows in file order, text rows = unique texts in order of first appearance
    texts = []
    for _, _, _, t in mp['comments']:
        if t not in texts: texts.append(t)
    com = np.array([[ch + 1 if ch >= 0 else -1, r + 1, tick, 1, texts.index(t) + 1] for ch, r, tick, t in mp['comments']], dtype=np.float64).reshape(-1, 5)
    unix = mp['unix']
    if None in unix: warn("blocktimes: placeholder from file mtime"); blocktimes = np.array([[os.path.getmtime(a.inp) / 86400 + 719529] * R])
    else: blocktimes = np.array([[u / 86400 + 719529 for u in unix[:R]]])
    rep = lambda v: np.tile(np.asarray(v, dtype=float).reshape(-1, 1), (1, R))

    tmp = a.out + '.partial'
    total = sum(piece_len(p) for p in pieces)
    arrays = [('datastart', datastart, 'f64'), ('dataend', dataend, 'f64'), ('titles', text_matrix(titles), 'text'),
              ('rangemin', rmin, 'f64'), ('rangemax', rmax, 'f64'), ('unittext', text_matrix(uniq), 'text'), ('unittextmap', unittextmap, 'f64'),
              ('blocktimes', blocktimes, 'f64'), ('tickrate', np.array([rate_of], dtype=float), 'f64'), ('samplerate', samplerate, 'f64'),
              ('firstsampleoffset', np.zeros((nchan, R)), 'f64'), ('comtext', text_matrix(texts) if texts else np.zeros((0, 0)), 'text'), ('com', com, 'f64')]
    if fmt == 'v73': write_v73(tmp, arrays, pieces, total, None)
    else:
        with open(tmp, 'wb') as f:
            f.write(struct.pack('<5i', 10, 1, total, 0, 5)); f.write(b'data\0')
            for ch in iter_chunks(pieces): f.write(ch.astype('<f4').tobytes())
            for name, arr, kind in arrays: write_v4(f, name, arr, kind)
    os.replace(tmp, a.out)   # output appears only when completely written
    n = ns

    limits = ["LIMITATIONS (v1)",
              "- Float32 normal format only; records concatenated in one Blocks_0 stream; validated on LabChart 8.1.13 files at 400 Hz.",
              "- Channels marked NaN are LabChart calculations (HR, Systolic, ...). Which channels are calculated is NOT recorded in the Map",
              "  records I could decode: the default list is a title heuristic; override with --calculated.",
              "- Mains notch is an approximation of LabChart's filter (not bit-exact).",
              "- 'Blood Pressure' in LabChart's export is advanced by 100 samples (0.25 s) in the validated recording; the source of this value",
              "  is unknown, so the default is 0 (output will NOT match LabChart's .mat for BP unless --bp-shift 100). Likely a 0.25 s time offset.",
              "- rangemin/rangemax are +-32000 counts x scale + offset; LabChart writes other values for ECG (+-1) and calculated channels.",
              "- Which display channels were exported is an export-dialog choice, not stored in the file (--channels).",
              "- Unit text for calculated channels is 'n/a' (LabChart writes BPM/mmHg).", ""]
    with open(a.out + '.notes.txt', 'w') as f:
        if warns: f.write("*** UNVERIFIED OUTPUT: this file is outside the profile validated against LabChart exports (see WARNINGS below). Structure was checked\n"
                          "*** (blob checksums, record/block counts, record timing) but sample values, scales and channel assignment are NOT confirmed to match LabChart. ***\n\n")
        f.write(f"input: {a.inp}\nrecords: {R}  samples/channel/record: {n}  rate: {rate:g} Hz  channels exported: {exported}\n\n")
        f.write("CHANNELS\n" + "\n".join(notes) + "\n\n" + "\n".join(limits))
        if warns: f.write("WARNINGS\n" + "\n".join("- " + w for w in warns) + "\n")
    print(f"wrote {a.out} ({os.path.getsize(a.out)/1e6:.1f} MB) and {a.out}.notes.txt; {len(warns)} warning(s)")


if __name__ == '__main__':
    try: main()
    finally:
        for p_ in [x for x in sys.argv[2:3] if x]:
            if os.path.exists(p_ + '.partial'): os.remove(p_ + '.partial')
