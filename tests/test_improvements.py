"""Deterministic tests for active edits, search, framing, and compatibility.

Run with: python3 -m unittest discover -s tests -p 'test_improvements.py'
"""
import io
import itertools
import random
import unittest
from pathlib import Path

import arch
import wire
import lz77x
from matching import prefix_scores, apply_patch, PhraseIndex, SUB, INS, DELETE, TRANS


def mutated_data(length=128, seed=42):
    randomizer = random.Random(seed)
    base = bytes(randomizer.choice(b'ACGT') for _ in range(length))
    variants = []
    for i in range(100):
        word = bytearray(base)
        at = 10 + i % (length - 20)
        if i % 4 == 0:
            word[at] = ord('N')
        elif i % 4 == 1:
            word[at:at] = b'N'
        elif i % 4 == 2:
            del word[at]
        else:
            word[at:at + 2] = word[at:at + 2][::-1]
        variants.append(bytes(word))
    return base * 100 + b''.join(variants)


def oracle(source, target, transposition):
    rows = [list(range(len(target) + 1))]
    for i, char in enumerate(source, 1):
        row = [i]
        for j, other in enumerate(target, 1):
            score = min(rows[-1][j] + 1, row[-1] + 1, rows[-1][j - 1] + (char != other))
            if transposition and i > 1 and j > 1 and char == target[j - 2] and source[i - 2] == other:
                score = min(score, rows[i - 2][j - 2] + 1)
            row.append(score)
        rows.append(row)
    return rows[-1]


class AlignmentTests(unittest.TestCase):
    def test_exhaustive_prefix_endpoints_and_scripts(self):
        words = [bytes(word) for length in range(5) for word in itertools.product(b'ab', repeat=length)]
        for source, target, transposition in itertools.product(words, words, (False, True)):
            expected = {end: distance for end, distance in enumerate(oracle(source, target, transposition))
                        if end and distance <= 2}
            for traceback in (False, True):
                actual = prefix_scores(source, target, 2, transposition, traceback=traceback)
                self.assertEqual({end: distance for distance, end, _ in actual}, expected,
                                 (source, target, transposition))
                if traceback:
                    for distance, end, script in actual:
                        self.assertEqual(apply_patch(source, script), target[:end])
                        self.assertEqual(len(script), distance)

    def test_each_operation(self):
        base = b'abcdefgh'
        cases = [(SUB, b'abXdefgh'), (INS, b'abXcdefgh'),
                 (DELETE, b'abdefgh'), (TRANS, b'abdcefgh')]
        for operation, target in cases:
            paths = prefix_scores(base, target, 1, True, traceback=True)
            paths = [script for _, end, script in paths if end == len(target)]
            self.assertTrue(paths)
            self.assertEqual(paths[0][0][0], operation)
        paths = prefix_scores(base, b'abdcefgh', 1, False, traceback=True)
        self.assertFalse(any(end == 8 for _, end, _ in paths))

    def test_implicit_trie_nodes_and_early_mutation(self):
        index = PhraseIndex()
        phrase = b'abcdefghijklmnopqrstuvwxyz'
        code = index.add(phrase)
        self.assertEqual(index.exact(phrase, 0), (code, len(phrase)))
        mutated = b'X' + phrase[1:]
        self.assertIn(code, index.candidates(mutated, 0, 1, 2))

    def test_large_banded_alignment_memory(self):
        # This would allocate roughly 800 MB just for pointers in the old DP.
        import tracemalloc
        source = b'abcd' * 2500
        target = source[:4999] + b'X' + source[5000:]
        tracemalloc.start()
        paths = prefix_scores(source, target, 2, traceback=False)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        self.assertTrue(any(distance == 1 and end == len(target) for distance, end, _ in paths))
        self.assertLess(peak, 1_000_000)

    def test_edit_boundary_witnesses(self):
        base = bytes(range(64))
        for at in (0, 1, 31, 62, 63):
            targets = [base[:at] + b'X' + base[at + 1:],
                       base[:at] + b'X' + base[at:], base[:at] + base[at + 1:]]
            if at + 1 < len(base):
                targets.append(base[:at] + base[at:at + 2][::-1] + base[at + 2:])
            for target in targets:
                paths = prefix_scores(base, target, 1, True, traceback=True)
                scripts = [script for _, end, script in paths if end == len(target)]
                self.assertTrue(scripts, (at, target))
                self.assertEqual(apply_patch(base, scripts[0]), target)

    def test_wavefront_candidate_scripts(self):
        rng = random.Random(81)
        for _ in range(200):
            source = bytes(rng.choice(b'abcd') for _ in range(rng.randrange(4, 24)))
            target = bytearray(source)
            at = rng.randrange(len(target))
            operation = rng.choice((SUB, INS, DELETE, TRANS))
            if operation == SUB:
                target[at] = ord('X')
            elif operation == INS:
                target[at:at] = b'X'
            elif operation == DELETE:
                del target[at]
            elif at + 1 < len(target):
                target[at:at + 2] = target[at:at + 2][::-1]
            for length, consumed, script in lz77x.extensions(source, target, 3, True):
                self.assertLessEqual(len(script), 3)
                self.assertEqual(apply_patch(source[:length], script), target[:consumed])

    def test_strict_edits(self):
        for script in [[(SUB, 10, 1)], [(DELETE, 3, 0)], [(TRANS, 2, 0)],
                       [(DELETE, 1, 0), (SUB, 1, 42)], [(99, 0, 0)]]:
            with self.assertRaises(ValueError):
                apply_patch(b'abc', script)


class CodecTests(unittest.TestCase):
    def encode(self, algo, data, **options):
        output, stats = io.BytesIO(), {}
        arch.write_compressed(output, algo, data, stats=stats, **options)
        compressed = output.getvalue()
        self.assertEqual(arch.read_compressed(io.BytesIO(compressed)), (algo, data))
        self.assertEqual(len(compressed), sum(stats[k] for k in ('model_bytes', 'payload_bytes', 'framing_bytes')))
        return compressed, stats

    def test_active_edits(self):
        data = mutated_data()
        for algo in ('lzwx', 'lz77x'):
            _, exact = self.encode(algo, data, max_dist=0)
            _, fuzzy = self.encode(algo, data, use_transposition=True)
            self.assertEqual(exact['edited_phrases'], 0)
            self.assertGreater(fuzzy['edited_phrases'], 0)
            self.assertGreater(fuzzy['edited_bytes'], 0)
            self.assertEqual(set(fuzzy['operations']), {SUB, INS, DELETE, TRANS})

    def test_random_roundtrips_and_dictionary_saturation(self):
        randomizer = random.Random(19)
        cases = [b'', b'x', bytes(range(256)), b'a' * 4096,
                 b'abcde' * 1000, mutated_data(64)[:9000]]
        for _ in range(20):
            alphabet = randomizer.choice([2, 4, 256])
            cases.append(bytes(randomizer.randrange(alphabet) for _ in range(randomizer.randrange(1, 2000))))
        for data in cases:
            for algo in ('lzw', 'lzwx', 'lz77x'):
                for dictionary_size in (256, 512):
                    self.encode(algo, data, max_dict_size=dictionary_size, use_transposition=True)

    def test_version_three_fixtures(self):
        directory = Path(__file__).parent / 'fixtures'
        raw = (directory / 'legacy.raw').read_bytes()
        for algo in ('lzw', 'lzwx'):
            self.assertEqual(arch.read_compressed(io.BytesIO((directory / f'legacy.{algo}.v3').read_bytes())), (algo, raw))

    def test_corruption_and_truncation(self):
        compressed, _ = self.encode('lz77x', b'test repeated test repeated' * 20)
        for end in range(len(compressed)):
            with self.assertRaises((ValueError, IndexError, KeyError)):
                arch.read_compressed(io.BytesIO(compressed[:end]))
        corrupted = bytearray(compressed)
        # Locate the checksum and change it without invalidating the container.
        f = io.BytesIO(corrupted)
        f.seek(5)
        wire.read_varint(f)
        wire.read_varint(f)
        corrupted[f.tell()] ^= 1
        with self.assertRaisesRegex(ValueError, 'checksum'):
            arch.read_compressed(io.BytesIO(corrupted))

    def test_stream_modes_and_normalized_models(self):
        randomizer = random.Random(1)
        cases = [[], [42] * 1000, list(range(500)),
                 [randomizer.randrange(256) for _ in range(2000)],
                 [0] * 1000 + [1] * 10 + [65536]]
        modes = set()
        for symbols in cases:
            encoded, info = wire.pack_stream(symbols, arch.arithmetic_encode)
            modes.add(info['mode'])
            self.assertEqual(wire.unpack_stream(io.BytesIO(encoded), arch.arithmetic_decode, 10000), symbols)
        self.assertTrue({0, 2, 3}.issubset(modes))
        model = wire.normalize({0: 1 << 30, 1: 1 << 29, 2: 1})
        self.assertLessEqual(sum(model.values()), 1 << 20)
        self.assertGreater(min(model.values()), 0)
        symbols = [0, 1, 0, 2, 1, 0]
        payload, _ = arch.arithmetic_encode(symbols, model)
        self.assertEqual(arch.arithmetic_decode(payload, model, len(symbols)), symbols)

    def test_lz77_overlap_and_window_expiry(self):
        self.assertEqual(lz77x.decompress([(0, b'a'), (1, 1, 100, [])]), b'a' * 101)
        with self.assertRaises(ValueError):
            lz77x.decompress([(0, b'a'), (1, 1, 100, [(SUB, 0, 98)])])
        data = bytes(random.Random(4).randbytes(5000))
        index = lz77x.WindowIndex(data, window=256)
        for at in range(0, len(data), 57):
            index.advance(at)
            self.assertLessEqual(sum(map(len, index.postings.values())), 256)
            self.assertTrue(all(at - 256 <= ref < at for values in index.postings.values() for ref in values))

    def test_independent_witness_roundtrips(self):
        from benchmarks import witnesses
        for name, data in witnesses(4096):
            for algo in ('lzwx', 'lz77x'):
                with self.subTest(witness=name, algo=algo):
                    self.encode(algo, data, max_dict_size=512, use_transposition=True)

    def test_cli_lz77_and_statistics(self):
        import json
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            source, packed, restored, report = (directory / name for name in
                                                 ('in.bin', 'out.lz77x', 'restored.bin', 'stats.json'))
            data = bytes(range(256)) * 20
            source.write_bytes(data)
            program = str(Path(arch.__file__).resolve())
            subprocess.run([sys.executable, program, '--mode', 'compress', '--algo', 'lz77x',
                            '--max-dist', '2', '--use-transposition', '--stats-json', str(report),
                            str(source), str(packed)], check=True, capture_output=True)
            subprocess.run([sys.executable, program, '--mode', 'decompress', str(packed), str(restored)],
                           check=True, capture_output=True)
            self.assertEqual(restored.read_bytes(), data)
            self.assertEqual(json.loads(report.read_text())['compressed_bytes'], packed.stat().st_size)

    def test_edit_flags_and_larger_budgets(self):
        data = mutated_data(64)[:8000]
        for algo in ('lzwx', 'lz77x'):
            for budget in (1, 3, 8):
                _, stats = self.encode(algo, data, max_dist=budget,
                                       use_substitution=False, use_transposition=False)
                self.assertNotIn(SUB, stats['operations'])
                self.assertNotIn(TRANS, stats['operations'])

    def test_invalid_options(self):
        for options in ({'max_dict_size': 1}, {'max_dist': -1}, {'max_dist': 9}, {'candidate_limit': 0}):
            with self.assertRaises(ValueError):
                arch.write_compressed(io.BytesIO(), 'lzwx', b'abc', **options)
        with self.assertRaises(ValueError):
            arch.write_compressed(io.BytesIO(), 'lz77x', b'abc', max_dist=9)
        with self.assertRaises(ValueError):
            arch.write_compressed(io.BytesIO(), 'lz77p', b'abc', max_dist=lz77x.MAX_EDITS + 1)

    def test_phrase_promotion_roundtrips_and_uses_phrases(self):
        from benchmarks import synthetic
        data = synthetic(128, 0.01, 'mixed', 12288, seed=7)
        for budget in (0, 2, 16):
            with self.subTest(budget=budget):
                compressed, stats = self.encode('lz77p', data, max_dict_size=8192, max_dist=budget,
                                                use_transposition=True)
                self.assertEqual(compressed[:4], arch.MAGIC_LZ77P)
                self.assertGreater(stats['phrase_references'], 0)
        exact, _ = self.encode('lz77p', data, max_dict_size=8192, max_dist=0)
        _, fuzzy_stats = self.encode('lz77p', data, max_dict_size=8192, max_dist=16, use_transposition=True)
        # The large budget must actually be exercised: at least one reference with more than 8 edits.
        self.assertGreater(fuzzy_stats['edited_phrases'], 0)
        tokens = lz77x.compress(data, max_dist=16, window=8192, use_transposition=True, promote=True)
        self.assertTrue(any(len(token[-1]) > 8 for token in tokens if token[0]))
        self.assertEqual(lz77x.decompress(tokens, len(data), promote=True), data)

    def test_phrase_book_is_mirrored_and_validated(self):
        # Window reference promotes its unpatched source; a phrase reference cites it by age.
        base = bytes(range(65, 97))                     # 32 bytes: PROMOTE_MIN
        tokens = [(0, base), (1, 32, 32, []), (2, 0, 0, 0, [(SUB, 3, ord('x'))]),
                  (2, 0, 4, 2, []), (2, 0, 0, 0, [])]
        patched = bytearray(base); patched[3] = ord('x')
        # The cited 26-byte sub-span is below PROMOTE_MIN, so the book still holds only `base`.
        expected = base * 2 + bytes(patched) + base[4:30] + base
        self.assertEqual(lz77x.decompress(tokens, promote=True), expected)
        with self.assertRaises(ValueError):            # kind 2 is not valid in LZ7X
            lz77x.decompress(tokens)
        for bad in ([(0, base), (2, 0, 0, 0, [])],                        # empty book
                    [(0, base), (1, 32, 32, []), (2, 1, 0, 0, [])],       # age out of range
                    [(0, base), (1, 32, 32, []), (2, 0, 16, 16, [])],     # skip + trim too large
                    [(0, base), (1, 32, 32, []), (2, 0, 0, -1, [])]):
            with self.assertRaises(ValueError):
                lz77x.decompress(bad, promote=True)
        streams = wire.lz77_streams(tokens, promote=True)
        self.assertEqual(len(streams), 12)
        self.assertEqual(wire.lz77_restore(streams, promote=True, edit_limit=lz77x.MAX_EDITS), tokens)
        with self.assertRaises(ValueError):
            wire.lz77_streams(tokens)

    def test_phrase_promotion_witnesses(self):
        from benchmarks import witnesses
        for name, data in witnesses(4096):
            with self.subTest(witness=name):
                self.encode('lz77p', data, max_dict_size=512, max_dist=4, use_transposition=True)


class ReportTests(unittest.TestCase):
    def test_report_replays_tokens_and_renders(self):
        import report
        from benchmarks import synthetic
        data = synthetic(48, 0.02, 'mixed', 6144, seed=11)
        for promote in (False, True):
            tokens = lz77x.compress(data, max_dist=8, window=8192, use_transposition=True, promote=promote)
            analysis = report.analyze(data, tokens, promote=promote)
            self.assertEqual(analysis['output'], data)
            self.assertEqual(sum(analysis['coverage'].values()), len(data))
            if promote:
                self.assertGreater(len(analysis['families']), 0)
                self.assertTrue(any(f.citations for f in analysis['families']))
            text = report.markdown(analysis)
            page = report.html_report(analysis)
            self.assertIn('## Families', text)
            self.assertTrue(page.startswith('<!DOCTYPE html>'))

    def test_report_cli(self):
        import subprocess, sys, tempfile
        from benchmarks import synthetic
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            (directory / 'in.bin').write_bytes(synthetic(48, 0.02, 'mixed', 3072, seed=3))
            program = str(Path(arch.__file__).resolve())
            subprocess.run([sys.executable, program, '--mode', 'compress', '--algo', 'lz77p', '--max-dist', '4',
                            '--report', str(directory / 'r.md'), str(directory / 'in.bin'), str(directory / 'out.lz7p')],
                           check=True, capture_output=True)
            self.assertIn('Repeat families', (directory / 'r.md').read_text())

class TextMotifTests(unittest.TestCase):
    def test_phrases_frames_and_stems(self):
        import textmotifs
        text = ('"Hold still," said the man. "Quick!" said the man. "Yes, sir," said Joe. "No, sir," said I. '
                'He tilted me again. He tilted me again. He tilted me again. The young man limped; the young man '
                'was limping and hugging himself, hugged his arms, and looked and looked and was looking. ') * 3
        ts = textmotifs.analyze_text(text.encode())
        self.assertIsNotNone(ts)
        phrases = [' '.join(p['words']) for p in ts['phrases']]
        self.assertTrue(any('tilted me again' in p for p in phrases), phrases[:10])
        frames = [' '.join(f['words']) for f in ts['frames']]
        self.assertTrue(any(f.startswith('said •') or 'said •' in f for f in frames), frames[:10])
        stems = {s['stem'] for s in ts['stems']}
        self.assertTrue(stems & {'look', 'limp', 'hug'}, stems)
        for item in ts['phrases'] + ts['frames'] + ts['stems']:
            for occ in item['occurrences']:
                self.assertLess(occ[0], occ[1])
        self.assertIsNone(textmotifs.analyze_text(b'\xff\xfe binary'))
        self.assertIn('Word-level structure', textmotifs.markdown(ts))

if __name__ == '__main__':
    unittest.main()
