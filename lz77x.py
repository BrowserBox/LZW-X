"""Experimental sliding-window LZ77 with sparse patches on long references.

Exact copies may overlap. Patched references must end before the current output
position, so decoding never needs to align data or solve a circular reference.

With ``promote=True`` (format LZ7P) the source span of every window reference is
promoted to a phrase, kept in move-to-front order. A later repeat cites a phrase
by age (plus optional skip/trim) instead of by (distance, length), which costs
about log2(#phrases in rotation) bits rather than log2(window) + log2(length).
Sources are promoted unpatched so repeats cite the ancestor, not a sibling.
"""
from collections import defaultdict, deque, Counter
import math
from matching import SUB, INS, DELETE, TRANS, apply_patch
from fuzzy_lzw import Prices

MAX_EDITS = 64  # per reference; gap coding keeps the marginal edit cost flat
PROMOTE_MIN = 32  # shorter reference sources are not promoted (format constant)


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
    # One endpoint per edit count: the furthest reach into the target. Scripts
    # with more edits are only kept when they reach strictly further.
    result = [(i, j, ())] if i else []
    for _ in range(budget):
        next_states = {}
        level_best = None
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
                    if level_best is None or (sj, si) > (level_best[1], level_best[0]):
                        level_best = (si, sj, script)
        states = next_states
        if level_best is not None and (not result or level_best[1] > result[-1][1]):
            result.append(level_best)
    return result


def align(source, target, budget, sub_cost, ins_cost, del_cost, trans_cost,
          literal_span, max_endpoints=4):
    """Banded Viterbi alignment that minimises *bit cost*, not edit count.

    Band |i - j| <= budget. Returns (source_consumed, target_reach, script) for
    the reaches with the best net saving (literal cost of the reached bytes minus
    the script cost), one minimal-cost path per reach. Paths with more than
    `budget` edits are dropped. Costs are in bits; a match costs 0.
    """
    n, m = len(source), min(len(target), len(source) + budget)
    if n == 0 or m == 0:
        return []
    width = 2 * budget + 1
    INF = float('inf')
    cost = [[INF] * width for _ in range(n + 1)]
    parent = [[0] * width for _ in range(n + 1)]   # 0 match/sub, 1 ins, 2 del, 3 trans
    col = lambda i, j: j - i + budget
    cost[0][budget] = 0.0
    for j in range(1, min(m, budget) + 1):
        cost[0][col(0, j)] = cost[0][col(0, j - 1)] + ins_cost(target[j - 1])
        parent[0][col(0, j)] = 1
    ceiling = literal_span(m)   # no path costing more than this can save anything
    for i in range(1, n + 1):
        row, prev = cost[i], cost[i - 1]
        prow = parent[i]
        best_row = INF
        lo, hi = max(0, i - budget), min(m, i + budget)
        for j in range(lo, hi + 1):
            c = col(i, j)
            best, op = INF, 0
            if j > 0 and c - 1 >= 0 and prev[c] < INF:        # (i-1, j-1) sits at same column index
                pass
            # diagonal: (i-1, j-1) -> column index col(i-1, j-1) == c
            if j > 0 and prev[c] < INF:
                d = prev[c] + (0.0 if source[i - 1] == target[j - 1] else sub_cost(target[j - 1]))
                if d < best:
                    best, op = d, 0
            # deletion: (i-1, j) -> column index c + 1
            if c + 1 < width and prev[c + 1] < INF:
                d = prev[c + 1] + del_cost
                if d < best:
                    best, op = d, 2
            # insertion: (i, j-1) -> column index c - 1
            if j > 0 and c - 1 >= 0 and row[c - 1] < INF:
                d = row[c - 1] + ins_cost(target[j - 1])
                if d < best:
                    best, op = d, 1
            # adjacent transposition: (i-2, j-2) -> same column index
            if i > 1 and j > 1 and source[i - 1] == target[j - 2] and source[i - 2] == target[j - 1] \
                    and source[i - 1] != target[j - 1] and cost[i - 2][c] < INF:
                d = cost[i - 2][c] + trans_cost
                if d < best:
                    best, op = d, 3
            row[c], prow[c] = best, op
            if best < best_row:
                best_row = best
        if best_row > ceiling:
            n = i          # nothing beyond this row can be profitable
            break
    # best reach per target end
    per_reach = {}
    for i in range(0, n + 1):
        for j in range(max(1, i - budget), min(m, i + budget) + 1):
            c = cost[i][col(i, j)]
            if c < INF:
                prev_best = per_reach.get(j)
                if prev_best is None or c < prev_best[0] or (c == prev_best[0] and i > prev_best[1]):
                    per_reach[j] = (c, i)
    ranked = sorted(per_reach.items(), key=lambda kv: -(literal_span(kv[0]) - kv[1][0]))
    picks = ranked[:max_endpoints]
    if m in per_reach and all(j != m for j, _ in picks):
        picks.append((m, per_reach[m]))
    results = []
    for j, (c, i) in picks:
        script, ii, jj = [], i, j
        while ii or jj:
            op = parent[ii][col(ii, jj)]
            if op == 0:
                if source[ii - 1] != target[jj - 1]:
                    script.append((SUB, ii - 1, target[jj - 1]))
                ii -= 1; jj -= 1
            elif op == 1:
                script.append((INS, ii, target[jj - 1])); jj -= 1
            elif op == 2:
                script.append((DELETE, ii - 1, 0)); ii -= 1
            else:
                script.append((TRANS, ii - 2, 0)); ii -= 2; jj -= 2
        if len(script) <= budget:
            script.reverse()
            results.append((i, j, tuple(script)))
    return results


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


class PhraseBook:
    """Distinct promoted phrases in move-to-front order (age 0 = most recent).

    A window reference promotes its *source* span, unpatched: later repeats cite
    the ancestor and pay only for their own mutations, not for a sibling's.
    Citing a phrase moves it to the front, so a region reused in rotation among
    k others costs about log2(k) bits. Seeds at several offsets let a phrase be
    retrieved when its first bytes are mutated; retrieval is heuristic, only the
    age is coded. Encoder and decoder update the book identically.
    """
    OFFSETS = (0, 8, 16, 24, 32, 48, 64, 128, 256, 512, 768)      # seeds stored
    QUERIES = tuple(range(16)) + (16, 32, 64, 128, 256, 512)      # data offsets tried

    def __init__(self, seed=8, posting_limit=32, limit=4096):
        self.seed, self.limit = seed, limit
        self.mtf = []
        self.live = set()
        self.postings = defaultdict(lambda: deque(maxlen=posting_limit))

    def touch(self, phrase):
        """Promote a new phrase or move an existing one to the front."""
        if phrase in self.live:
            self.mtf.remove(phrase)
            self.mtf.insert(0, phrase)
            return
        self.mtf.insert(0, phrase)
        self.live.add(phrase)
        if len(self.mtf) > self.limit:
            self.live.discard(self.mtf.pop())
        q = self.seed
        for offset in self.OFFSETS:
            if offset + q <= len(phrase):
                self.postings[phrase[offset:offset + q]].append((phrase, offset))

    def by_age(self, age):
        return self.mtf[age]

    def candidates(self, data, pos, budget, limit=8):
        hits = Counter()
        q = self.seed
        for offset in self.QUERIES:
            if pos + offset + q > len(data):
                break
            for phrase, at in self.postings.get(data[pos + offset:pos + offset + q], ()):
                if phrase not in self.live:
                    continue
                # The phrase byte at `at` lines up with data[pos + offset], so the
                # phrase would start at data[pos + offset - at]: skip the leading
                # at - offset bytes. A slightly negative skip is left to insertions.
                skip = at - offset
                if skip >= 0 or -skip <= budget:
                    hits[phrase, max(skip, 0)] += 1
        ranked = sorted(hits, key=lambda key: -hits[key])[:limit]
        return [(self.mtf.index(phrase), phrase, skip) for phrase, skip in ranked]


def compress(data, max_dist=2, window=65536, max_match=1024,
             use_transposition=False, use_substitution=True, stats=None,
             candidate_limit=12, progress=None, min_patch_length=32, promote=False):
    if window < 256 or max_match < 8 or not 0 <= max_dist <= MAX_EDITS:
        raise ValueError('Invalid window, match length, or edit budget')
    stats = stats if stats is not None else {}
    stats.update(phrases=0, edited_phrases=0, edited_bytes=0, candidates=0,
                 alignments=0, operations=Counter(), estimated_saved_bits=0.0,
                 phrase_references=0, phrase_exact=0)
    index = WindowIndex(data, window)
    book = PhraseBook() if promote else None
    prices = Prices(data)
    pos, n, tokens, pending = 0, len(data), [], bytearray()
    literal_prefix = [0.0]
    for b in data:
        literal_prefix.append(literal_prefix[-1] + prices.literal[b])

    def literal_span(start, end):
        return literal_prefix[end] - literal_prefix[start]

    # Geometric length/distance/age priors approximate separate entropy contexts.
    def edit_cost(length, edits):
        cost = len(edits)
        previous = 0
        for op, at, char in edits:
            cost += 2 + min(math.log2(length + 1), 1 + 2 * math.log2(at - previous + 1))
            if op in (SUB, INS):
                cost += prices.literal[char]
            previous = at
        return cost

    def alignment_costs(length):
        # Per-edit constants: 1 bit of count, an op symbol (~1.5 bits), a position
        # assumed uniform in the source, and the literal price of any new byte.
        position = 2.5 + math.log2(length + 1)
        return (lambda ch: position + prices.literal[ch],     # substitution
                lambda ch: position + prices.literal[ch],     # insertion
                position,                                     # deletion
                position)                                     # transposition

    def costed_alignment(source, at):
        """Snake search bounds the useful span; the bit-cost DP runs only there."""
        target = data[at:at + len(source) + max_dist]
        ends = extensions(source, target, max_dist, use_transposition, use_substitution)
        if not ends:
            return []
        span = min(len(source), max(i for i, _, _ in ends) + max_dist)
        if max_dist == 0:
            return [(i, j, ()) for i, j, _ in ends]
        sub_c, ins_c, del_c, trans_c = alignment_costs(span)
        return align(source[:span], target[:span + max_dist], max_dist,
                     sub_c if use_substitution else (lambda ch: math.inf), ins_c, del_c,
                     trans_c if use_transposition else math.inf,
                     lambda j: literal_span(at, at + j), max_endpoints=3)

    def edited_flag(edits):
        probability = (stats['edited_phrases'] + 1) / (stats['phrases'] + 128)
        return -math.log2(probability if edits else 1 - probability)

    def copy_cost(distance, length, edits=()):
        cost = 2 + math.log2(distance + 1) + 2 * math.log2(length + 1) + edited_flag(edits)
        return cost + (edit_cost(length, edits) if edits else 0)

    # Adaptive (KT-style) prices for the phrase streams, mirroring the arithmetic
    # coder's behaviour: a value seen often is cheap, an unseen one pays an escape.
    phrase_counts = {'age': Counter(), 'skip': Counter(), 'trim': Counter()}
    phrase_totals = {'age': 0, 'skip': 0, 'trim': 0}

    def adaptive_cost(stream, value, alphabet):
        count = phrase_counts[stream][value]
        total = phrase_totals[stream]
        if count:
            return math.log2((total + 1) / count)
        return math.log2((total + 1) / 0.5) + (0 if value == 0 else math.log2(value + 1))

    def observe_phrase(age, skip, trim):
        for stream, value in (('age', age), ('skip', skip), ('trim', trim)):
            phrase_counts[stream][value] += 1
            phrase_totals[stream] += 1

    def phrase_cost(age, length, skip, trim, edits=()):
        cost = 2 + adaptive_cost('age', age, len(book.mtf)) + adaptive_cost('skip', skip, 0) \
            + adaptive_cost('trim', trim, 0)
        return cost + edited_flag(edits) + (edit_cost(length, edits) if edits else 0)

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
        # Default decision: exact window reference or one literal byte.
        token, consumed, edits = (1, distance, length, []) if distance else None, length, ()
        best_saving = 0.0
        choices = []  # (estimate, cost, consumed, token)
        if max_dist and length < max_match:
            references = references_at(pos) if max_dist == 2 else index.candidates(pos, max_dist, candidate_limit)
            stats['candidates'] += len(references)
            for ref in references:
                source = data[ref:min(pos, ref + max_match)]
                if len(source) < 8:
                    continue
                stats['alignments'] += 1
                for source_length, reach, script in costed_alignment(source, pos):
                    if script and reach > length and reach >= min_patch_length:
                        # First rank by literal savings; exact parse verifies finalists.
                        cost = copy_cost(pos - ref, source_length, script)
                        choices.append((literal_span(pos, pos + reach) - cost, cost, reach,
                                        (1, pos - ref, source_length, list(script))))
        if book is not None and book.mtf:
            candidates = book.candidates(data, pos, max_dist, candidate_limit)
            stats['candidates'] += len(candidates)
            for age, phrase, skip in candidates:
                source = phrase[skip:]
                if len(source) < 8:
                    continue
                stats['alignments'] += 1
                for source_length, reach, script in costed_alignment(source, pos):
                    if reach < 8 or (script and reach <= length):
                        continue
                    trim = len(source) - source_length
                    cost = phrase_cost(age, source_length, skip, trim, script)
                    choices.append((literal_span(pos, pos + reach) - cost, cost, reach,
                                    (2, age, skip, trim, list(script))))
        if choices:
            choices.sort(key=lambda c: -c[0])
            finalists = choices[:6]
            # Same endpoint for all comparisons. Future postings simulate
            # reference availability independently of tokenization.
            horizon = min(n, pos + max(c[2] for c in finalists) + 16)
            prospective = defaultdict(list)
            for at in range(pos, horizon):
                prospective[data[at:at + index.seed]].append(at)
                prospective[data[at:at + index.patch_seed]].append(at)
            baseline = exact_cost(pos, horizon, prospective)
            for _, cost, reach, candidate in finalists:
                total_cost = cost + exact_cost(pos + reach, horizon, prospective)
                saving = baseline - total_cost
                if saving > best_saving + 0.5:
                    token, consumed, edits = candidate, reach, candidate[-1]
                    best_saving = saving
        if token is not None:
            if pending:
                tokens.append((0, bytes(pending)))
                pending.clear()
            actual = data[pos:pos + consumed]
            if token[0] == 1:
                source = phrase = data[pos - token[1]:pos - token[1] + token[2]]
            else:
                phrase = book.by_age(token[1])
                source = phrase[token[2]:len(phrase) - token[3]]
                observe_phrase(token[1], token[2], token[3])
                stats['phrase_references'] += 1
                stats['phrase_exact'] += not edits
            if edits or token[0] == 2:
                assert apply_patch(source, edits) == actual, 'Alignment did not reconstruct input'
            tokens.append(token)
            if edits:
                stats['edited_phrases'] += 1
                stats['edited_bytes'] += consumed
                stats['operations'].update(op for op, _, _ in edits)
                stats['estimated_saved_bits'] += best_saving
            if book is not None and len(source) >= PROMOTE_MIN:
                book.touch(source)  # cited sub-spans become phrases of their own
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


def decompress(tokens, original_size=None, promote=False):
    output = bytearray()
    book = PhraseBook() if promote else None

    def room(extra):
        if original_size is not None and len(output) + extra > original_size:
            raise ValueError('LZ77 output exceeds declared size')

    for token in tokens:
        kind = token[0]
        if kind == 0:
            output.extend(token[1])
            room(0)
            continue
        if kind == 1:
            _, distance, length, edits = token
            if distance <= 0 or distance > len(output) or length <= 0:
                raise ValueError('Invalid LZ77 reference')
            start = len(output) - distance
            if edits:
                if length > distance:
                    raise ValueError('Patched references must not overlap')
                phrase = bytes(output[start:start + length])
                produced = apply_patch(phrase, edits)
                room(len(produced))
                output.extend(produced)
            else:
                room(length)
                for _ in range(length):
                    output.append(output[-distance])
                phrase = bytes(output[start:start + length])
        elif kind == 2 and promote:
            _, age, skip, trim, edits = token
            if not 0 <= age < len(book.mtf) or skip < 0 or trim < 0:
                raise ValueError('Invalid phrase reference')
            phrase = book.by_age(age)
            if skip + trim >= len(phrase):
                raise ValueError('Invalid phrase span')
            phrase = phrase[skip:len(phrase) - trim]
            produced = apply_patch(phrase, edits)
            room(len(produced))
            output.extend(produced)
        else:
            raise ValueError('Invalid LZ77 token')
        if promote and len(phrase) >= PROMOTE_MIN:
            book.touch(phrase)
    return bytes(output)
