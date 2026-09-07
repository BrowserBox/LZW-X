# Future directions

Status: proposed research following checkpoint `6c2933f`. These experiments have
not been implemented or measured. Current evidence is in [RESULTS.md](RESULTS.md);
reproduction commands are in [README.md](README.md).

## Assessment

Further work is justified, with the LZ77 patching path as the first priority. A
long reference can survive several isolated changes when a patch costs less than
restarting exact references. The important comparison is the complete encoded
cost of both alternatives over the same input span.

The current evidence is encouraging but limited:

- Patched LZ77 improved all 24 nonzero-mutation settings in the synthetic matrix,
  with a maximum saving of 15.10%. These settings share one seed and generator.
- The five 64 KiB DNA samples saved 1.75–13.60% against the strengthened exact
  control, at approximately 2.2–4.2 times its encoding time.
- Full-file LZ77 patch gains ranged from a slight regression to 0.373%. The fresh
  binary mutation witness grew by 4.04%.
- Fuzzy LZW saved 19.03% on generated JSON records, but its results were less
  consistent and its encoding cost was much higher than its exact-only control.
- Compact stream/model encoding is a separate improvement. Its 9.73–34.44%
  savings on full bundled files must not be credited to patching.

The evidence supports a possible specialized optimization. A general-purpose
advantage, or novelty of the broader concept, has not been established.

## Prioritized experiments

| Order | Experiment | Question to resolve |
|---|---|---|
| 1 | Prices learned from actual encoded streams | Are patches selected because they save bits, or because the estimates overprice exact alternatives? |
| 2 | Stronger exact controls and a Zstandard reference | Do gains survive inexpensive continuation with recent reference distances? |
| 3 | Candidate reuse and block parsing | Can the same or better decisions be made with substantially less search and lookahead work? |
| 4 | Edits covering runs of bytes | Can clustered changes be represented efficiently without spending one edit-budget unit per byte? |
| 5 | Per-block exact/patched/raw selection | Can a practical encoder avoid size regressions while keeping selection overhead acceptable? |

### 1. Learn prices from the stream models

`fuzzy_lzw.py` uses smoothed online code prices; `lz77x.py` still uses simple
length/distance priors. These are estimates, while `wire.py` ultimately chooses
among constant, varint, packed-bit, and arithmetic representations. A frequent
reference distance can cost much less than the parser predicts. Overpricing
repeated exact references can make merging them with a patch look attractive
when the resulting archive is larger.

Start with an exact parse of a block, derive symbol prices from its stream
histograms, and reparse using those prices. Use smoothed priors for previously
unseen edit symbols. Try one or two repricing passes and retain the smallest
complete encoded result, including model tables and framing. Record predicted
savings versus realized byte changes and include every pass in timing results.

This is the first implementation experiment. It directly addresses the observed
regressions without expanding the search space.

### 2. Strengthen exact controls

Keep the current shared short- and long-seed retrieval for the default two-edit
LZ77 comparison. Extend the exact baseline with inexpensive reuse of recent
reference distances, and apply the same facility to the patched variant. A
`copy → literal → copy` sequence may already encode a disruption cheaply.
Zstandard explicitly supports repeated offsets; see
[RFC 8878](https://www.rfc-editor.org/rfc/rfc8878.html).

Add Zstandard to the practical reference measurements alongside zlib, bzip2, and
LZMA. Record versions, settings, window sizes, and memory limits. External codecs
are practical comparisons; an equally optimized exact-only implementation
remains the control for attributing gains to patches.

If recent-offset coding substantially erases the patch advantage, investigate
whether improved reference continuation is the simpler useful result.

### 3. Reuse candidates and improve block parsing

Investigate generating a bounded set of candidate references once per block and
reusing it across pricing passes. Current speculative lookahead repeatedly
performs related work. Cache validity must respect reference availability,
window expiry, and candidate limits; a result computed against one history
cannot automatically be reused against another.

For LZ77, explore a shortest-path parser over a fixed candidate set with fixed
estimated prices. Include literal-run boundaries and their encoding costs. If
recent-offset coding is added, its history becomes parser state; a position-only
DP would no longer represent all costs correctly. Bounded beam search is an
alternative when the state space becomes too large.

LZW needs separate treatment because dictionary construction depends on earlier
parse choices. Preserve speculative dictionary state when comparing branches.
Prioritize LZ77 before attempting more expensive LZW parsing.

After these changes, profile again. Move proven hot loops into native code only
when warranted, and optimize the exact control comparably. Measure decoding time
and peak encoder memory as well as encoding speed.

### 4. Add edits covering runs

The current budget counts individual substitutions, insertions, deletions, and
transpositions. A 20-byte insertion therefore exceeds the supported budget even
when two long matching regions surround it.

Explore insertion, deletion, and replacement runs: one operation plus a length
and any new bytes. Charge an operation-opening cost plus the cost of its extent
and payload. Adjust candidate recovery to find matching anchors after larger
shifts, with explicit work limits.

Test changed record fields and clustered sequence mutations. Compare every run
against splitting the reference into exact copies and literal runs. New wire
operations require a new format version and explicit decoder compatibility tests.

### 5. Select a representation per block

Try encoding eligible blocks as exact, patched, and raw data, then select the
smallest complete representation, including mode signalling and model overhead.
Specify dictionary/history rules across block boundaries so each choice is
unambiguous to the decoder. Whole-file raw fallback is also worth measuring,
since LZW currently expands unrelated input.

A full trial of every mode may be too expensive. Evaluate sampled or yield-based
search gating, with periodic probes so the encoder can recover after a change in
data characteristics. Charge trial and gating work to total encoding time.

Always publish ungated exact-versus-patched results alongside automatic mode
selection. A selector that chooses exact encoding everywhere demonstrates a
useful fallback, not a patching advantage.

## Evaluation plan and decision criteria

Expand the corpus before tuning thresholds further:

- Use held-out versioned source/configuration files, structured records, binary
  revisions, and related sequence datasets with clear provenance.
- Separate related files or versions used for tuning from those used to evaluate
  the result. Use several synthetic seeds and preserve input hashes.
- Sweep window size, reference scope, edit budget, and candidate count. Match
  search settings between controls, including when changing the edit budget.
- Retain zero-mutation, unrelated, already-compressed, boundary-edit, clustered
  edit, and phase-change witnesses. Report regressions and ties.

For each change, record total archive bytes, model/framing bytes, edited coverage,
encoding and decoding times, and peak memory. Time comparable implementations
under the same conditions; keep memory instrumentation separate from timing.
Every measured output must round-trip. Preserve the current compatibility,
malformed-input, alignment-oracle, and active-edit tests.

Agree on target workloads and acceptable CPU/memory costs before selecting a
winner. Continue toward a practical implementation if savings survive stronger
exact coding and held-out data at that agreed cost. If the advantage disappears,
retain the independently useful format and search improvements and reconsider
whether explicit patches earn their complexity.

## Related work and research contribution

The idea belongs to established delta-compression territory. VCDIFF represents
differences using COPY, ADD, and RUN instructions; see
[RFC 3284](https://www.rfc-editor.org/rfc/rfc3284.html). This is context, not a
complete prior-art review. Any research claim should identify the specific
contribution in candidate search, patch representation, parsing, or the measured
speed/size tradeoff.

The next checkpoint should address pricing accuracy and stronger exact controls
before broadening the edit search.
