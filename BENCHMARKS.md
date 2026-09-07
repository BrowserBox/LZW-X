# Measured codec results

Python 3.14.4; macOS-26.5.2-arm64-arm-64bit-Mach-O. Original revision `ca1b192a367397ca54fada3f9b4ad1b37b55ce97`.

Dictionary/window: 16,384; candidates: 16; repetitions: 3 (median times). All results round-tripped.

Times include tokenization, entropy coding, and framing. zlib is a native-code reference; its speed is not a Python implementation comparison. Fuzzy variants enable transpositions. Both LZ77 controls use the same short- and long-seed candidate retrieval. Synthetic sequences have eight seeded DNA templates, two unmutated warmup passes, then independent mutations at the named per-byte rate. No exact/fuzzy fallback hides regressions.

| Dataset | Input bytes | Original LZW-X | Compact LZW | LZW-X exact | LZW-X fuzzy | LZ77 exact | LZ77 fuzzy | zlib-6 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| karamazov.txt | 100,000 | 118,919 | 46,133 | 46,161 | 46,343 | 41,028 | 41,043 | 38,448 |
| megavirus.fasta.txt | 100,000 | 87,920 | 28,408 | 28,445 | 28,412 | 24,965 | 24,947 | 28,842 |
| std_image.h | 100,000 | 113,856 | 48,106 | 48,289 | 46,732 | 28,875 | 28,814 | 25,955 |
| dna-L64-p0.01-sub | 65,536 | 55,977 | 11,841 | 11,806 | 10,873 | 3,266 | 3,209 | 3,606 |
| dna-L256-p0.01-mixed | 65,536 | 74,387 | 17,585 | 17,530 | 17,558 | 3,332 | 2,879 | 3,801 |
| dna-L1024-p0.001-mixed | 65,536 | 67,894 | 19,959 | 19,961 | 19,961 | 3,801 | 3,672 | 7,567 |
| dna-L1024-p0.01-mixed | 65,536 | 67,684 | 19,972 | 19,996 | 20,006 | 5,441 | 5,048 | 7,838 |
| dna-L1024-p0.05-mixed | 65,536 | 65,299 | 20,229 | 20,257 | 20,257 | 10,490 | 9,698 | 13,703 |
| logs | 50,096 | 35,117 | 8,710 | 8,724 | 8,620 | 6,236 | 6,315 | 5,727 |
| random | 65,536 | 126,639 | 81,461 | 81,476 | 81,476 | 65,591 | 65,591 | 65,562 |
| witness-exact-periodic | 65,536 | 53,505 | 9,230 | 9,244 | 9,244 | 323 | 323 | 608 |
| witness-boundary-sub | 65,536 | 53,891 | 9,381 | 9,395 | 9,388 | 371 | 378 | 768 |
| witness-boundary-ins | 65,536 | 52,733 | 9,540 | 9,554 | 9,052 | 854 | 813 | 1,375 |
| witness-boundary-del | 65,536 | 53,245 | 9,270 | 9,284 | 9,287 | 376 | 377 | 793 |
| witness-boundary-trans | 65,536 | 54,275 | 9,449 | 9,463 | 9,472 | 377 | 365 | 773 |
| witness-fresh-binary-edits | 65,536 | 53,457 | 10,481 | 10,495 | 10,495 | 1,981 | 2,061 | 2,351 |
| witness-phase-change | 65,536 | 62,762 | 46,587 | 46,626 | 46,626 | 22,185 | 22,185 | 22,460 |
| witness-tiny-period-indels | 65,536 | 5,176 | 914 | 1,048 | 1,054 | 118 | 118 | 313 |
| witness-already-compressed | 65,562 | 127,026 | 81,590 | 81,605 | 81,605 | 65,614 | 65,614 | 65,588 |
| witness-all-bytes | 65,536 | 54,226 | 9,230 | 9,244 | 9,244 | 323 | 323 | 585 |
| witness-json-records | 65,536 | 36,773 | 9,049 | 9,063 | 7,338 | 5,731 | 5,716 | 5,300 |

Positive savings mean fuzzy output is smaller than its exact-only control.

| Dataset | Codec | Size saving | Exact encode s | Fuzzy encode s | Exact decode s | Fuzzy decode s | Edited references | Edited bytes |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| karamazov.txt | lzwx | -0.39% | 0.245 | 5.260 | 0.030 | 0.054 | 1,138 | 8,838 |
| karamazov.txt | lz77 | -0.04% | 0.771 | 1.947 | 0.108 | 0.117 | 3 | 109 |
| megavirus.fasta.txt | lzwx | +0.12% | 0.142 | 3.247 | 0.017 | 0.026 | 1 | 7 |
| megavirus.fasta.txt | lz77 | +0.07% | 3.719 | 12.504 | 0.145 | 0.134 | 31 | 1,644 |
| std_image.h | lzwx | +3.22% | 0.205 | 6.020 | 0.029 | 0.063 | 1,590 | 16,295 |
| std_image.h | lz77 | +0.21% | 1.015 | 2.738 | 0.089 | 0.087 | 110 | 7,844 |
| dna-L64-p0.01-sub | lzwx | +7.90% | 0.078 | 3.070 | 0.009 | 0.020 | 920 | 22,031 |
| dna-L64-p0.01-sub | lz77 | +1.75% | 0.440 | 1.828 | 0.013 | 0.012 | 319 | 33,718 |
| dna-L256-p0.01-mixed | lzwx | -0.16% | 0.124 | 3.090 | 0.016 | 0.028 | 41 | 510 |
| dna-L256-p0.01-mixed | lz77 | +13.60% | 0.395 | 1.403 | 0.016 | 0.010 | 276 | 49,888 |
| dna-L1024-p0.001-mixed | lzwx | +0.00% | 0.130 | 2.403 | 0.017 | 0.016 | 0 | 0 |
| dna-L1024-p0.001-mixed | lz77 | +3.39% | 0.367 | 0.824 | 0.027 | 0.026 | 26 | 22,925 |
| dna-L1024-p0.01-mixed | lzwx | -0.05% | 0.131 | 2.753 | 0.017 | 0.028 | 1 | 9 |
| dna-L1024-p0.01-mixed | lz77 | +7.22% | 0.532 | 1.156 | 0.040 | 0.030 | 241 | 41,776 |
| dna-L1024-p0.05-mixed | lzwx | +0.00% | 0.164 | 2.458 | 0.019 | 0.016 | 0 | 0 |
| dna-L1024-p0.05-mixed | lz77 | +7.55% | 0.876 | 2.694 | 0.070 | 0.062 | 626 | 33,529 |
| logs | lzwx | +1.19% | 0.070 | 3.553 | 0.009 | 0.029 | 1,315 | 24,363 |
| logs | lz77 | -1.27% | 0.664 | 1.438 | 0.019 | 0.020 | 122 | 4,966 |
| random | lzwx | +0.00% | 0.435 | 0.575 | 0.386 | 0.370 | 0 | 0 |
| random | lz77 | +0.00% | 0.724 | 0.783 | 0.015 | 0.014 | 0 | 0 |
| witness-exact-periodic | lzwx | +0.00% | 0.084 | 0.470 | 0.008 | 0.007 | 0 | 0 |
| witness-exact-periodic | lz77 | +0.00% | 0.097 | 0.110 | 0.004 | 0.005 | 0 | 0 |
| witness-boundary-sub | lzwx | +0.07% | 0.081 | 0.576 | 0.008 | 0.012 | 4 | 136 |
| witness-boundary-sub | lz77 | -1.89% | 0.103 | 0.126 | 0.005 | 0.005 | 1 | 639 |
| witness-boundary-ins | lzwx | +5.25% | 0.080 | 2.643 | 0.008 | 0.012 | 179 | 5,386 |
| witness-boundary-ins | lz77 | +4.80% | 0.224 | 0.857 | 0.005 | 0.002 | 61 | 60,696 |
| witness-boundary-del | lzwx | -0.03% | 0.083 | 0.644 | 0.009 | 0.012 | 3 | 71 |
| witness-boundary-del | lz77 | -0.27% | 0.105 | 0.130 | 0.004 | 0.004 | 1 | 1,019 |
| witness-boundary-trans | lzwx | -0.10% | 0.077 | 0.507 | 0.008 | 0.012 | 3 | 26 |
| witness-boundary-trans | lz77 | +3.18% | 0.101 | 0.113 | 0.004 | 0.004 | 4 | 3,455 |
| witness-fresh-binary-edits | lzwx | +0.00% | 0.080 | 1.113 | 0.008 | 0.009 | 0 | 0 |
| witness-fresh-binary-edits | lz77 | -4.04% | 0.296 | 1.111 | 0.005 | 0.004 | 184 | 44,355 |
| witness-phase-change | lzwx | +0.00% | 0.265 | 1.387 | 0.214 | 0.218 | 0 | 0 |
| witness-phase-change | lz77 | +0.00% | 0.309 | 0.314 | 0.008 | 0.008 | 0 | 0 |
| witness-tiny-period-indels | lzwx | -0.57% | 0.021 | 1.082 | 0.001 | 0.002 | 3 | 496 |
| witness-tiny-period-indels | lz77 | +0.00% | 0.114 | 0.122 | 0.004 | 0.004 | 0 | 0 |
| witness-already-compressed | lzwx | +0.00% | 0.389 | 0.548 | 0.338 | 0.355 | 0 | 0 |
| witness-already-compressed | lz77 | +0.00% | 0.702 | 0.706 | 0.014 | 0.014 | 0 | 0 |
| witness-all-bytes | lzwx | +0.00% | 0.072 | 0.386 | 0.007 | 0.007 | 0 | 0 |
| witness-all-bytes | lz77 | +0.00% | 0.097 | 0.109 | 0.004 | 0.005 | 0 | 0 |
| witness-json-records | lzwx | +19.03% | 0.067 | 3.878 | 0.007 | 0.020 | 975 | 36,974 |
| witness-json-records | lz77 | +0.26% | 0.730 | 2.356 | 0.022 | 0.023 | 254 | 17,304 |

Complete measurements, stream/model sizes, operation counts, input hashes, and individual timing samples are in the accompanying JSON file.
