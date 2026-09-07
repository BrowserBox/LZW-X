# Interpretation of measured results

Positive size savings mean fewer total archive bytes, including models and framing. Both LZ77 variants use the same short- and long-seed retrieval. There is no automatic exact/fuzzy fallback. Every benchmark result round-tripped.

## Full bundled files

One repetition per variant; dictionary/window limit 16,384. The format comparison holds the classic LZW token stream fixed and changes its representation.

| File | Input bytes | Original LZW → compact LZW | Format saving | LZW-X patch saving | LZ77 patch saving |
|---|---:|---:|---:|---:|---:|
| karamazov.txt | 2,042,003 | 938,823 → 847,467 | +9.73% | -0.50% | -0.004% |
| megavirus.fasta.txt | 1,277,237 | 440,135 → 328,611 | +25.34% | -0.12% | +0.050% |
| std_image.h | 283,010 | 203,138 → 133,173 | +34.44% | +3.66% | +0.373% |

## Controlled 64 KiB mutation samples

Times are medians of three repetitions. Templates are selected from eight DNA sequences with two unmutated warmup passes. Rates are nominal edit-attempt probabilities per byte after warmup; transpositions of equal bases or at the final byte can be no-ops. These are designed workloads, not evidence of a universal advantage.

| Template / mutation | LZW-X saving | Strong exact LZ77 → patched | LZ77 saving | LZ77 encode cost |
|---|---:|---:|---:|---:|
| dna-L64-p0.01-sub | +7.90% | 3,266 → 3,209 | +1.75% | 4.15× |
| dna-L256-p0.01-mixed | -0.16% | 3,332 → 2,879 | +13.60% | 3.56× |
| dna-L1024-p0.001-mixed | +0.00% | 3,801 → 3,672 | +3.39% | 2.25× |
| dna-L1024-p0.01-mixed | -0.05% | 5,441 → 5,048 | +7.22% | 2.17× |
| dna-L1024-p0.05-mixed | +0.00% | 10,490 → 9,698 | +7.55% | 3.08× |

## Independent witnesses

| Witness | LZW-X saving | LZ77 saving |
|---|---:|---:|
| logs | +1.19% | -1.27% |
| random | +0.00% | +0.00% |
| witness-exact-periodic | +0.00% | +0.00% |
| witness-boundary-sub | +0.07% | -1.89% |
| witness-boundary-ins | +5.25% | +4.80% |
| witness-boundary-del | -0.03% | -0.27% |
| witness-boundary-trans | -0.10% | +3.18% |
| witness-fresh-binary-edits | +0.00% | -4.04% |
| witness-phase-change | +0.00% | +0.00% |
| witness-tiny-period-indels | -0.57% | +0.00% |
| witness-already-compressed | +0.00% | +0.00% |
| witness-all-bytes | +0.00% | +0.00% |
| witness-json-records | +19.03% | +0.26% |

## Mutation matrix

36 settings: template lengths 64/256/1,024; rates 0/1%/5%; substitution/insertion/deletion/mixed edits, at 32 KiB per input. One fixed seed and one timing repetition. Zero-rate edit-type rows duplicate the same data; these counts are descriptive, not independent statistical trials.

| Codec | Smaller / equal / larger | Best saving | Worst saving |
|---|---:|---:|---:|
| lzwx | 11 / 13 / 12 | +13.20% | -0.36% |
| lz77 | 24 / 12 / 0 | +15.10% | +0.00% |

## Practical native-code references on full files

Different dictionaries/models: these compare practical output sizes, not isolated patching gains or Python implementation speed. Default bzip2 level 9 and LZMA preset 6 can use much larger contexts than the 16 KiB experimental window.

| File | Patched LZ77 | zlib-6 | bzip2-9 | LZMA-6 |
|---|---:|---:|---:|---:|
| karamazov.txt | 816,795 | 746,203 | 539,571 | 582,332 |
| megavirus.fasta.txt | 314,706 | 367,008 | 345,165 | 321,232 |
| std_image.h | 77,703 | 69,788 | 60,359 | 59,228 |

## Alignment allocation

Peak Python allocations are measured in separate instrumented runs; timings exclude memory instrumentation. All cases have one substitution and edit budget 2.

| Source bytes | Original matrix peak | Band score-only peak | Band traceback peak |
|---:|---:|---:|---:|
| 64 | 38,488 B | 1,080 B | 45,856 B |
| 256 | 545,496 B | 1,112 B | 177,984 B |
| 1,024 | 8,471,992 B | 1,784 B | 935,840 B |

The three main reports contain **756 successful timed compression/decompression round trips**. Unit tests additionally exercise active edits, all small-string alignment endpoints, boundary conditions, malformed inputs, legacy decoding, and CLI behavior.

## What the evidence supports

- Compact model/stream encoding is a separate, substantial improvement over the original format.
- Patching can reduce size on repeated data with sparse changes, especially with longer LZ77 references.
- The benefit depends on the workload and exact-search strength; regressions and ties remain.
- Fuzzy encoding costs more CPU than its revised exact-only controls. Compact band storage alone does not eliminate candidate-search and lookahead costs.
- Whole-file buffering, fixed search budgets, heuristic prices, and a single DNA seed limit these conclusions.
- LZW streams can still expand unrelated data; there is no whole-file raw-data fallback.

Detailed tables: [samples and witnesses](BENCHMARKS.md), [full files](BENCHMARK_FULL.md), [mutation matrix](BENCHMARK_MATRIX.md). The corresponding JSON files preserve source/input hashes, stream accounting, edit operations, and all timing samples.
