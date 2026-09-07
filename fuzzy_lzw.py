"""Cost-aware fuzzy LZW, retaining the version-3 dictionary update convention."""
import math
from collections import Counter
from matching import PhraseIndex, prefix_scores, apply_patch, SUB, INS


class Prices:
    """Smoothed online estimates, frozen during each lookahead comparison.

    These are estimates of the contextual entropy streams, not byte guarantees.
    Final file size (including models) remains the benchmark objective.
    """
    def __init__(self, data):
        self.codes = Counter()
        self.total = 0
        self.edited = 0
        counts = Counter(data)
        denom = len(data) + 256
        self.literal = [math.log2(denom / (counts[b] + 1)) for b in range(256)]

    def code(self, code, alphabet):
        return math.log2((self.total + alphabet * 0.5) / (self.codes[code] + 0.5))

    def token(self, code, alphabet, edits=(), length=1):
        cost = self.code(code, alphabet)
        probability = (self.edited + 1) / (self.total + 128)
        cost -= math.log2(probability if edits else 1 - probability)
        if edits:
            cost += len(edits)  # geometric count prior
            previous = 0
            for op, pos, char in edits:
                gap = pos - previous
                # Finite geometric-ish position prior; short gaps cost less.
                cost += 2 + min(math.log2(length + 1), 1 + 2 * math.log2(gap + 1))
                if op in (SUB, INS):
                    cost += self.literal[char]
                previous = pos
        return cost

    def observe(self, code, edits):
        self.codes[code] += 1
        self.total += 1
        self.edited += bool(edits)


def compress(data, max_dist=2, max_dict_size=65536, use_transposition=False,
             use_substitution=True, progress=None, stats=None, candidate_limit=16):
    if max_dict_size < 256:
        raise ValueError('Dictionary must contain at least 256 entries')
    if not 0 <= max_dist <= 8:
        raise ValueError('Edit budget must be between 0 and 8')
    stats = stats if stats is not None else {}
    stats.update(phrases=0, edited_phrases=0, edited_bytes=0, candidates=0,
                 alignments=0, traceback_alignments=0, cost_pruned=0, operations=Counter(),
                 estimated_saved_bits=0.0)
    if not data:
        return []
    index = PhraseIndex()
    dictionary = {entry: code for code, entry in enumerate(index.entries)}
    prices = Prices(data)
    output, pos, previous = [], 0, b''
    n = len(data)

    def continuation(start, end, prev, first=None):
        """Simulate exact parsing and dictionary growth to a common endpoint.

        Small overlays keep speculative additions isolated from the real trie.
        Symbol probabilities are held fixed during this bounded lookahead.
        """
        extra = {}
        cursor, cost = start, 0.0

        def grow(actual, at_end):
            nonlocal prev
            if prev and at_end < n:
                entry = prev + actual[:1]
                if (entry not in dictionary and entry not in extra
                        and len(dictionary) + len(extra) < max_dict_size):
                    extra[entry] = len(dictionary) + len(extra)
            prev = actual

        if first is not None:
            grow(first, cursor)
        while cursor < end:
            code, length = index.exact(data, cursor, end)
            for entry, candidate in extra.items():
                if len(entry) > length and cursor + len(entry) <= end and data.startswith(entry, cursor):
                    code, length = candidate, len(entry)
            cost += prices.token(code, len(dictionary) + len(extra))
            actual = data[cursor:cursor + length]
            cursor += length
            grow(actual, cursor)
        return cost

    while pos < n:
        code, length = index.exact(data, pos)
        exact_length = length
        edits, saved = [], 0.0
        if max_dist:
            candidates = index.candidates(data, pos, length, max_dist, candidate_limit)
            stats['candidates'] += len(candidates)
            scored = []
            span_prices = {}
            for candidate in candidates:
                entry = index.entries[candidate]
                if len(entry) > 256:
                    continue
                # A one-deletion script supplies a cheap lower-bound estimate
                # for patch overhead. Skip references that cannot repay even
                # that estimate over their maximum immediate span. This gate
                # is heuristic: it does not credit future dictionary changes.
                span_end = min(n, pos + len(entry) + max_dist)
                if span_end not in span_prices:
                    span_prices[span_end] = continuation(pos, span_end, previous)
                optimistic = prices.token(candidate, len(dictionary), [(3, 0, 0)], len(entry))
                potential = span_prices[span_end] - optimistic
                if potential <= 0:
                    stats['cost_pruned'] += 1
                    continue
                stats['alignments'] += 1
                endpoints = prefix_scores(entry, data[pos:pos + len(entry) + max_dist],
                                          max_dist, use_transposition, use_substitution)
                for distance, consumed, _ in endpoints:
                    if distance and consumed > length:
                        # Cheap ranking only. Full scripts and same-span prices follow.
                        scored.append((potential - distance, candidate, consumed))
            # Trace only the strongest distinct references; retain all endpoints
            # for each finalist rather than just the minimum-distance endpoint.
            finalists = list(dict.fromkeys(c for _, c, _ in sorted(scored, reverse=True)))[:4]
            if finalists:
                horizon = min(n, pos + min(256, max(len(index.entries[c]) for c in finalists)
                                           + max_dist + index.max_length))
                baseline = continuation(pos, horizon, previous)
                for candidate in finalists:
                    entry = index.entries[candidate]
                    stats['traceback_alignments'] += 1
                    for distance, consumed, script in prefix_scores(
                            entry, data[pos:pos + len(entry) + max_dist], max_dist,
                            use_transposition, use_substitution, traceback=True):
                        if not distance or consumed <= exact_length or pos + consumed > horizon:
                            continue
                        cost = prices.token(candidate, len(dictionary), script, len(entry))
                        cost += continuation(pos + consumed, horizon, previous,
                                             data[pos:pos + consumed])
                        gain = baseline - cost
                        if gain > saved + 0.25:
                            code, length, edits, saved = candidate, consumed, script, gain
        actual = data[pos:pos + length]
        if edits and apply_patch(index.entries[code], edits) != actual:
            raise AssertionError('Alignment did not reconstruct input')
        output.extend((code, len(edits)))
        for edit in edits:
            output.extend(edit)
        prices.observe(code, edits)
        stats['phrases'] += 1
        if edits:
            stats['edited_phrases'] += 1
            stats['edited_bytes'] += length
            stats['operations'].update(op for op, _, _ in edits)
            stats['estimated_saved_bits'] += saved
        if previous and pos + length < n and len(dictionary) < max_dict_size:
            entry = previous + actual[:1]
            if entry not in dictionary:
                dictionary[entry] = index.add(entry)
        previous = actual
        pos += length
        if progress:
            progress.set(pos)
    if progress:
        progress.finish()
    return output
