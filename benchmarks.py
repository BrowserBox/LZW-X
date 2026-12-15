#!/usr/bin/env python3
"""Reproducible codec ablations; every timed result must round-trip.

The original implementation is loaded read-only from a pinned Git revision.
No working-tree files are replaced. Timings include framing and entropy coding.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import platform
import random
import statistics
import struct
import subprocess
import sys
import time
import types
import zlib

import arch

ROOT = Path(__file__).resolve().parent
BASELINE = 'ca1b192a367397ca54fada3f9b4ad1b37b55ce97'
VARIANTS = ('original-lzw', 'original-lzwx', 'compact-lzw', 'lzwx-exact',
            'lzwx-fuzzy', 'lz77-exact', 'lz77-fuzzy',
            'lz77p-exact', 'lz77p-fuzzy', 'lz77p-fuzzy32', 'zlib-6')


def original_module(revision):
    source = subprocess.check_output(['git', 'show', f'{revision}:arch.py'], cwd=ROOT)
    module = types.ModuleType('benchmark_original')
    sys.modules[module.__name__] = module
    exec(compile(source, f'{revision}:arch.py', 'exec'), module.__dict__)
    return module


def synthetic(length, rate, operation, size, seed=42):
    """Eight repeated templates, independently mutated per byte after warmup."""
    rng = random.Random(seed)
    templates = [bytes(rng.choice(b'ACGT') for _ in range(length)) for _ in range(8)]
    output = bytearray(b''.join(templates) * 2)
    while len(output) < size:
        template = rng.choice(templates)
        mutated = bytearray()
        at = 0
        while at < len(template):
            byte = template[at]
            if rng.random() < rate:
                op = rng.choice(('sub', 'ins', 'del', 'trans')) if operation == 'mixed' else operation
                if op == 'sub':
                    mutated.append(rng.choice([b for b in b'ACGT' if b != byte]))
                elif op == 'ins':
                    mutated.extend((rng.choice(b'ACGT'), byte))
                elif op == 'del':
                    pass
                elif at + 1 < len(template):
                    mutated.extend((template[at + 1], byte))
                    at += 1
                else:
                    mutated.append(byte)
            else:
                mutated.append(byte)
            at += 1
        output.extend(mutated)
    return bytes(output[:size])


def witnesses(size, seed=2026):
    """Stress cases independent of the DNA/log generators; fixed seeds."""
    rng = random.Random(seed)
    template = rng.randbytes(256)
    def fit(chunks):
        joined = b''.join(chunks)
        return (joined * (size // len(joined) + 1))[:size]
    yield 'witness-exact-periodic', fit([template])
    for operation in ('sub', 'ins', 'del', 'trans'):
        chunks = [template] * 8
        for i in range(128):
            word = bytearray(template)
            at = (0, 1, 127, 254)[i % 4]
            if operation == 'sub':
                word[at] ^= 255
            elif operation == 'ins':
                word[at:at] = bytes([rng.randrange(256)])
            elif operation == 'del':
                del word[at]
            else:
                word[at:at + 2] = word[at:at + 2][::-1]
            chunks.append(bytes(word))
        yield f'witness-boundary-{operation}', fit(chunks)
    # Fresh random mutation values prevent a small set of edited variants from
    # turning into exact repeats after the first pass.
    chunks = [template] * 8
    while sum(map(len, chunks)) < size:
        word = bytearray(template)
        for at in rng.sample(range(256), 2):
            word[at] ^= rng.randrange(1, 256)
        chunks.append(bytes(word))
    yield 'witness-fresh-binary-edits', b''.join(chunks)[:size]
    yield 'witness-phase-change', (b'A' * (size // 3) + rng.randbytes(size // 3)
                                  + fit([template]))[:size]
    yield 'witness-tiny-period-indels', fit([b'ab' * 100, b'ab' * 49 + b'X' + b'ab' * 51,
                                         b'ab' * 49 + b'a' + b'ab' * 50])
    yield 'witness-already-compressed', zlib.compress(rng.randbytes(size), 6)
    yield 'witness-all-bytes', fit([bytes(range(256))])
    records = []
    for i in range(max(1, size // 80)):
        records.append(json.dumps(dict(id=i, active=bool(i % 2),
                          value=rng.randrange(100000), type='telemetry',
                          tags=['sensor', 'batch']), separators=(',', ':')).encode() + b'\n')
    yield 'witness-json-records', b''.join(records)[:size]


def datasets(args):
    if not args.synthetic_only and not args.witness_only:
        for name in ('karamazov.txt', 'megavirus.fasta.txt', 'std_image.h'):
            data = (ROOT / name).read_bytes()
            yield name, data if args.full else data[:args.limit]
    settings = [(64, .01, 'sub'), (256, .01, 'mixed'), (1024, .001, 'mixed'),
                (1024, .01, 'mixed'), (1024, .05, 'mixed')]
    if args.matrix:
        settings = [(length, rate, op) for length in (64, 256, 1024)
                    for rate in (0, .01, .05) for op in ('sub', 'ins', 'del', 'mixed')]
    if not args.real_only and not args.witness_only:
        for length, rate, operation in settings:
            yield f'dna-L{length}-p{rate:g}-{operation}', synthetic(length, rate, operation, args.synthetic_size)
        rng = random.Random(42)
        lines = []
        for i in range(max(1, args.synthetic_size // 75)):
            lines.append(f'2026-01-29 12:{i%60:02d}:{i%60:02d} INFO user_{rng.randrange(50)} '
                         f'{rng.choice(("login", "logout", "view"))} from 192.168.1.{rng.randrange(255)}\n')
        yield 'logs', ''.join(lines).encode()[:args.synthetic_size]
        yield 'random', random.Random(42).randbytes(args.synthetic_size)
    if args.witnesses or args.witness_only:
        yield from witnesses(args.synthetic_size)


def legacy_details(blob):
    f = io.BytesIO(blob)
    f.seek(25)
    streams = f.read(1)[0]
    models = payload = 0
    for _ in range(streams):
        count, distinct = struct.unpack('<QI', f.read(12))
        models += 8 * distinct
        f.seek(8 * distinct, 1)
        size = struct.unpack('<Q', f.read(8))[0]
        payload += size
        f.seek(size, 1)
    return dict(model_bytes=models, payload_bytes=payload,
                framing_bytes=len(blob) - models - payload, edited_phrases=0)


def run_variant(name, data, original, dictionary_size, candidates):
    stats, output = {}, io.BytesIO()
    start = time.perf_counter()
    if name.startswith('original-'):
        algo = name.removeprefix('original-')
        original.write_compressed(output, algo, data, max_dict_size=dictionary_size)
    elif name == 'zlib-6':
        output.write(zlib.compress(data, 6))
    else:
        if name == 'compact-lzw':
            algo = 'lzw'
        elif name.startswith('lz77p-'):
            algo = 'lz77p'
        elif name.startswith('lz77-'):
            algo = 'lz77x'
        else:
            algo = 'lzwx'
        # '-exact' is the control; '-fuzzy' keeps the historical two-edit budget;
        # '-fuzzy32' uses a 32-edit budget (lz77p only, or lz77 would exceed LZ7X).
        budget = 0 if name.endswith('exact') else (32 if name.endswith('fuzzy32') else 2)
        arch.write_compressed(output, algo, data, max_dict_size=dictionary_size,
                              max_dist=budget,
                              use_transposition=True, stats=stats, candidate_limit=candidates)
    compression_seconds = time.perf_counter() - start
    compressed = output.getvalue()
    start = time.perf_counter()
    if name.startswith('original-'):
        restored = original.read_compressed(io.BytesIO(compressed))[1]
    elif name == 'zlib-6':
        restored = zlib.decompress(compressed)
    else:
        restored = arch.read_compressed(io.BytesIO(compressed))[1]
    decompression_seconds = time.perf_counter() - start
    if restored != data:
        raise AssertionError(f'{name}: round-trip failed')
    if name.startswith('original-'):
        stats.update(legacy_details(compressed))
    return dict(variant=name, compressed_bytes=len(compressed),
                ratio=len(compressed) / len(data), compression_seconds=compression_seconds,
                decompression_seconds=decompression_seconds, roundtrip=True, **stats)


def markdown(report):
    meta = report['environment']
    lines = ['# Measured codec results', '',
             f"Python {meta['python']}; {meta['platform']}. Original revision `{meta['baseline']}`.", '',
             f"Dictionary/window: {meta['dictionary_size']:,}; candidates: {meta['candidates']}; "
             f"repetitions: {meta['repeats']} (median times). All results round-tripped.", '',
             'Times include tokenization, entropy coding, and framing. zlib is a native-code reference; '
             'its speed is not a Python implementation comparison. Fuzzy variants enable transpositions. '
             'Both LZ77 controls use the same short- and long-seed candidate retrieval. '
             'Synthetic sequences have eight seeded DNA templates, two unmutated warmup passes, '
             'then independent mutations at the named per-byte rate. No exact/fuzzy fallback hides regressions.', '',
             '| Dataset | Input bytes | Original LZW-X | Compact LZW | LZW-X exact | LZW-X fuzzy | LZ77 exact | LZ77 fuzzy | zlib-6 |',
             '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for dataset in report['datasets']:
        rows = {row['variant']: row for row in dataset['results']}
        cells = [f"{rows[name]['compressed_bytes']:,}" if name in rows else '—' for name in VARIANTS[1:]]
        lines.append(f"| {dataset['name']} | {dataset['input_bytes']:,} | " + ' | '.join(cells) + ' |')
    lines += ['', 'Positive savings mean fuzzy output is smaller than its exact-only control.', '',
              '| Dataset | Codec | Size saving | Exact encode s | Fuzzy encode s | Exact decode s | Fuzzy decode s | Edited references | Edited bytes |',
              '|---|---|---:|---:|---:|---:|---:|---:|---:|']
    for dataset in report['datasets']:
        rows = {row['variant']: row for row in dataset['results']}
        for codec in ('lzwx', 'lz77'):
            if codec + '-exact' not in rows or codec + '-fuzzy' not in rows:
                continue
            exact, fuzzy = rows[codec + '-exact'], rows[codec + '-fuzzy']
            saving = 100 * (1 - fuzzy['compressed_bytes'] / exact['compressed_bytes'])
            lines.append(f"| {dataset['name']} | {codec} | {saving:+.2f}% | "
                         f"{exact['compression_seconds']:.3f} | {fuzzy['compression_seconds']:.3f} | "
                         f"{exact['decompression_seconds']:.3f} | {fuzzy['decompression_seconds']:.3f} | "
                         f"{fuzzy.get('edited_phrases', 0):,} | {fuzzy.get('edited_bytes', 0):,} |")
    lines += ['', 'Complete measurements, stream/model sizes, operation counts, input hashes, '
              'and individual timing samples are in the accompanying JSON file.', '']
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-ref', default=BASELINE)
    parser.add_argument('--dict-size', type=int, default=16384)
    parser.add_argument('--candidates', type=int, default=16)
    parser.add_argument('--limit', type=int, default=100000)
    parser.add_argument('--full', action='store_true')
    parser.add_argument('--synthetic-size', type=int, default=65536)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--matrix', action='store_true')
    parser.add_argument('--synthetic-only', action='store_true')
    parser.add_argument('--real-only', action='store_true')
    parser.add_argument('--witnesses', action='store_true')
    parser.add_argument('--witness-only', action='store_true')
    parser.add_argument('--variants', nargs='+', choices=VARIANTS, default=list(VARIANTS))
    parser.add_argument('--output', default='benchmark_results.json')
    parser.add_argument('--markdown', default='BENCHMARKS.md')
    args = parser.parse_args()
    if args.repeats < 1 or args.limit < 1 or args.synthetic_size < 1:
        parser.error('Sizes and repetitions must be positive')
    original = original_module(args.baseline_ref)
    report = {'environment': dict(python=platform.python_version(), platform=platform.platform(),
                                 baseline=args.baseline_ref, dictionary_size=args.dict_size,
                                 candidates=args.candidates, repeats=args.repeats,
                                 seed=42, zlib=zlib.ZLIB_VERSION, command=sys.argv,
                                 source_sha256={name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                                                for name in ('arch.py', 'matching.py', 'fuzzy_lzw.py',
                                                             'lz77x.py', 'wire.py', 'benchmarks.py')}), 'datasets': []}
    for name, data in datasets(args):
        dataset = dict(name=name, input_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), results=[])
        for variant in args.variants:
            samples = [run_variant(variant, data, original, args.dict_size, args.candidates)
                       for _ in range(args.repeats)]
            if len({sample['compressed_bytes'] for sample in samples}) != 1:
                raise AssertionError('Nondeterministic size')
            row = samples[0].copy()
            for field in ('compression_seconds', 'decompression_seconds'):
                row[field] = statistics.median(sample[field] for sample in samples)
                row[field + '_samples'] = [sample[field] for sample in samples]
            dataset['results'].append(row)
            print(f'{name:30} {variant:16} {row["compressed_bytes"]:9,} bytes '
                  f'{row["compression_seconds"]:8.3f}s {row.get("edited_phrases", 0):6} edited', flush=True)
        report['datasets'].append(dataset)
        Path(args.output).write_text(json.dumps(report, indent=2) + '\n')
        Path(args.markdown).write_text(markdown(report))


if __name__ == '__main__':
    main()
