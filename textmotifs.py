"""Word-level structure for text inputs: repeated phrases, slot frames, stems.

Byte-level LZ parsing fragments prose at arbitrary boundaries, so repeated
linguistic units rarely surface as named families. This module treats words as
the symbols: it finds maximal repeated word n-grams (phrases), n-grams that
agree everywhere but one position (frames with a slot and its fillers), and
words sharing a stem with different suffixes. Each item carries byte offsets
of its occurrences so a viewer can highlight them, and the same surprise
metric as the byte-level report: explained bits x variation.
"""
import math
import re
from collections import Counter, defaultdict

TOKEN = re.compile(r"\w+(?:[’'`]\w+)*|[^\w\s]+", re.UNICODE)   # keep father’s, don’t as one token
MAX_N = 10
STOPWORDS = set("""a an the and or but if then than as of at by for with about into onto from to in on
over under up down out off is am are was were be been being have has had do does did will would shall should
can could may might must i me my we our you your he him his she her it its they them their this that these
those there here who whom whose which what when where why how not no nor so too very s t d ll re ve""".split())
SUFFIXES = ('', 's', 'es', 'ed', 'd', 'ing', 'er', 'ers', 'ly', 'ness', 'ment', 'ful', 'less', 'ish', 'y', 'ies', 'ied')


def tokenize(text):
    """Tokens with char and byte offsets. Returns list of dict(word, lower, start, end, bstart, bend)."""
    tokens = []
    byte_at = [0]
    for ch in text:
        byte_at.append(byte_at[-1] + len(ch.encode('utf-8')))
    for m in TOKEN.finditer(text):
        tokens.append(dict(word=m.group(), lower=m.group().lower(), start=m.start(), end=m.end(),
                           bstart=byte_at[m.start()], bend=byte_at[m.end()]))
    return tokens


def analyze_text(data, max_items=60):
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        return None
    tokens = tokenize(text)
    if len(tokens) < 40:
        return None
    words = [t['lower'] for t in tokens]
    unigram = Counter(words)
    total = len(words)
    bits = {w: -math.log2(c / total) for w, c in unigram.items()}
    is_word = [bool(re.match(r'\w', w)) for w in words]
    content = lambda w: bool(re.match(r'\w', w)) and w not in STOPWORDS

    # ---- repeated n-grams, maximal --------------------------------------------
    grams = {}
    for n in range(2, MAX_N + 1):
        counts = defaultdict(list)
        for i in range(total - n + 1):
            key = tuple(words[i:i + n])
            counts[key].append(i)
        kept = {k: v for k, v in counts.items() if len(v) >= 2 and any(is_word[i] for i in range(n) for _ in [0]) }
        if not kept:
            break
        grams[n] = kept
    phrases = []
    for n, table in grams.items():
        longer = grams.get(n + 1, {})
        for key, positions in table.items():
            if not any(content(k) for k in key):
                continue  # punctuation and closed-class words only: grammar, not a motif
            subsumed = False
            for lk, lp in longer.items():
                if len(lp) == len(positions) and (lk[:-1] == key or lk[1:] == key):
                    subsumed = True
                    break
            if subsumed:
                continue
            explained = (len(positions) - 1) * sum(bits[w] for w in key)
            phrases.append(dict(kind='phrase', words=list(key), n=n, count=len(positions), explained=explained,
                                occurrences=[(tokens[p]['bstart'], tokens[p + n - 1]['bend']) for p in positions],
                                display=text[tokens[positions[0]]['start']:tokens[positions[0] + n - 1]['end']]))
    phrases.sort(key=lambda p: -p['explained'])

    # ---- frames: n-grams equal except one slot --------------------------------
    frames = []
    seen = set()
    for n in range(2, 7):
        table = grams.get(n)
        if not table:
            # frames can also come from grams seen only once each; build from all positions
            table = defaultdict(list)
            for i in range(total - n + 1):
                table[tuple(words[i:i + n])].append(i)
        for slot in range(n):
            groups = defaultdict(list)
            for key, positions in table.items():
                if not re.match(r'\w', key[slot]):
                    continue
                frame_key = key[:slot] + ('•',) + key[slot + 1:]
                if not any(content(k) for k in frame_key if k != '•'):
                    continue
                groups[frame_key].append((key[slot], positions))
        # (loop continues below)
            for frame_key, fillers in groups.items():
                if len(fillers) < 2:
                    continue
                occ = sum(len(p) for _, p in fillers)
                if occ < 3 or frame_key in seen:
                    continue
                seen.add(frame_key)
                fixed_bits = sum(bits[w] for w in frame_key if w != '•')
                top_share = max(len(p) for _, p in fillers) / occ
                variation = 1 - top_share
                explained = (occ - 1) * fixed_bits
                occurrences = []
                for filler, positions in fillers:
                    for p in positions:
                        occurrences.append((tokens[p]['bstart'], tokens[p + n - 1]['bend'], tokens[p + slot]['bstart'], tokens[p + slot]['bend']))
                frames.append(dict(kind='frame', words=list(frame_key), n=n, slot=slot, count=occ,
                                   fillers=sorted(((f, len(p)) for f, p in fillers), key=lambda x: -x[1]),
                                   explained=explained, variation=variation, score=explained * variation,
                                   occurrences=occurrences))
    frames.sort(key=lambda f: -f['score'])

    # ---- stems ------------------------------------------------------------------
    vocab = sorted(w for w in unigram if re.fullmatch(r'[^\W\d_]+', w) and len(w) >= 4)
    stem_groups = defaultdict(set)
    for w in vocab:
        for suffix in SUFFIXES:
            if suffix and w.endswith(suffix) and len(w) - len(suffix) >= (5 if suffix in ('er', 'ers', 'y', 'ly', 'ish') else 4):
                stem_groups[w[:-len(suffix)]].add(w)
            elif not suffix:
                stem_groups[w].add(w)
    # merge: a stem family is a stem whose group has >= 2 distinct members
    stems = []
    used = set()
    for stem, members in sorted(stem_groups.items(), key=lambda kv: -len(kv[1])):
        members = {m for m in members if m not in used}
        if len(members) < 2:
            continue
        used |= members
        occ = sum(unigram[m] for m in members)
        explained = (occ - 1) * -math.log2(occ / total)
        variation = 1 - max(unigram[m] for m in members) / occ
        occurrences = [(t['bstart'], t['bend']) for t in tokens if t['lower'] in members]
        stems.append(dict(kind='stem', stem=stem, members=sorted(((m, unigram[m]) for m in members), key=lambda x: -x[1]),
                          count=occ, explained=explained, variation=variation, score=explained * variation,
                          occurrences=occurrences))
    stems.sort(key=lambda s: -s['score'])

    covered = set()
    for p in phrases[:max_items]:
        for a, b in p['occurrences']:
            covered.update(range(a, b))
    return dict(words=total, vocabulary=len(unigram), word_bits=sum(bits[w] for w in words) / 8,
                phrases=phrases[:max_items], frames=frames[:max_items], stems=stems[:max_items],
                phrase_coverage=len(covered) / max(1, len(data)))


def markdown(ts):
    if not ts:
        return ''
    out = ['## Word-level structure', '',
           f"{ts['words']:,} word tokens, vocabulary {ts['vocabulary']:,}; unigram model cost {ts['word_bits']:,.0f} bytes. "
           f"Top repeated phrases cover {ts['phrase_coverage']:.0%} of the input.", '',
           '### Repeated phrases (maximal, by explained bits)', '', '| phrase | words | count | explained bits |', '|---|---:|---:|---:|']
    for p in ts['phrases'][:25]:
        out.append(f"| `{p['display'].replace(chr(10), '↵')}` | {p['n']} | {p['count']} | {p['explained']:,.0f} |")
    out += ['', '### Frames with a slot (surprise = explained bits × filler diversity)', '', '| frame | occurrences | fillers |', '|---|---:|---|']
    for f in ts['frames'][:25]:
        out.append(f"| `{' '.join(f['words'])}` | {f['count']} | " + ', '.join(f"{w} ×{c}" for w, c in f['fillers'][:8]) + ' |')
    out += ['', '### Stem families', '', '| stem | members |', '|---|---|']
    for s in ts['stems'][:25]:
        out.append(f"| `{s['stem']}` | " + ', '.join(f"{m} ×{c}" for m, c in s['members']) + ' |')
    return '\n'.join(out) + '\n'
