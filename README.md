# LZW-X: exact references plus sparse edits

This repository tests whether encoding a reference and a small edit script can
improve lossless compression of repeated data with mutations. It includes a
repaired fuzzy LZW implementation and an experimental LZ77 implementation with
longer, patchable references. Both have exact-only controls. The LZ77 controls
share short- and long-seed retrieval so search improvements are not mistaken for
patching improvements.

## What changed

The previous default configuration could not select an edited match. If an exact
match had length `L`, the candidate filter allowed source length at most `L+2`,
alignment could consume at most `L+4`, and every nonempty script cost at least 4
under the old score. Acceptance required a score greater than `L`. Its small
reported gains therefore did not establish a fuzzy-matching benefit; the LZW and
LZW-X dictionary construction also differed.

The revised implementation provides:

- A phrase trie for exact lookup and bounded seed indexes for longer approximate
  candidates, including candidates with mutations near the beginning.
- Estimated bit costs compared over a common lookahead span. LZW lookahead
  simulates dictionary additions in isolated overlays. A cheap cost gate precedes
  alignment; scripts are reconstructed only for shortlisted references.
- Compact banded prefix alignment retaining multiple endpoints, plus optional
  adjacent transpositions. Distance-only alignment uses O(k) working storage;
  traceback uses O(nk), rather than allocating a full rectangular matrix.
- An experimental sliding-window LZ77 codec with sparse patches, longer seeds,
  bounded furthest-reaching edit search, and a minimum patched span of 32 bytes.
- A version-4 format with separate edit contexts, position gaps, no dummy bytes
  for deletions/transpositions, compact normalized frequency tables, and automatic
  selection of constant, varint, packed-bit, or arithmetic stream encodings.
- Round-trip checks, active-edit witnesses, adversarial data, exact-only ablations,
  metadata/payload accounting, and compression/decompression timings.

Candidate search and cost estimates are heuristics. A locally cheaper estimated
parse can still produce a larger archive after model overhead and future parsing
changes. Benchmarks report these regressions; there is no hidden exact/fuzzy
fallback. Fuzzy matching remains experimental.

## Measured results

See [RESULTS.md](RESULTS.md) for the interpretation and tables, including full
bundled files, repeated sample timings, independent witnesses, a 36-setting
mutation matrix, native reference codecs, and alignment memory measurements.
The raw JSON reports preserve every timing sample and successful round trip.

## Future directions

See [FUTURE_DIRECTIONS.md](FUTURE_DIRECTIONS.md) for the research assessment,
prioritized experiments, and evaluation criteria. The next priorities are prices
learned from actual stream models and stronger exact-only controls, followed by
candidate reuse, run-based edits, and block-level representation selection.

## LZ7P: phrase book, uncapped edits, adaptive coding (branch `phrase-promotion`)

`--algo lz77p` writes the `LZ7P` format: window references and literal runs as in
LZ7X, plus phrase references. The unpatched source of every window reference is
promoted into a move-to-front phrase book (32 bytes or longer); a later repeat
cites a phrase by age with optional skip/trim, so a region reused in rotation
among k others costs about log2(k) bits instead of log2(window) + log2(length).
Sources are promoted *unpatched* so repeats cite the ancestor, not a sibling.
A reference may carry up to 64 edits; the alignment minimises estimated bit
cost (banded Viterbi), not edit count. Streams may use an adaptive range coder
(`adaptive.py`, modes 4 and 5) that transmits no tables.

On the 32 KiB synthetic matrix with window 16 KiB, against the previous LZ7X
two-edit codec: L256/1% mixed 1656 -> 1325 bytes (bound 947), L64/5% sub
4109 -> 3224 (bound 1765), L1024/5% mixed 4288 -> 3589 (bound 2937). Short text
inputs still lose to zlib: patching pays about log2(L) bits per edit and text
repeats are short. See `FORMAT.md` for the phrase-book rules.

```bash
./lzwx --help   # unchanged; the new paths are in arch.py
python3 arch.py --mode compress --algo lz77p --max-dist 8 --use-transposition \
  --report structure.html input.bin output.lz7p
python3 app.py            # local explorer at http://127.0.0.1:8765
```

`--report out.html|out.md` writes a structure report: repeat families (ancestor
sequences) ranked by *surprise* = explained bits x share of copies that carry
edits, with edit positions tinted on each consensus, loci and edit scripts,
derivation depth (families composed of earlier families), a coverage ribbon and
the grammar line of family ids. `app.py` serves a single-page explorer over the
same analysis for your own inputs (stdlib only; inputs up to 96 KB).

## Usage

Requires Python 3.10 or later; no third-party dependencies.

```bash
# Fuzzy LZW, with at most two edits per phrase
./lzwx input.txt output.lzwx
./unlzwx output.lzwx restored.txt

# Exact-only LZW-X control, retaining the same dictionary convention and format
./lzwx --max-dist 0 input.txt exact.lzwx

# LZ77 with sparse patches; use --max-dist 0 for its exact-only control
python3 arch.py --mode compress --algo lz77x --use-transposition \
  --stats-json stats.json input.txt output.lz77x
python3 arch.py --mode decompress output.lz77x restored.txt
```

`--dict-size` sets the dictionary limit for LZW and LZW-X, and the window size for
LZ77-X. `--candidates` controls the bounded shortlist. Substitutions are enabled by
default; `--no-substitution` disables them. Adjacent transpositions are optional.
`--max-dist` accepts 0 through 8. LZW fuzzy search has a 256-byte scope; LZ77 copies
have a maximum source length of 1,024 bytes. Whole files are buffered in memory.

New archives use version 4; existing version-3 archives remain readable. See
[FORMAT.md](FORMAT.md) for the wire layout and dictionary/patch semantics.

## Reproduce the measurements

```bash
# Three repetitions, bundled-file prefixes and independent witnesses
python3 benchmarks.py --repeats 3 --witnesses

# Full bundled files, one repetition
python3 benchmarks.py --full --real-only --repeats 1 \
  --output benchmark_full.json --markdown BENCHMARK_FULL.md

# Phrase length × mutation rate × edit type, with a fixed seed
python3 benchmarks.py --matrix --synthetic-only --synthetic-size 32768 \
  --repeats 1 --variants compact-lzw lzwx-exact lzwx-fuzzy \
  lz77-exact lz77-fuzzy zlib-6 \
  --output benchmark_matrix.json --markdown BENCHMARK_MATRIX.md

python3 -m unittest discover -s tests -p test_improvements.py -v
python3 tests/test_compression.py

# Run these separately from codec timing jobs
python3 measure_alignment.py
python3 measure_references.py
python3 measure_references.py --report benchmark_full.json --output reference_full.json
python3 summarize_results.py
```

The benchmark loads the original implementation read-only from Git revision
`ca1b192a367397ca54fada3f9b4ad1b37b55ce97`. It compares original LZW/LZW-X, compact
LZW, revised LZW-X with and without edits, LZ77 with and without edits, and native
zlib level 6. zlib provides a practical reference, not a Python speed comparison.
Synthetic mutation rates are nominal edit-attempt probabilities after warmup;
transposing equal bases or attempting a transposition at the final byte can leave
the sequence unchanged. Every measured output must round-trip. JSON reports include input and source
hashes, individual timing samples, model bytes, payload bytes, and edit counts.

The deterministic tests cover every feasible prefix endpoint against an
independent full-matrix alignment oracle on small strings; actual emission of all
four edit types; dictionary saturation; implicit trie nodes; overlapping exact
LZ77 copies; window expiry; boundary edits; truncation/checksum failures; normalized
models; and version-3 fixtures. The original test runner additionally checks local
system files, so its exact case count depends on the host.

## License

GNU AGPLv3. The original concept draws on sequence alignment and edit-distance
modeling; this remains a research implementation, not a production compressor.
