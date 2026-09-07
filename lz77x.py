"""Experimental sliding-window LZ77 with sparse patches on long references.

Exact copies may overlap. Patched references must end before the current output
position, so decoding never needs to align data or solve a circular reference.
"""
from collections import defaultdict, deque, Counter
import math
from matching import SUB, INS, DELETE, TRANS, apply_patch
from fuzzy_lzw import Prices


def extensions(source, target, budget, transpositions=False, substitutions=True):
    """Bounded furthest-reaching edit search, retaining endpoints after snakes.

    Each (edit count, diagonal) keeps its furthest source position. This is a
    candidate generator; it does not promise the globally cheapest bit script.
    """
    n, m = len(source), len(target)

    def snake(i, j):
        while i < n and j < m and source[i] == target[j]:
            i += 1
            j += 1
        return i, j

    i, j = snake(0, 0)
    states = {0: (i, j, ())}
    result = [(i, j, ())] if i else []
    for _ in range(budget):
        next_states = {}
        for i, j, edits in states.values():
            choices = []
            if substitutions and i < n and j < m:
                choices.append((i + 1, j + 1, (SUB, i, target[j])))
            if j < m:
                choices.append((i, j + 1, (INS, i, target[j])))
            if i < n:
                choices.append((i + 1, j, (DELETE, i, 0)))
            if (transpositions and i + 1 < n and j + 1 < m
                    and source[i] == target[j + 1] and source[i + 1] == target[j]):
                choices.append((i + 2, j + 2, (TRANS, i, 0)))
            for ni, nj, edit in choices:
                si, sj = snake(ni, nj)
                script = edits + (edit,)
                diagonal = si - sj
                old = next_states.get(diagonal)
                if old is None or si > old[0]:
                    next_states[diagonal] = (si, sj, script)
                if si and sj > nj:  # require a matching suffix after the edit
                    result.append((si, sj, script))
        states = next_states
    return result


class WindowIndex:
    def __init__(self, data, window=65536, chain=16, seed=4):
        self.data, self.window, self.chain, self.seed = data, window, chain, seed
        self.postings = defaultdict(deque)
        self.long_postings = defaultdict(deque)
        self.patch_seed = max(8, seed)
        self.next = 0
        self.expired = 0

    def advance(self, pos):
        data, q = self.data, self.seed
        # Remove expired positions and empty keys: memory is bounded by window.
        oldest = max(0, pos - self.window)
        while self.expired < oldest:
            for width, table in ((q, self.postings), (self.patch_seed, self.long_postings)):
                key = data[self.expired:self.expired + width]
                posting = table.get(key)
                if posting and posting[0] == self.expired:
                    posting.popleft()
                    if not posting:
                        del table[key]
            self.expired += 1
        self.next = max(self.next, oldest)
        while self.next < pos:
            for width, table in ((q, self.postings), (self.patch_seed, self.long_postings)):
                key = data[self.next:self.next + width]
                posting = table[key]
                posting.append(self.next)
                if len(posting) > self.chain:
                    posting.popleft()
            self.next += 1

    def candidates(self, pos, budget=0, limit=12):
        data = self.data
        if budget == 0:
            oldest = max(0, pos - self.window)
            return [ref for ref in reversed(self.postings.get(data[pos:pos + self.seed], ()))
                    if oldest <= ref < pos][:limit]
        q = self.patch_seed
        hits = Counter()
        offsets = (0, 8, 16, 32, 64)
        for offset in offsets:
            if pos + offset + q > len(data):
                continue
            for location in reversed(self.long_postings.get(data[pos + offset:pos + offset + q], ())):
                shifts = (0,) if offset == 0 else range(-budget, budget + 1)
                for shift in shifts:
                    ref = location - offset + shift
                    if max(0, pos - self.window) <= ref < pos:
                        hits[ref] += 1
        return sorted(hits, key=lambda r: (-hits[r], -r))[:limit]


def compress(data, max_dist=2, window=65536, max_match=1024,
             use_transposition=False, use_substitution=True, stats=None,
             candidate_limit=12, progress=None, min_patch_length=32):
    if window < 256 or max_match < 8 or not 0 <= max_dist <= 8:
        raise ValueError('Invalid window, match length, or edit budget')
    stats = stats if stats is not None else {}
    stats.update(phrases=0, edited_phrases=0, edited_bytes=0, candidates=0,
                 alignments=0, operations=Counter(), estimated_saved_bits=0.0)
    index = WindowIndex(data, window)
    prices = Prices(data)
    pos, n, tokens, pending = 0, len(data), [], bytearray()
    # Geometric length/distance priors approximate separate entropy contexts.
    def copy_cost(distance, length, edits=()):
        cost = 2 + math.log2(distance + 1) + 2 * math.log2(length + 1)
        probability = (stats['edited_phrases'] + 1) / (stats['phrases'] + 128)
        cost -= math.log2(probability if edits else 1 - probability)
        if edits:
            cost += len(edits)
            previous = 0
            for op, at, char in edits:
                cost += 2 + min(math.log2(length + 1), 1 + 2 * math.log2(at - previous + 1))
                if op in (SUB, INS):
                    cost += prices.literal[char]
                previous = at
        return cost

    reference_cache = {}
    exact_cache = {}

    def references_at(at):
        if at not in reference_cache:
            reference_cache[at] = index.candidates(at, 2, candidate_limit)
        return reference_cache[at]

    def exact(at, end, prospective=None):
        cache_key = at, end, prospective is not None
        if cache_key in exact_cache:
            return exact_cache[cache_key]
        best = (0, 0)
        # Both controls use exactly the same short- and long-seed retrieval.
        # A patched codec must beat this stronger exact parse, not just a weaker
        # short-prefix hash chain.
        references = index.candidates(at, 0, candidate_limit) + references_at(at)
        if prospective is not None:
            key = data[at:at + index.seed]
            references.extend(ref for ref in reversed(prospective.get(key, ()))
                              if max(0, at - window) <= ref < at)
            for offset in (0, 8, 16, 32, 64):
                key = data[at + offset:at + offset + index.patch_seed]
                for location in prospective.get(key, ()):
                    ref = location - offset
                    if max(0, at - window) <= ref < at:
                        references.append(ref)
        references = sorted(set(references), reverse=True)
        for ref in references:
            length = 0
            stop = min(end - at, max_match)
            while length < stop and data[ref + length] == data[at + length]:
                length += 1
            if length > best[1]:
                best = (at - ref, length)
                if length == stop:
                    break
        exact_cache[cache_key] = best
        return best

    def exact_cost(start, end, prospective):
        cost, at = 0.0, start
        while at < end:
            distance, length = exact(at, end, prospective)
            literal_cost = sum(prices.literal[b] for b in data[at:at + length])
            if length >= 4 and copy_cost(distance, length) < literal_cost:
                cost += copy_cost(distance, length)
                at += length
            else:
                cost += prices.literal[data[at]] + 0.1
                at += 1
        return cost

    while pos < n:
        index.advance(pos)
        reference_cache.clear()
        exact_cache.clear()
        distance, length = exact(pos, n)
        literal_cost = sum(prices.literal[b] for b in data[pos:pos + length])
        if length < 4 or copy_cost(distance, length) >= literal_cost:
            distance, length = 0, 1
        best = (distance, length, length, ())
        best_saving = 0.0
        if max_dist and length < max_match:
            references = references_at(pos) if max_dist == 2 else index.candidates(pos, max_dist, candidate_limit)
            stats['candidates'] += len(references)
            choices = []
            for ref in references:
                source = data[ref:min(pos, ref + max_match)]
                if len(source) < 8:
                    continue
                stats['alignments'] += 1
                for source_length, consumed, script in extensions(
                        source, data[pos:pos + max_match + max_dist], max_dist,
                        use_transposition, use_substitution):
                    if script and consumed > length and consumed >= min_patch_length:
                        # First rank by literal savings; exact parse verifies finalists.
                        estimate = consumed * 8 - copy_cost(pos - ref, source_length, script)
                        choices.append((estimate, pos - ref, source_length, consumed, script))
            choices.sort(reverse=True)
            if choices:
                # Same endpoint for all comparisons. Future postings simulate
                # reference availability independently of tokenization.
                horizon = min(n, pos + max(c[3] for c in choices[:4]) + 16)
                prospective = defaultdict(list)
                for at in range(pos, horizon):
                    prospective[data[at:at + index.seed]].append(at)
                    prospective[data[at:at + index.patch_seed]].append(at)
                baseline = exact_cost(pos, horizon, prospective)
                for _, dist, source_length, consumed, script in choices[:4]:
                    cost = copy_cost(dist, source_length, script) + exact_cost(pos + consumed, horizon, prospective)
                    saving = baseline - cost
                    if saving > best_saving + 0.5:
                        best = (dist, source_length, consumed, script)
                        best_saving = saving
        distance, source_length, consumed, edits = best
        if distance:
            if pending:
                tokens.append((0, bytes(pending)))
                pending.clear()
            tokens.append((1, distance, source_length, list(edits)))
            if edits:
                assert apply_patch(data[pos - distance:pos - distance + source_length], edits) == data[pos:pos + consumed]
                stats['edited_phrases'] += 1
                stats['edited_bytes'] += consumed
                stats['operations'].update(op for op, _, _ in edits)
                stats['estimated_saved_bits'] += best_saving
        else:
            pending.append(data[pos])
        stats['phrases'] += 1
        pos += consumed
        if progress:
            progress.set(pos)
    if pending:
        tokens.append((0, bytes(pending)))
    if progress:
        progress.finish()
    return tokens


def decompress(tokens, original_size=None):
    output = bytearray()
    for token in tokens:
        if token[0] == 0:
            output.extend(token[1])
        else:
            _, distance, length, edits = token
            if distance <= 0 or distance > len(output) or length <= 0:
                raise ValueError('Invalid LZ77 reference')
            if original_size is not None and len(output) + length + sum(
                    (op == INS) - (op == DELETE) for op, _, _ in edits) > original_size:
                raise ValueError('LZ77 output exceeds declared size')
            if edits:
                if length > distance:
                    raise ValueError('Patched references must not overlap')
                start = len(output) - distance
                output.extend(apply_patch(bytes(output[start:start + length]), edits))
            else:
                for _ in range(length):
                    output.append(output[-distance])
        if original_size is not None and len(output) > original_size:
            raise ValueError('Output exceeds declared size')
    return bytes(output)
