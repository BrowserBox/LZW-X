"""Structure report: what the LZ7P token stream says about the input.

The compressor's choices are an annotation. Promoted phrases are repeat families
(ancestor sequences), phrase references are copies with their edit scripts as
variants, and a family whose origin span was itself produced by earlier families
is a composition: a grammar rule. This module replays a token stream with
provenance and writes that structure as Markdown or a static HTML page.
"""
import html
from collections import Counter, defaultdict
from matching import SUB, INS, DELETE, TRANS, apply_patch
from lz77x import PROMOTE_MIN

OP_NAMES = {SUB: 'sub', INS: 'ins', DELETE: 'del', TRANS: 'trans'}
BINS = 10


class Family:
    def __init__(self, fid, text, origin, defined_by):
        self.id, self.text, self.origin, self.defined_by = fid, text, origin, defined_by
        self.citations = []          # dict(start, end, skip, trim, edits, token)
        self.parents = []            # (family id or 'copy'/'literal', overlap bytes)
        self.depth = 0

    @property
    def covered(self):
        return sum(c['end'] - c['start'] for c in self.citations)

    @property
    def edits(self):
        return [e for c in self.citations for e in c['edits']]


def analyze(data, tokens, promote=True):
    """Replay tokens; return dict(frames, families, grammar, coverage)."""
    output = bytearray()
    frames = []
    book = []                        # list of Family in MTF order
    by_text = {}
    families = []

    def frame_cover(a, b):
        """Which frames produced output[a:b]; returns (label, overlap) list."""
        parts = []
        for f in frames:
            lo, hi = max(a, f['start']), min(b, f['end'])
            if hi > lo:
                label = f.get('family', 'copy' if f['kind'] == 1 else 'literal')
                parts.append((label, hi - lo))
        return parts

    def touch(text, origin, defined_by, at_frame):
        fam = by_text.get(text)
        if fam is None:
            fam = Family(len(families), text, origin, defined_by)
            fam.parents = frame_cover(*origin)
            parent_depths = [families[p].depth for p, _ in fam.parents if isinstance(p, int)]
            fam.depth = 1 + max(parent_depths) if parent_depths else 0
            families.append(fam)
            by_text[text] = fam
            frames[at_frame].setdefault('defines', fam.id)
        else:
            book.remove(fam)
        book.insert(0, fam)
        if len(book) > 4096:
            dropped = book.pop()
            by_text.pop(dropped.text, None)
        return fam

    for index, token in enumerate(tokens):
        kind = token[0]
        frame = dict(index=index, kind=kind, start=len(output))
        if kind == 0:
            output.extend(token[1])
            frame['edits'] = []
        elif kind == 1:
            _, distance, length, edits = token
            start = len(output) - distance
            if edits:
                source = bytes(output[start:start + length])
                output.extend(apply_patch(source, edits))
            else:
                for _ in range(length):
                    output.append(output[-distance])
                source = bytes(output[start:start + length])
            frame.update(distance=distance, length=length, edits=list(edits),
                         origin=(start, start + length))
            frame['end'] = len(output)
            frames.append(frame)
            if promote and len(source) >= PROMOTE_MIN:
                fam = touch(source, (start, start + length), index, index)
                frame['family'] = fam.id
                fam.citations.append(dict(start=frame['start'], end=frame['end'], skip=0, trim=0,
                                          edits=list(edits), token=index, definition=True))
            continue
        else:
            _, age, skip, trim, edits = token
            fam = book[age]
            source = fam.text[skip:len(fam.text) - trim]
            output.extend(apply_patch(source, edits))
            frame.update(age=age, skip=skip, trim=trim, edits=list(edits), family=fam.id)
            frame['end'] = len(output)
            frames.append(frame)
            origin = (fam.origin[0] + skip, fam.origin[1] - trim)
            cited = touch(source, origin, index, index) if len(source) >= PROMOTE_MIN else fam
            frame['family'] = cited.id
            cited.citations.append(dict(start=frame['start'], end=frame['end'], skip=skip, trim=trim,
                                        edits=list(edits), token=index, definition=False))
            continue
        frame['end'] = len(output)
        frames.append(frame)

    coverage = Counter()
    for f in frames:
        key = 'family' if 'family' in f else ('copy' if f['kind'] == 1 else 'literal')
        coverage[key] += f['end'] - f['start']
    grammar = []
    for f in frames:
        if 'family' in f:
            grammar.append(f"F{f['family']}" + ('*' if f['edits'] else ''))
        elif f['kind'] == 1:
            grammar.append('copy')
        else:
            grammar.append(f"lit{f['end'] - f['start']}")
    return dict(frames=frames, families=families, grammar=grammar, coverage=coverage,
                output=bytes(output), size=len(output), bits_per_byte=literal_bits_per_byte(data))


def literal_bits_per_byte(data):
    import math
    counts = Counter(data)
    n = max(1, len(data))
    return -sum(c / n * math.log2(c / n) for c in counts.values()) if counts else 8.0


def surprise(fam, bits_per_byte):
    """Explained bits x variation share. Returns (score, explained_bits, variation, variant_bits)."""
    import math
    copies = len(fam.citations)
    explained = max(0, copies - 1) * len(fam.text) * bits_per_byte
    edited = sum(1 for c in fam.citations if c['edits'])
    variation = edited / copies if copies else 0.0
    variant_bits = 0.0
    for op, pos, ch in fam.edits:
        variant_bits += 2 + math.log2(len(fam.text) + 1) + (bits_per_byte if op in (SUB, INS) else 0)
    return explained * variation, explained, variation, variant_bits


def position_heat(fam):
    """Edit count per position of the family text (insertions count at their gap)."""
    heat = [0] * (len(fam.text) + 1)
    for op, pos, _ in fam.edits:
        if pos < len(heat):
            heat[pos] += 1
        if op == TRANS and pos + 1 < len(heat):
            heat[pos + 1] += 1
    return heat


def hotspots(fam):
    bins = [0] * BINS
    n = max(1, len(fam.text))
    for op, pos, _ in fam.edits:
        bins[min(BINS - 1, pos * BINS // n)] += 1
    return bins


def family_rows(analysis, limit=None):
    bpb = analysis['bits_per_byte']
    fams = sorted(analysis['families'], key=lambda f: (-surprise(f, bpb)[0], -f.covered))
    return fams[:limit] if limit else fams


def show_text(b, limit=96):
    s = b[:limit].decode('latin-1').replace('\n', '↵').replace('\r', '')
    return s + ('…' if len(b) > limit else '')


def rule(fam, analysis):
    parts = []
    for label, overlap in fam.parents:
        parts.append(f"F{label}" if isinstance(label, int) else label)
    if not parts:
        return 'literals'
    merged = [parts[0]]
    for p in parts[1:]:
        if p != merged[-1]:
            merged.append(p)
    return ' · '.join(merged)


def markdown(analysis, title='Structure report'):
    size = analysis['size']
    cov = analysis['coverage']
    fams = analysis['families']
    out = [f"# {title}", '',
           f"Input: {size:,} bytes. Tokens: {len(analysis['frames']):,}. Repeat families: {len(fams)}.", '',
           '## Coverage', '',
           '| region kind | bytes | share |', '|---|---:|---:|']
    for key in ('family', 'copy', 'literal'):
        out.append(f"| {dict(family='copies of a named family', copy='short unnamed copies', literal='literal (novel) bytes')[key]} | {cov[key]:,} | {cov[key] / max(1, size):.1%} |")
    all_edits = [e for f in fams for e in f.edits]
    ops = Counter(op for op, _, _ in all_edits)
    out += ['', '## Variants', '',
            f"{len(all_edits)} edits across {sum(len(f.citations) for f in fams)} family copies: "
            + ', '.join(f"{OP_NAMES[o]} {ops[o]}" for o in (SUB, INS, DELETE, TRANS) if ops[o]) + '.',
            f"Edit density on covered family bytes: {1000 * len(all_edits) / max(1, cov['family']):.2f} per kb.", '']
    depth = Counter(f.depth for f in fams)
    out += ['## Recursion', '',
            'Derivation depth = how many levels of earlier families a family is composed from.', '',
            '| depth | families |', '|---:|---:|'] + [f"| {d} | {depth[d]} |" for d in sorted(depth)] + ['']
    out += ['## Families, ranked by surprise', '',
            'surprise = explained bits × variation. explained bits = (copies − 1) × length × literal bits/byte; '
            'variation = share of copies that differ from the ancestor. Under each consensus, `^` marks positions '
            'where copies carry edits (more `^` stacked in the histogram line = more copies).', '']
    bpb = analysis['bits_per_byte']
    for f in family_rows(analysis, 40):
        e = f.edits
        score, explained, variation, vbits = surprise(f, bpb)
        heat = position_heat(f)[:96]
        marks = ''.join('^' if h else ' ' for h in heat).rstrip()
        out += [f"### F{f.id}: surprise {score:,.0f} · {len(f.text)} bytes × {len(f.citations)} copies · variation {variation:.0%} · {vbits:,.0f} variant bits · depth {f.depth}", '',
                f"- consensus: `{show_text(f.text)}`"]
        if marks:
            out.append(f"- edits at:   `{marks}`")
        out += ['']  # placeholder removed below
        out.pop()
        out += ['- explained {:,.0f} bits over {:,} covered bytes'.format(explained, f.covered),
                f"- defined at byte {f.origin[0]:,}; composition: {rule(f, analysis)}",
                f"- edits: {len(e)} ({1000 * len(e) / max(1, f.covered):.2f}/kb): "
                + (', '.join(f"{OP_NAMES[o]} {c}" for o, c in Counter(op for op, _, _ in e).most_common()) or 'none'),
                f"- edit positions along the family (10 bins): {' '.join(str(b) for b in hotspots(f))}",
                f"- loci: " + ', '.join(f"{c['start']:,}" + (f"+{len(c['edits'])}e" if c['edits'] else '') for c in f.citations[:24])
                + (' …' if len(f.citations) > 24 else ''), '']
    g = analysis['grammar']
    trans = Counter(zip([x for x in g if x.startswith('F')], [x for x in g if x.startswith('F')][1:]))
    out += ['## Grammar line', '', 'Token sequence as family ids (`*` = edited copy), `copy` = short unnamed repeat, `litN` = N novel bytes.', '',
            '```', ' '.join(g[:400]) + (' …' if len(g) > 400 else ''), '```', '',
            'Most common family transitions: ' + ', '.join(f"{a.rstrip('*')}→{b.rstrip('*')} ×{c}" for (a, b), c in trans.most_common(8)), '']
    return '\n'.join(out)


def html_report(analysis, title='Structure report'):
    size = analysis['size']
    fams = analysis['families']
    palette = ['#0f6e8c', '#3b6fd1', '#2e8b57', '#c77a0a', '#8b3fa8', '#b23a48', '#1f8a70', '#6b5b95',
               '#d95f02', '#1b9e77', '#7570b3', '#e7298a', '#66a61e', '#a6761d', '#666666', '#386cb0']
    color = lambda fid: palette[fid % len(palette)]
    W = 1000
    ribbon = []
    for f in analysis['frames']:
        x0, x1 = f['start'] * W / max(1, size), f['end'] * W / max(1, size)
        fill = color(f['family']) if 'family' in f else ('#9fb0c0' if f['kind'] == 1 else '#e3e8ed')
        label = (f"F{f['family']}" if 'family' in f else ('copy' if f['kind'] == 1 else 'literal')) + f" {f['start']}–{f['end']}"
        ribbon.append(f'<rect x="{x0:.2f}" y="0" width="{max(0.4, x1 - x0):.2f}" height="28" fill="{fill}"><title>{html.escape(label)}</title></rect>')
        if f['edits']:
            ribbon.append(f'<rect x="{x0:.2f}" y="30" width="{max(0.4, x1 - x0):.2f}" height="6" fill="#c77a0a"/>')
    cov = analysis['coverage']
    all_edits = [e for f in fams for e in f.edits]
    ops = Counter(op for op, _, _ in all_edits)
    depth = Counter(f.depth for f in fams)
    cards = []
    bpb = analysis['bits_per_byte']
    for f in family_rows(analysis):
        e = f.edits
        score, explained, variation, vbits = surprise(f, bpb)
        heat = position_heat(f)
        peak = max(heat) or 1
        shown = f.text[:400]
        pieces, run, level = [], '', -1
        for i, b in enumerate(shown):
            lv = min(4, (heat[i] * 4 + peak - 1) // peak) if heat[i] else 0
            if lv != level:
                if run:
                    pieces.append(html.escape(run) if level == 0 else f'<mark class="h{level}">{html.escape(run)}</mark>')
                run, level = '', lv
            run += chr(b) if b != 10 else '↵'
        if run:
            pieces.append(html.escape(run) if level == 0 else f'<mark class="h{level}">{html.escape(run)}</mark>')
        consensus = ''.join(pieces) + ('…' if len(f.text) > 400 else '')
        bins = hotspots(f)
        mx = max(bins) or 1
        bars = ''.join(f'<i style="height:{100 * b / mx:.0f}%" title="{b} edits in bin {i}"></i>' for i, b in enumerate(bins))
        loci = ''.join(f"<tr><td>{c['start']:,}</td><td>{c['end'] - c['start']}</td><td>{c['skip']}/{c['trim']}</td><td>{len(c['edits'])}</td>"
                       f"<td class=mono>{html.escape(', '.join(f'{OP_NAMES[o]}@{p}' + (' ' + repr(chr(ch)) if o in (SUB, INS) else '') for o, p, ch in c['edits']))}</td></tr>"
                       for c in f.citations)
        cards.append(f'''<section class="fam" style="border-left-color:{color(f.id)}">
<h3><span class="sw" style="background:{color(f.id)}"></span>F{f.id} <small>surprise <b>{score:,.0f}</b> · {len(f.text)} bytes × {len(f.citations)} copies · variation {variation:.0%} · {vbits:,.0f} variant bits · explained {explained:,.0f} bits · depth {f.depth}</small></h3>
<p class="mono consensus">{consensus}</p>
<p>Defined at byte {f.origin[0]:,}. Composition: <code>{html.escape(rule(f, analysis))}</code>.
Edits: {len(e)} ({1000 * len(e) / max(1, f.covered):.2f}/kb){': ' + ', '.join(f"{OP_NAMES[o]} {c}" for o, c in Counter(op for op, _, _ in e).most_common()) if e else ''}.</p>
<div class="hist" title="edit positions along the family">{bars}</div>
<details><summary>{len(f.citations)} loci</summary><table><thead><tr><th>start</th><th>len</th><th>skip/trim</th><th>edits</th><th>script</th></tr></thead><tbody>{loci}</tbody></table></details>
</section>''')
    g = analysis['grammar']
    fam_seq = [x for x in g if x.startswith('F')]
    trans = Counter(zip(fam_seq, fam_seq[1:]))
    gram = ' '.join(f'<b style="color:{color(int(x.strip("F*")))}">{x}</b>' if x.startswith('F') else f'<span>{x}</span>' for x in g)
    return f'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<meta name="claude:search" content="Static structure report produced by the LZ7P compressor: repeat families found in an input, their copies and edit variants, a coverage ribbon, a grammar line of family ids, and how families compose from earlier ones. Looks like a genome annotation summary or a clone-detection report.">
<style>
:root{{--ink:#1b2430;--muted:#5d6b7a;--line:#d9e0e7;--bg:#f4f6f8;--panel:#fff;--edit:#c77a0a;color-scheme:light}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 "IBM Plex Sans",system-ui,sans-serif}}
main{{max-width:1100px;margin:0 auto;padding:24px 16px 48px;display:grid;gap:18px}}
h1{{font-size:24px;margin:0}} h2{{font-size:17px;margin:0 0 8px}} h3{{font-size:15px;margin:0 0 6px}} h3 small{{color:var(--muted);font-weight:400}}
.panel{{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:14px 16px}}
.mono,code,td.mono{{font-family:"IBM Plex Mono",ui-monospace,Menlo,monospace;font-size:12.5px}}
.consensus{{white-space:pre-wrap;word-break:break-all;background:var(--bg);padding:6px 8px;border-radius:4px;margin:4px 0 8px}}
svg{{width:100%;height:40px;display:block}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}}
.tile{{border:1px solid var(--line);border-radius:8px;padding:8px 10px}} .tile b{{display:block;font-size:20px;font-variant-numeric:tabular-nums}} .tile span{{font-size:12px;color:var(--muted)}}
.fam{{background:var(--panel);border:1px solid var(--line);border-left:5px solid;border-radius:8px;padding:12px 14px}}
.sw{{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px}}
.hist{{display:flex;align-items:flex-end;gap:2px;height:36px;width:200px;border-bottom:1px solid var(--line);margin:6px 0}} .hist i{{flex:1;background:var(--edit);min-height:1px;display:block}}
table{{border-collapse:collapse;font-size:13px;width:100%}} th,td{{text-align:left;padding:3px 8px;border-bottom:1px solid var(--line);vertical-align:top}} th{{color:var(--muted);font-weight:500}}
.gram{{font-family:"IBM Plex Mono",ui-monospace,monospace;font-size:12px;line-height:1.9;word-break:break-word}} .gram span{{color:var(--muted)}}
details summary{{cursor:pointer;color:var(--muted);font-size:13px}}
mark{{color:inherit;border-radius:2px}} mark.h1{{background:#ffe9c7}} mark.h2{{background:#ffd08a}} mark.h3{{background:#f5a94a}} mark.h4{{background:#e07f12;color:#fff}}
</style></head><body><main>
<header><h1>{html.escape(title)}</h1><p style="color:var(--muted);margin:4px 0 0">What the compressor found: repeat families, their copies and variants, and how families compose from earlier ones. Input {size:,} bytes, {len(analysis['frames']):,} tokens, {len(fams)} families.</p></header>
<section class="panel"><h2>Coverage ribbon</h2><svg viewBox="0 0 {W} 38" preserveAspectRatio="none">{''.join(ribbon)}</svg>
<p style="font-size:13px;color:var(--muted);margin:6px 0 0">Colour = family; grey = short unnamed copy; pale = literal bytes. Amber ticks under the ribbon mark copies that carry edits.</p></section>
<section class="tiles">
<div class="tile"><b>{cov['family'] / max(1, size):.0%}</b><span>of bytes are copies of a named family ({cov['family']:,} B)</span></div>
<div class="tile"><b>{cov['copy'] / max(1, size):.0%}</b><span>short unnamed copies ({cov['copy']:,} B)</span></div>
<div class="tile"><b>{cov['literal'] / max(1, size):.0%}</b><span>novel literal bytes ({cov['literal']:,} B)</span></div>
<div class="tile"><b>{len(all_edits)}</b><span>variants: {', '.join(f"{OP_NAMES[o]} {ops[o]}" for o in (SUB, INS, DELETE, TRANS) if ops[o]) or 'none'}</span></div>
<div class="tile"><b>{1000 * len(all_edits) / max(1, cov['family']):.2f}/kb</b><span>edit density on family copies</span></div>
<div class="tile"><b>{max(depth) if depth else 0}</b><span>max derivation depth · {', '.join(f'd{d}: {depth[d]}' for d in sorted(depth))}</span></div>
</section>
<section class="panel"><h2>Grammar line</h2><p style="font-size:13px;color:var(--muted);margin:0 0 6px">Token sequence as family ids (* = edited copy); <span class="mono">copy</span> = short unnamed repeat; <span class="mono">litN</span> = N novel bytes. Most common transitions: {html.escape(', '.join(f"{a.rstrip('*')}→{b.rstrip('*')} ×{c}" for (a, b), c in trans.most_common(8)) or 'none')}.</p><div class="gram">{gram}</div></section>
<section class="panel"><h2>Families, ranked by surprise</h2><p style="font-size:13px;color:var(--muted);margin:0">surprise = explained bits × variation. Explained bits = (copies − 1) × length × literal bits per byte, the information the family accounts for; variation = share of copies that differ from the ancestor. Long, often-repeated families whose copies carry edits rank first; a perfectly conserved family has structure but no surprise. In each consensus, <mark class="h2">tinted positions</mark> are where copies carry edits; darker means more copies.</p></section>
{''.join(cards)}
</main></body></html>'''
