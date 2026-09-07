#!/usr/bin/env python3
"""Build a compact interpretation from the saved, verified benchmark reports."""
import json
from pathlib import Path


def load(name):
    return json.loads(Path(name).read_text())


def rows(dataset):
    return {item['variant']: item for item in dataset['results']}


def gain(exact, fuzzy):
    return 100 * (1 - fuzzy['compressed_bytes'] / exact['compressed_bytes'])


def main():
    samples, full, matrix = map(load, ('benchmark_results.json', 'benchmark_full.json', 'benchmark_matrix.json'))
    lines = ['# Interpretation of measured results', '',
             'Positive size savings mean fewer total archive bytes, including models and framing. '
             'Both LZ77 variants use the same short- and long-seed retrieval. There is no '
             'automatic exact/fuzzy fallback. Every benchmark result round-tripped.', '',
             '## Full bundled files', '',
             'One repetition per variant; dictionary/window limit 16,384. The format comparison '
             'holds the classic LZW token stream fixed and changes its representation.', '',
             '| File | Input bytes | Original LZW → compact LZW | Format saving | LZW-X patch saving | LZ77 patch saving |',
             '|---|---:|---:|---:|---:|---:|']
    for dataset in full['datasets']:
        r = rows(dataset)
        lines.append(f"| {dataset['name']} | {dataset['input_bytes']:,} | "
                     f"{r['original-lzw']['compressed_bytes']:,} → {r['compact-lzw']['compressed_bytes']:,} | "
                     f"{gain(r['original-lzw'], r['compact-lzw']):+.2f}% | "
                     f"{gain(r['lzwx-exact'], r['lzwx-fuzzy']):+.2f}% | "
                     f"{gain(r['lz77-exact'], r['lz77-fuzzy']):+.3f}% |")
    lines += ['', '## Controlled 64 KiB mutation samples', '',
              'Times are medians of three repetitions. Templates are selected from eight DNA '
              'sequences with two unmutated warmup passes. Rates are nominal edit-attempt probabilities '
              'per byte after warmup; transpositions of equal bases or at the final byte can be no-ops. '
              'These are designed workloads, not evidence of a universal advantage.', '',
              '| Template / mutation | LZW-X saving | Strong exact LZ77 → patched | LZ77 saving | LZ77 encode cost |',
              '|---|---:|---:|---:|---:|']
    for dataset in samples['datasets']:
        if not dataset['name'].startswith('dna-'):
            continue
        r = rows(dataset)
        lines.append(f"| {dataset['name']} | {gain(r['lzwx-exact'], r['lzwx-fuzzy']):+.2f}% | "
                     f"{r['lz77-exact']['compressed_bytes']:,} → {r['lz77-fuzzy']['compressed_bytes']:,} | "
                     f"{gain(r['lz77-exact'], r['lz77-fuzzy']):+.2f}% | "
                     f"{r['lz77-fuzzy']['compression_seconds'] / r['lz77-exact']['compression_seconds']:.2f}× |")
    lines += ['', '## Independent witnesses', '',
              '| Witness | LZW-X saving | LZ77 saving |', '|---|---:|---:|']
    for dataset in samples['datasets']:
        if not dataset['name'].startswith('witness-') and dataset['name'] not in ('logs', 'random'):
            continue
        r = rows(dataset)
        lines.append(f"| {dataset['name']} | {gain(r['lzwx-exact'], r['lzwx-fuzzy']):+.2f}% | "
                     f"{gain(r['lz77-exact'], r['lz77-fuzzy']):+.2f}% |")
    lines += ['', '## Mutation matrix', '',
              '36 settings: template lengths 64/256/1,024; rates 0/1%/5%; '
              'substitution/insertion/deletion/mixed edits, at 32 KiB per input. One fixed seed '
              'and one timing repetition. Zero-rate edit-type rows duplicate the same data; '
              'these counts are descriptive, not independent statistical trials.', '',
              '| Codec | Smaller / equal / larger | Best saving | Worst saving |', '|---|---:|---:|---:|']
    for codec in ('lzwx', 'lz77'):
        gains = []
        for dataset in matrix['datasets']:
            if dataset['name'].startswith('dna-'):
                r = rows(dataset)
                gains.append(gain(r[codec + '-exact'], r[codec + '-fuzzy']))
        lines.append(f"| {codec} | {sum(g > 0 for g in gains)} / {sum(g == 0 for g in gains)} / "
                     f"{sum(g < 0 for g in gains)} | {max(gains):+.2f}% | {min(gains):+.2f}% |")
    references = load('reference_full.json')
    lines += ['', '## Practical native-code references on full files', '',
              'Different dictionaries/models: these compare practical output sizes, not isolated '
              'patching gains or Python implementation speed. Default bzip2 level 9 and LZMA '
              'preset 6 can use much larger contexts than the 16 KiB experimental window.', '',
              '| File | Patched LZ77 | zlib-6 | bzip2-9 | LZMA-6 |', '|---|---:|---:|---:|---:|']
    for dataset in full['datasets']:
        native = {r['variant']: r for r in references['results'] if r['dataset'] == dataset['name']}
        r = rows(dataset)
        lines.append(f"| {dataset['name']} | {r['lz77-fuzzy']['compressed_bytes']:,} | " +
                     ' | '.join(f"{native[name]['compressed_bytes']:,}" for name in ('zlib-6', 'bzip2-9', 'lzma-6')) + ' |')
    memory = load('alignment_results.json')
    lines += ['', '## Alignment allocation', '',
              'Peak Python allocations are measured in separate instrumented runs; timings '
              'exclude memory instrumentation. All cases have one substitution and edit budget 2.', '',
              '| Source bytes | Original matrix peak | Band score-only peak | Band traceback peak |',
              '|---:|---:|---:|---:|']
    for length in (64, 256, 1024):
        peaks = {r['variant']: r['peak_python_bytes'] for r in memory['rows'] if r['length'] == length}
        lines.append(f'| {length:,} | ' + ' | '.join(f'{peaks[name]:,} B' for name in
                     ('original-full-allocation', 'compact-band-score', 'compact-band-traceback')) + ' |')
    jobs = sum(d['environment']['repeats'] * sum(len(ds['results']) for ds in d['datasets'])
               for d in (samples, full, matrix))
    lines += ['', f'The three main reports contain **{jobs} successful timed compression/decompression round trips**. '
              'Unit tests additionally exercise active edits, all small-string alignment endpoints, '
              'boundary conditions, malformed inputs, legacy decoding, and CLI behavior.', '',
              '## What the evidence supports', '',
              '- Compact model/stream encoding is a separate, substantial improvement over the original format.',
              '- Patching can reduce size on repeated data with sparse changes, especially with longer LZ77 references.',
              '- The benefit depends on the workload and exact-search strength; regressions and ties remain.',
              '- Fuzzy encoding costs more CPU than its revised exact-only controls. Compact band storage alone does not eliminate candidate-search and lookahead costs.',
              '- Whole-file buffering, fixed search budgets, heuristic prices, and a single DNA seed limit these conclusions.',
              '- LZW streams can still expand unrelated data; there is no whole-file raw-data fallback.', '',
              'Detailed tables: [samples and witnesses](BENCHMARKS.md), [full files](BENCHMARK_FULL.md), '
              '[mutation matrix](BENCHMARK_MATRIX.md). The corresponding JSON files preserve '
              'source/input hashes, stream accounting, edit operations, and all timing samples.', '']
    Path('RESULTS.md').write_text('\n'.join(lines))
    print('\n'.join(lines))


if __name__ == '__main__':
    main()
