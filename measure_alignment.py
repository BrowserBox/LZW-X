#!/usr/bin/env python3
"""Isolated alignment memory/time ablation; run separately from codec timings."""
import argparse
import gc
import json
import statistics
import time
import tracemalloc
from pathlib import Path

from benchmarks import BASELINE, original_module
from matching import prefix_scores, apply_patch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', default='alignment_results.json')
    parser.add_argument('--repeats', type=int, default=5)
    args = parser.parse_args()
    original = original_module(BASELINE)
    rows = []
    for length in (64, 256, 1024):
        source = (b'abcd' * (length // 4 + 1))[:length]
        target = source[:length // 2] + b'X' + source[length // 2 + 1:]
        functions = {
            'original-full-allocation': lambda: original.edit_distance_with_alignment(source, target, 2),
            'compact-band-score': lambda: prefix_scores(source, target, 2),
            'compact-band-traceback': lambda: prefix_scores(source, target, 2, traceback=True),
        }
        for name, function in functions.items():
            times = []
            for _ in range(args.repeats):
                started = time.perf_counter()
                result = function()
                times.append(time.perf_counter() - started)
            if name.startswith('original'):
                distance, script, end = result
                assert distance == 1 and end == len(target)
                assert original.apply_edits(source, script) == target
            else:
                assert any(distance == 1 and end == len(target) for distance, end, _ in result)
                if name.endswith('traceback'):
                    for _, end, script in result:
                        assert apply_patch(source, script) == target[:end]
            # Memory instrumentation is a distinct run, excluded from timings.
            gc.collect()  # Clear object free lists before measuring allocations.
            tracemalloc.start()
            function()
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            row = dict(length=length, variant=name, median_seconds=statistics.median(times),
                       timing_samples=times, peak_python_bytes=peak)
            rows.append(row)
            print(row, flush=True)
    Path(args.output).write_text(json.dumps(dict(baseline=BASELINE, rows=rows), indent=2) + '\n')


if __name__ == '__main__':
    main()
