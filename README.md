# adicht2mat v1 — LabChart 8 `.adicht` → MATLAB `.mat` (v4, 32-bit float)

An independent converter built by reverse-engineering LabChart 8.1.13 (its Export→MATLAB plugin and its file reader). It does not need LabChart.
It reproduces LabChart's "normal format, 32-bit float" export for the file class below, and tells you channel by channel what is exact and what is not.

Files: `adicht2mat.py` (converter), `adicht_container.py` (compound-file reader), `adicht_blocks.py` (blob decoder), `parse_v4_mat.py` (v4 reader),
`validate_v1.py` (diff against a LabChart-exported `.mat`).

## Requirements
Python 3.10+, `numpy`, `scipy`. For `--format v73`: `pip install --target ./pydeps h5py` (the script looks in `./pydeps` next to it).

## Usage

    python3 adicht2mat.py in.adicht out.mat --channels 1-9,12 --bp-shift 100   # v4; add --format v73 for outputs over 2 GiB

Writes `out.mat` (only once completely written) and `out.mat.notes.txt` (per-channel provenance, warnings, limitations).

| Option | Meaning |
|---|---|
| `--channels all\|1-9,12` | Which display channels to export. **The export-dialog choice is not stored in the file.** Default `all`; your validated files used `1-9,12` (mSNA and Integral not exported). |
| `--bp-shift N` | Advance the *Blood Pressure* channel by N samples per record. LabChart's own exports of every validated file match with **100** (0.25 s at 400 Hz). The origin of this value is unknown, so the default is 0 and BP will then **not** match LabChart. |
| `--shift CH=N` | Same for any channel. |
| `--calculated 2,4,5,7,12` | Channels written as NaN. Default: channels with no stored input, plus titles HR, Systolic, Diastolic, Respiration Rate, Max CO, Integral (a heuristic — see below). |
| `--no-notch`, `--notch-q Q` | Disable / tune the approximate mains notch (default Q=10). |
| `--format auto\|v4\|v73` | `auto` (default): v4 (identical layout to LabChart's) unless the output is too large, then MATLAB v7.3 (HDF5, gzip; needs `h5py`, installed into `./pydeps`). v7.3 was round-tripped against v4 with h5py; **not tested in MATLAB itself**. |
| `--allow-large` | Allow outputs between 2 GiB and the hard v4 limit. |
| `--force` | Write even if the file is outside the validated profile (warnings are always printed). |

## Scope statement

**Validated** (compared with LabChart-exported `.mat` files): LabChart 8.1.13, container version 29, normal-format float32, 400 Hz, 9–10 stored inputs, one `Blocks_0` stream holding 1–8 records. **8 of 8** ground-truth files pass on every sample and header array except the cosmetic items listed below.
**Decoded with structural checks only, marked UNVERIFIED** in the notes file: anything outside that class (10 kHz recordings with 19 display channels and up to 19 records). Sample-level agreement with LabChart is **not** known for these.

### Ground-truth provenance
Eight `.mat` files from a local set of recordings (**not included here: participant data**), file times 2026-10-16 15:02–15:10, next to their `.adicht` files. They are v4 files whose array set, order and types equal what LabChart's MATLAB plugin writes (taken from its decompiled code). **Who exported them, and how, has not been confirmed**; the sample data is bit-identical to the decoded `.adicht` contents for the stored channels, which is the strongest evidence that they come from the same recordings. To extend the suite, export more files from LabChart (Export → MATLAB, 32-bit float, one file) and run `validate_v1.py`.

### Matches LabChart exactly
- Array names, order, shapes and type codes; `datastart`, `dataend`, `samplerate`, `tickrate`, `firstsampleoffset`, `titles`, `comtext`, `com`, `blocktimes`.
- **Respiration, CO, TPR**: bit-exact in every block (`allclose`, max difference 0).
- **Blood Pressure**: bit-exact with `--bp-shift 100`.

### Approximate
- **ECG**: stored signal × scale, then a 50 Hz notch (the Map says the mains filter is on for that input). 1.3–3.6 % rms of signal against LabChart's file; not bit-exact because LabChart's mains filter is not reproduced. Clipped samples (|raw| ≥ 32767) are left as stored and counted in the notes file.

### NaN by design
- **HR, Systolic, Diastolic, Respiration Rate, Max CO** (and mSNA/Integral if exported): these are LabChart calculations; the file holds no usable source. They are written as full-length NaN runs so that `datastart`/`dataend` line up. The stored data on those input slots looks like unconnected inputs. The Map record I could decode carries **no explicit "calculated" flag**, so the default list is a title heuristic; override with `--calculated`.

### Known wrong (cosmetic, does not affect samples)
- `unittext` / `unittextmap`: calculated channels get unit `n/a` (LabChart writes BPM, mmHg).
- `rangemin` / `rangemax`: written as ±32000 × scale + offset; LabChart writes other values (e.g. ±1 for ECG, data-dependent for calculated channels).

## Refused or outside the validated profile
- **Output too large for v4**: v4 stores element counts as 32-bit integers (hard limit 2³¹−1 samples). With `--format auto` such outputs switch to MATLAB v7.3 (HDF5, gzip-compressed, so NaN channels cost almost nothing). `--format v4` refuses them. Output is written to `out.mat.partial` and renamed only on success.
- **Record/block count mismatch** between Map and data (blocks per record × inputs per record must equal the blob count): aborts unless `--force`.
- Record boundaries come from the Map's per-record block counts (so a record ending exactly on a 16,000-sample multiple is fine); only the `--force` fallback splits at short blocks.
- **Other sampling rates** (e.g. 10 kHz) and **other input counts**: warned, not validated.
- **Input sets differ per record.** The Map stores a set of stored-input records only where settings change; later records inherit the previous set, and a short input record (no scale) inherits the scale of the earlier record for the same input. A record can have 10 inputs (e.g. mSNA) while others have 9. A channel is omitted in a record that lacks its input; a calculated channel is omitted when the channel just before it is a missing stored input (inferred from one file: Integral/mSNA). One validated file (3 records, 10 then 9 inputs) now matches LabChart on every stored channel, including mSNA.
- **10 kHz, 19-display-channel recordings** (only 9–10 stored inputs; display channels 13–19 have no stored input and are NaN): converted, with structural checks only (no blob checksum errors, blocks × inputs = blob count in every record, every record ends before the next starts). Plausibility is unverified: some records show negative BP/CO, which may be unconnected sensors or another calibration. Full 19-channel output needs `--format v73`.

## Not implemented
- int16 export mode (`scaleunits`/`scaleoffset`), reproducing LabChart's calculations or mains filter, origin of the BP shift.

## How it was validated
`validate_v1.py gt.mat out.mat` compares every array and, per channel and record, `numpy.allclose(..., equal_nan=True)`. Results are only claimed for files that have a LabChart-exported `.mat`; no other file's output is verified.


## Notes
This is an independent interoperability tool written from analysis of the file format; it contains no LabChart code. It is not affiliated with or endorsed by ADInstruments. No recordings or participant data are included; do not commit `.adicht`/`.mat` files (they are git-ignored).
