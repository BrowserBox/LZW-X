#!/usr/bin/env python3
"""Local single-page app for LZW-X: compress your own input and explore the result.

    python3 app.py              # serves http://127.0.0.1:8765
    python3 app.py --port 9000

No third-party dependencies. The page is web/index.html; the API is JSON:

    GET  /api/samples                     -> [{name, description, text}]
    POST /api/compress  {text|base64, algo, budget, window, transpositions}
         -> sizes, per-stream accounting, tokens, and the structure analysis
"""
import argparse
import base64
import io
import json
import os
import random
import sys
import threading
import webbrowser
import zlib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import arch          # noqa: E402
import lz77x         # noqa: E402
import report        # noqa: E402
import textmotifs    # noqa: E402
from matching import SUB, INS  # noqa: E402

MAX_INPUT = 96 * 1024
STREAMS_P = ['kinds', 'run_lengths', 'literals', 'distances', 'lengths', 'ages', 'skips', 'trims',
             'edit_counts', 'ops', 'gaps', 'chars']
STREAMS_X = ['kinds', 'run_lengths', 'literals', 'distances', 'lengths', 'edit_counts', 'ops', 'gaps', 'chars']


def samples():
    from benchmarks import synthetic
    rng = random.Random(3)
    logs = ''.join(f"2026-01-29 12:{i % 60:02d}:{(i * 7) % 60:02d} INFO user_{rng.randrange(6)} "
                   f"{rng.choice(('login', 'logout', 'view', 'edit'))} from 192.168.1.{rng.randrange(40)}\n"
                   for i in range(110))
    rng = random.Random(5)
    records = ''.join(json.dumps(dict(id=i, active=bool(i % 2), value=rng.randrange(1000),
                                      type=rng.choice(['telemetry', 'audit']), tags=['sensor', 'batch']),
                                 separators=(',', ':')) + '\n' for i in range(100))
    base = ("def area(radius):\n    return 3.14159 * radius * radius\n\ndef perimeter(radius):\n    return 2 * 3.14159 * radius\n\n"
            "def describe(radius):\n    return f'circle r={radius} area={area(radius)}'\n\ndef scale(radius, k):\n    return radius * k\n\n")
    v2 = base.replace("3.14159", "math.pi").replace("def area", "def circle_area")
    v3 = v2.replace("radius", "r").replace("circle r=", "circle radius=")
    v4 = v3.replace("math.pi", "PI").replace("def scale", "def scaled")
    versions = "# v1\n" + base + "# v2\nimport math\n" + v2 + "# v3\nimport math\n" + v3 + "# v4\nfrom math import pi as PI\n" + v4
    return [
        dict(name='dna-repeats', description='Eight 48-base templates in random order, 2% mixed mutations',
             text=synthetic(48, 0.02, 'mixed', 8192, seed=11).decode('latin-1')),
        dict(name='dna-clean', description='Same templates, no mutations', text=synthetic(48, 0.0, 'mixed', 4096, seed=11).decode('latin-1')),
        dict(name='logs', description='Log lines with a shared skeleton', text=logs),
        dict(name='json-records', description='Fixed-schema JSON records', text=records),
        dict(name='source-versions', description='Four versions of a small source file', text=versions),
    ]


def compress_payload(data, algo, budget, window, transpositions):
    buf, stats = io.BytesIO(), {}
    arch.write_compressed(buf, algo, data, max_dict_size=window, max_dist=budget,
                          use_transposition=transpositions, stats=stats, candidate_limit=16)
    blob = buf.getvalue()
    tokens = stats.pop('_tokens')
    restored = arch.read_compressed(io.BytesIO(blob))[1]
    names = STREAMS_P if algo == 'lz77p' else STREAMS_X
    streams = [dict(name=n, symbols=s['symbols'], mode=s['mode'],
                    bytes=s['model_bytes'] + s['payload_bytes'] + s['framing_bytes'])
               for n, s in zip(names, stats['streams'])]
    jt = []
    for t in tokens:
        if t[0] == 0:
            jt.append([0, t[1].decode('latin-1')])
        elif t[0] == 1:
            jt.append([1, t[1], t[2], [list(e) for e in t[3]]])
        else:
            jt.append([2, t[1], t[2], t[3], [list(e) for e in t[4]]])
    analysis = report.analyze(data, tokens, promote=(algo == 'lz77p'))
    bpb = analysis['bits_per_byte']
    fams = []
    for f in report.family_rows(analysis):
        score, explained, variation, vbits = report.surprise(f, bpb)
        fams.append(dict(id=f.id, text=f.text.decode('latin-1'), origin=list(f.origin), depth=f.depth,
                         rule=report.rule(f, analysis), score=score, explained=explained,
                         variation=variation, variant_bits=vbits, covered=f.covered,
                         heat=report.position_heat(f), hotspots=report.hotspots(f),
                         citations=[dict(start=c['start'], end=c['end'], skip=c['skip'], trim=c['trim'],
                                         edits=[list(e) for e in c['edits']], token=c['token'])
                                    for c in f.citations]))
    depth = {}
    for f in analysis['families']:
        depth[f.depth] = depth.get(f.depth, 0) + 1
    return dict(
        ok=restored == data, size=len(data), bytes=len(blob), zlib9=len(zlib.compress(data, 9)),
        header=len(blob) - sum(s['bytes'] for s in streams), streams=streams, tokens=jt,
        phrase_refs=stats['phrase_references'], edited=stats['edited_phrases'],
        edits=sum(stats['operations'].values()), seconds=None,
        analysis=dict(coverage=dict(analysis['coverage']), grammar=analysis['grammar'],
                      families=fams, depth=depth, bits_per_byte=bpb),
        text=textmotifs.analyze_text(data),
    )


class Handler(BaseHTTPRequestHandler):
    server_version = 'LZWX-app/1'

    def _send(self, status, body, ctype='application/json'):
        payload = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', ctype + ('; charset=utf-8' if ctype.startswith('text') else ''))
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path in ('/', '/index.html'):
            return self._send(HTTPStatus.OK, (ROOT / 'web' / 'index.html').read_bytes(), 'text/html')
        if self.path == '/api/samples':
            return self._send(HTTPStatus.OK, samples())
        self._send(HTTPStatus.NOT_FOUND, dict(error='not found'))

    def do_POST(self):
        if self.path != '/api/compress':
            return self._send(HTTPStatus.NOT_FOUND, dict(error='not found'))
        try:
            length = int(self.headers.get('Content-Length', '0'))
            body = json.loads(self.rfile.read(length) or b'{}')
            if 'base64' in body:
                data = base64.b64decode(body['base64'])
            else:
                data = body.get('text', '').encode('utf-8')
            if not data:
                raise ValueError('empty input')
            if len(data) > MAX_INPUT:
                raise ValueError(f'input is {len(data):,} bytes; this Python encoder is limited to {MAX_INPUT:,} bytes here')
            algo = body.get('algo', 'lz77p')
            if algo not in ('lz77x', 'lz77p'):
                raise ValueError('algo must be lz77x or lz77p')
            budget = int(body.get('budget', 8))
            window = int(body.get('window', 16384))
            if algo == 'lz77x' and budget > 8:
                raise ValueError('LZ7X allows at most 8 edits per reference')
            if not 0 <= budget <= lz77x.MAX_EDITS or not 256 <= window <= 1 << 24:
                raise ValueError('budget or window out of range')
            import time
            started = time.perf_counter()
            result = compress_payload(data, algo, budget, window, bool(body.get('transpositions', True)))
            result['seconds'] = round(time.perf_counter() - started, 2)
            self._send(HTTPStatus.OK, result)
        except (ValueError, KeyError, json.JSONDecodeError) as error:
            self._send(HTTPStatus.BAD_REQUEST, dict(error=str(error)))

    def log_message(self, fmt, *args):
        sys.stderr.write('%s %s\n' % (self.address_string(), fmt % args))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    url = f'http://127.0.0.1:{args.port}/'
    print(f'LZW-X explorer at {url}  (Ctrl-C to stop)')
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
