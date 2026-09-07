# Measured codec results

Python 3.14.4; macOS-26.5.2-arm64-arm-64bit-Mach-O. Original revision `ca1b192a367397ca54fada3f9b4ad1b37b55ce97`.

Dictionary/window: 16,384; candidates: 16; repetitions: 1 (median times). All results round-tripped.

Times include tokenization, entropy coding, and framing. zlib is a native-code reference; its speed is not a Python implementation comparison. Fuzzy variants enable transpositions. Both LZ77 controls use the same short- and long-seed candidate retrieval. Synthetic sequences have eight seeded DNA templates, two unmutated warmup passes, then independent mutations at the named per-byte rate. No exact/fuzzy fallback hides regressions.

| Dataset | Input bytes | Original LZW-X | Compact LZW | LZW-X exact | LZW-X fuzzy | LZ77 exact | LZ77 fuzzy | zlib-6 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| karamazov.txt | 2,042,003 | 932,908 | 847,467 | 841,554 | 845,727 | 816,759 | 816,795 | 746,203 |
| megavirus.fasta.txt | 1,277,237 | 440,289 | 328,611 | 328,367 | 328,757 | 314,865 | 314,706 | 367,008 |
| std_image.h | 283,010 | 203,372 | 133,173 | 133,524 | 128,631 | 77,994 | 77,703 | 69,788 |

Positive savings mean fuzzy output is smaller than its exact-only control.

| Dataset | Codec | Size saving | Exact encode s | Fuzzy encode s | Exact decode s | Fuzzy decode s | Edited references | Edited bytes |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| karamazov.txt | lzwx | -0.50% | 4.318 | 129.542 | 3.671 | 3.400 | 27,775 | 213,898 |
| karamazov.txt | lz77 | -0.00% | 15.438 | 40.061 | 3.481 | 3.304 | 16 | 593 |
| megavirus.fasta.txt | lzwx | -0.12% | 1.299 | 33.131 | 0.167 | 0.270 | 1 | 7 |
| megavirus.fasta.txt | lz77 | +0.05% | 42.698 | 146.741 | 1.579 | 1.541 | 171 | 8,719 |
| std_image.h | lzwx | +3.66% | 0.460 | 15.545 | 0.071 | 0.137 | 3,960 | 38,980 |
| std_image.h | lz77 | +0.37% | 2.506 | 6.623 | 0.195 | 0.193 | 345 | 22,725 |

Complete measurements, stream/model sizes, operation counts, input hashes, and individual timing samples are in the accompanying JSON file.
