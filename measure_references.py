#!/usr/bin/env python3
"""Native standard-library reference codecs on exactly the saved benchmark inputs.

These have different dictionaries/models and are practical references, not
matched-search ablations of the patch mechanism.
"""
import argparse
import bz2
import hashlib
import json
import lzma
import statistics
import time
import zlib
from pathlib import Path
from benchmarks import datasets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', default='benchmark_results.json')
    parser.add_argument('--output', default='reference_results.json')
    parser.add_argument('--repeats', type=int, default=3)
    args = parser.parse_args()
    report = json.loads(Path(args.report).read_text())
    command = report['environment']['command']
    generation = argparse.ArgumentParser(add_help=False)
    for flag in ('full', 'synthetic-only', 'witness-only', 'real-only', 'matrix', 'witnesses'):
        generation.add_argument('--' + flag, action='store_true')
    generation.add_argument('--limit', type=int, default=100000)
    generation.add_argument('--synthetic-size', type=int, default=65536)
    source_args, _ = generation.parse_known_args(command[1:])
    sources = dict(datasets(source_args))
    results = []
    for dataset in report['datasets']:
        data = sources[dataset['name']]
        assert hashlib.sha256(data).hexdigest() == dataset['sha256']
        for name, encode, decode in (
                ('zlib-6', lambda b: zlib.compress(b, 6), zlib.decompress),
                ('bzip2-9', lambda b: bz2.compress(b, compresslevel=9), bz2.decompress),
                ('lzma-6', lambda b: lzma.compress(b, preset=6), lzma.decompress)):
            enc_times, dec_times = [], []
            for _ in range(args.repeats):
                start = time.perf_counter()
                compressed = encode(data)
                enc_times.append(time.perf_counter() - start)
                start = time.perf_counter()
                restored = decode(compressed)
                dec_times.append(time.perf_counter() - start)
                assert restored == data
            row = dict(dataset=dataset['name'], variant=name, compressed_bytes=len(compressed),
                       encode_seconds=statistics.median(enc_times), decode_seconds=statistics.median(dec_times),
                       encode_samples=enc_times, decode_samples=dec_times, roundtrip=True)
            results.append(row)
            print(dataset['name'], name, len(compressed), flush=True)
    Path(args.output).write_text(json.dumps(dict(source_report=args.report, repeats=args.repeats,
                note='Native practical references; different dictionaries and models, not patch ablations.',
                results=results), indent=2) + '\n')


if __name__ == '__main__':
    main()
