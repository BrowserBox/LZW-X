"""Bounded prefix alignment and indexed phrase search shared by the codecs.

Alignment uses optimal-string-alignment transpositions (not unrestricted
Damerau-Levenshtein). Every returned script uses coordinates in the source.
"""
from collections import defaultdict, deque

MATCH, SUB, INS, DELETE, TRANS = range(5)


def prefix_scores(source, target, budget, transpositions=False, substitutions=True,
                  traceback=False):
    """All feasible nonempty target endpoints; O(len(source) * budget) storage
    with traceback, O(budget) without it. No full rectangular allocation.
    """
    n, m = len(source), min(len(target), len(source) + budget)
    infinity = budget + 1
    previous = {j: j for j in range(min(m, budget) + 1)}
    before_previous = {}
    parents = {} if traceback else None
    if traceback:
        for j in range(1, min(m, budget) + 1):
            parents[0, j] = (0, j - 1, INS)
    for i in range(1, n + 1):
        row = {}
        if i <= budget:
            row[0] = i
            if traceback:
                parents[i, 0] = (i - 1, 0, DELETE)
        for j in range(max(1, i - budget), min(m, i + budget) + 1):
            if source[i - 1] == target[j - 1]:
                value = previous.get(j - 1, infinity)
                parent = (i - 1, j - 1, MATCH)
            else:
                value = previous.get(j - 1, infinity) + 1 if substitutions else infinity
                parent = (i - 1, j - 1, SUB)
            deletion = previous.get(j, infinity) + 1
            if deletion < value:
                value, parent = deletion, (i - 1, j, DELETE)
            insertion = row.get(j - 1, infinity) + 1
            if insertion < value:
                value, parent = insertion, (i, j - 1, INS)
            if (transpositions and i > 1 and j > 1
                    and source[i - 1] == target[j - 2]
                    and source[i - 2] == target[j - 1]):
                swap = before_previous.get(j - 2, infinity) + 1
                if swap < value:
                    value, parent = swap, (i - 2, j - 2, TRANS)
            if value <= budget:
                row[j] = value
                if traceback:
                    parents[i, j] = parent
        # A transposition can jump one empty row; retain that possibility.
        if not row and (not transpositions or not previous):
            return []
        before_previous, previous = previous, row
    results = []
    for end, distance in previous.items():
        if end == 0 or distance > budget:
            continue
        if not traceback:
            results.append((distance, end, None))
            continue
        edits = []
        i, j = n, end
        while i or j:
            pi, pj, op = parents[i, j]
            if op == SUB:
                edits.append((SUB, pi, target[pj]))
            elif op == INS:
                edits.append((INS, pi, target[pj]))
            elif op == DELETE:
                edits.append((DELETE, pi, 0))
            elif op == TRANS:
                edits.append((TRANS, pi, 0))
            i, j = pi, pj
        edits.reverse()
        results.append((distance, end, edits))
    return results


def apply_patch(source, edits):
    """Strict patch application; invalid scripts are rejected, never ignored."""
    result = bytearray()
    cursor = 0
    for op, pos, char in edits:
        if pos < cursor or pos > len(source):
            raise ValueError('Invalid edit position')
        result.extend(source[cursor:pos])
        if op == INS:
            result.append(char)
            cursor = pos
        elif op == SUB and pos < len(source):
            result.append(char)
            cursor = pos + 1
        elif op == DELETE and pos < len(source):
            cursor = pos + 1
        elif op == TRANS and pos + 1 < len(source):
            result.extend(source[pos:pos + 2][::-1])
            cursor = pos + 2
        else:
            raise ValueError('Invalid edit operation')
    result.extend(source[cursor:])
    return bytes(result)


class PhraseIndex:
    """Trie exact lookup plus bounded seed postings for long fuzzy candidates.

    Two separated seeds let an early mismatch still retrieve a long phrase.
    Retrieval is deliberately heuristic; the search budget bounds encoder work.
    Implicit trie nodes are not codes, so patched phrases need not make the
    dictionary prefix-closed.
    """
    def __init__(self, seed_size=3, posting_limit=48):
        self.children = [{}]
        self.codes = [-1]
        self.entries = []
        self.seed_size = seed_size
        self.posting_limit = posting_limit
        self.seeds = defaultdict(lambda: deque(maxlen=posting_limit))
        self.max_length = 1
        for value in range(256):
            self.add(bytes([value]))

    def add(self, phrase):
        code = len(self.entries)
        self.entries.append(phrase)
        self.max_length = max(self.max_length, len(phrase))
        node = 0
        for char in phrase:
            child = self.children[node].get(char)
            if child is None:
                child = len(self.children)
                self.children[node][char] = child
                self.children.append({})
                self.codes.append(-1)
            node = child
        self.codes[node] = code
        q = self.seed_size
        if len(phrase) >= 2 * q:
            for offset in (0, len(phrase) - q):
                self.seeds[phrase[offset:offset + q]].append((code, offset))
        return code

    def exact(self, data, pos, end=None):
        end = len(data) if end is None else end
        node, best_code, best_len = 0, data[pos], 1
        for cursor in range(pos, min(end, pos + self.max_length)):
            node = self.children[node].get(data[cursor], -1)
            if node == -1:
                break
            if self.codes[node] >= 0:
                best_code, best_len = self.codes[node], cursor - pos + 1
        return best_code, best_len

    def candidates(self, data, pos, exact_length, budget, limit=16):
        hits = {}
        q = self.seed_size
        # Bound query work even when a very long patched phrase enters the trie.
        stop = min(len(data) - q + 1, pos + self.max_length + budget, pos + 256)
        for at in range(pos, stop):
            for code, offset in self.seeds.get(data[at:at + q], ()):
                if abs(at - pos - offset) <= budget:
                    length = len(self.entries[code])
                    if length + budget > exact_length:
                        hits[code] = hits.get(code, 0) + 1
        return sorted(hits, key=lambda c: (-hits[c], -len(self.entries[c]), -c))[:limit]
