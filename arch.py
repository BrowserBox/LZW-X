#!/usr/bin/env python3
"""
LZW-X: Edit-Distance Generalized LZW Compression

Usage:
    arch.py --mode=compress|decompress --algo=lzw|lzwx [options] <input> <output>

Algorithms:
    lzw   - Standard LZW compression
    lzwx  - LZW with edit-distance matching (LZW-X / LZW*)
    lz77x - Sliding-window LZ77 references with sparse patches
    lz77p - lz77x plus promoted phrases (reference outputs become citable phrases)
"""

import argparse
import os
import bisect
import struct
import sys
import time
import zlib

import fuzzy_lzw
import lz77x
import wire
from matching import prefix_scores, apply_patch
from typing import BinaryIO


# ==============================================================================
# Progress Indicator
# ==============================================================================

class Progress:
    """Simple progress indicator for terminal output."""

    def __init__(self, total: int, desc: str = "", enabled: bool = True, width: int = 40):
        self.total = total
        self.desc = desc
        self.enabled = enabled and sys.stderr.isatty()
        self.width = width
        self.current = 0
        self.start_time = time.time()
        self._last_update = 0

    def update(self, n: int = 1):
        """Update progress by n units."""
        self.current += n
        now = time.time()
        # Throttle updates to avoid excessive I/O
        if self.enabled and (now - self._last_update > 0.05 or self.current >= self.total):
            self._last_update = now
            self._draw()

    def set(self, pos: int):
        """Set absolute position."""
        self.current = pos
        self.update(0)

    def _draw(self):
        """Draw the progress bar."""
        pct = self.current / self.total if self.total > 0 else 1.0
        filled = int(self.width * pct)
        bar = "█" * filled + "░" * (self.width - filled)

        elapsed = time.time() - self.start_time
        if pct > 0 and pct < 1:
            eta = elapsed / pct - elapsed
            time_str = f"ETA {eta:.0f}s"
        else:
            time_str = f"{elapsed:.1f}s"

        line = f"\r{self.desc} [{bar}] {pct*100:5.1f}% {time_str}  "
        sys.stderr.write(line)
        sys.stderr.flush()

    def finish(self):
        """Complete the progress bar."""
        if self.enabled:
            self.current = self.total
            self._draw()
            sys.stderr.write("\n")
            sys.stderr.flush()


# ==============================================================================
# Arithmetic Coding
# ==============================================================================

class BitWriter:
    def __init__(self):
        self.buffer = bytearray()
        self.current_byte = 0
        self.bit_count = 0

    def write_bit(self, bit):
        self.current_byte = (self.current_byte << 1) | bit
        self.bit_count += 1
        if self.bit_count == 8:
            self.buffer.append(self.current_byte)
            self.current_byte = 0
            self.bit_count = 0

    def get_bytes(self):
        if self.bit_count > 0:
            self.buffer.append(self.current_byte << (8 - self.bit_count))
        return bytes(self.buffer)


class BitReader:
    def __init__(self, data):
        self.data = data
        self.idx = 0
        self.current_byte = 0
        self.bits_left = 0

    def read_bit(self):
        if self.bits_left == 0:
            if self.idx >= len(self.data):
                return 0  # End of stream padding
            self.current_byte = self.data[self.idx]
            self.idx += 1
            self.bits_left = 8
        
        bit = (self.current_byte >> (self.bits_left - 1)) & 1
        self.bits_left -= 1
        return bit


def arithmetic_encode(symbols: list[int], frequencies=None) -> tuple[bytes, dict[int, int]]:
    """Encode symbols using Arithmetic coding. Returns (encoded_bytes, freq_table)."""
    if not symbols:
        return b'', {}

    # Optional normalized model is shared with version-4 serialization.
    if frequencies is None:
        freq_table = {}
        for symbol in symbols:
            freq_table[symbol] = freq_table.get(symbol, 0) + 1
    else:
        freq_table = frequencies
    freq_table = wire.normalize(freq_table)

    # Build cumulative probability ranges
    # We sort symbols to ensure encoder and decoder agree on order
    sorted_syms = sorted(freq_table.keys())
    cum_freq = {}
    total = 0
    for sym in sorted_syms:
        low = total
        total += freq_table[sym]
        cum_freq[sym] = (low, total)
    
    # Constants for 32-bit precision
    MAX_VAL = 0xFFFFFFFF
    ONE_QUARTER = (MAX_VAL + 1) // 4
    HALF = ONE_QUARTER * 2
    THREE_QUARTERS = ONE_QUARTER * 3

    low = 0
    high = MAX_VAL
    pending_bits = 0
    writer = BitWriter()

    for sym in symbols:
        range_val = high - low + 1
        sym_low, sym_high = cum_freq[sym]
        
        # Refine range
        high = low + (range_val * sym_high) // total - 1
        low = low + (range_val * sym_low) // total
        
        # Renormalize
        while True:
            if high < HALF:
                writer.write_bit(0)
                for _ in range(pending_bits):
                    writer.write_bit(1)
                pending_bits = 0
                low = low * 2
                high = high * 2 + 1
            elif low >= HALF:
                writer.write_bit(1)
                for _ in range(pending_bits):
                    writer.write_bit(0)
                pending_bits = 0
                low = (low - HALF) * 2
                high = (high - HALF) * 2 + 1
            elif low >= ONE_QUARTER and high < THREE_QUARTERS:
                pending_bits += 1
                low = (low - ONE_QUARTER) * 2
                high = (high - ONE_QUARTER) * 2 + 1
            else:
                break
                
    # Flush pending bits
    pending_bits += 1
    if low < ONE_QUARTER:
        writer.write_bit(0)
        for _ in range(pending_bits):
            writer.write_bit(1)
    else:
        writer.write_bit(1)
        for _ in range(pending_bits):
            writer.write_bit(0)

    return writer.get_bytes(), freq_table


def arithmetic_decode(data: bytes, freq_table: dict[int, int], num_symbols: int) -> list[int]:
    """Decode Arithmetic-encoded bytes back to symbols."""
    if not freq_table or num_symbols == 0:
        return []

    # Reconstruct cumulative frequencies
    sorted_syms = sorted(freq_table.keys())
    cum_freq_map = {} # sym -> (low, high)
    idx_to_sym = []   # fast lookup for binary search
    cum_freq_list = [] # [cumulative_count_at_idx]
    
    total = 0
    for sym in sorted_syms:
        idx_to_sym.append(sym)
        cum_freq_list.append(total)
        low = total
        total += freq_table[sym]
        cum_freq_map[sym] = (low, total)
    cum_freq_list.append(total) # Total at the end

    # Constants
    MAX_VAL = 0xFFFFFFFF
    ONE_QUARTER = (MAX_VAL + 1) // 4
    HALF = ONE_QUARTER * 2
    THREE_QUARTERS = ONE_QUARTER * 3

    low = 0
    high = MAX_VAL
    value = 0
    
    reader = BitReader(data)
    
    # Initialize value buffer
    for _ in range(32):
        value = (value << 1) | reader.read_bit()

    decoded = []
    
    for _ in range(num_symbols):
        range_val = high - low + 1
        
        # Find symbol where: cum_freq[s] <= ((value - low + 1) * total - 1) / range < cum_freq[s+1]
        
        # Let's use the property:
        # count = floor( ( (value - low + 1) * total - 1 ) / range )
        count = ((value - low + 1) * total - 1) // range_val
        
        # bisect_right returns index where count could be inserted while maintaining order.
        # cum_freq_list is [0, freq1, freq1+freq2, ...]
        # We want index i such that cum_freq_list[i] <= count
        # bisect_right gives first element > count. So index-1 is what we want.
        
        idx = bisect.bisect_right(cum_freq_list, count) - 1
        # Clamp just in case of precision edge cases
        idx = min(max(idx, 0), len(idx_to_sym) - 1)
        
        sym = idx_to_sym[idx]
        decoded.append(sym)
        
        sym_low, sym_high = cum_freq_map[sym]
        
        # Narrow range
        high = low + (range_val * sym_high) // total - 1
        low = low + (range_val * sym_low) // total
        
        # Renormalize
        while True:
            if high < HALF:
                # Do nothing, just shift
                pass
            elif low >= HALF:
                value -= HALF
                low -= HALF
                high -= HALF
            elif low >= ONE_QUARTER and high < THREE_QUARTERS:
                value -= ONE_QUARTER
                low -= ONE_QUARTER
                high -= ONE_QUARTER
            else:
                break
            
            low = low * 2
            high = high * 2 + 1
            value = (value << 1) | reader.read_bit()

    return decoded


# ==============================================================================
# Edit Distance & Alignment (for LZWX)
# ==============================================================================

# Edit operation types
OP_MATCH = 0
OP_SUB = 1      # substitute
OP_INS = 2      # insert
OP_DEL = 3      # delete
OP_TRANS = 4    # transpose

MAX_EDIT_DIST = 2  # Maximum edit distance for approximate matching


def edit_distance_with_alignment(s: bytes, t: bytes, max_dist: int,
                                 use_transposition: bool = True) -> tuple:
    """Compatibility helper returning (distance, script, matched_length).

    The compressor uses all feasible prefix endpoints, not just this minimum.
    """
    results = prefix_scores(s, t, max_dist, use_transposition, traceback=True)
    if not results:
        return float('inf'), [], 0
    distance, length, script = min(results, key=lambda item: (item[0], -item[1]))
    return distance, script, length


def apply_edits(s: bytes, edits: list[tuple]) -> bytes:
    return apply_patch(s, edits)


# ==============================================================================
# LZW Compression (Standard)
# ==============================================================================

def lzw_compress(data: bytes, max_dict_size: int = 65536, progress: Progress | None = None) -> list[int]:
    """Standard LZW compression."""
    if not data:
        return []

    # Initialize dictionary with single bytes
    dict_size = 256
    dictionary = {bytes([i]): i for i in range(256)}

    codes = []
    current = bytes([data[0]])

    for i, byte in enumerate(data[1:]):
        candidate = current + bytes([byte])
        if candidate in dictionary:
            current = candidate
        else:
            codes.append(dictionary[current])
            if dict_size < max_dict_size:
                dictionary[candidate] = dict_size
                dict_size += 1
            current = bytes([byte])

        if progress and i % 10000 == 0:
            progress.set(i + 1)

    if current:
        codes.append(dictionary[current])

    if progress:
        progress.finish()

    return codes


def lzw_decompress(codes: list[int], max_dict_size: int = 65536, progress: Progress | None = None) -> bytes:
    """Standard LZW decompression."""
    if not codes:
        return b''

    # Initialize dictionary with single bytes
    dict_size = 256
    dictionary = {i: bytes([i]) for i in range(256)}

    result = bytearray()
    current = dictionary[codes[0]]
    result.extend(current)

    for i, code in enumerate(codes[1:]):
        if code in dictionary:
            entry = dictionary[code]
        elif code == dict_size:
            entry = current + bytes([current[0]])
        else:
            raise ValueError(f"Invalid LZW code: {code}")

        result.extend(entry)
        
        if dict_size < max_dict_size:
            dictionary[dict_size] = current + bytes([entry[0]])
            dict_size += 1
            
        current = entry

        if progress and i % 10000 == 0:
            progress.set(i + 1)

    if progress:
        progress.finish()

    return bytes(result)


# ==============================================================================
# LZWX Compression (Edit-Distance Generalized)
# ==============================================================================

def encode_edits(edits: list[tuple]) -> list[int]:
    """Encode edit script as a list of integers for serialization."""
    if not edits:
        return [0]  # No edits marker

    encoded = [len(edits)]
    for op, pos, char in edits:
        encoded.extend([op, pos, char])
    return encoded


def decode_edits(encoded: list[int], idx: int) -> tuple[list[tuple], int]:
    """Decode edit script from integer list. Returns (edits, new_idx)."""
    count = encoded[idx]
    idx += 1
    edits = []
    for _ in range(count):
        op = encoded[idx]
        pos = encoded[idx + 1]
        char = encoded[idx + 2]
        edits.append((op, pos, char))
        idx += 3
    return edits, idx


def lzwx_compress(data: bytes, max_dist: int = MAX_EDIT_DIST, max_dict_size: int = 65536,
                  use_transposition: bool = False, use_substitution: bool = True,
                  progress: Progress | None = None, stats=None,
                  candidate_limit: int = 16) -> list[int]:
    return fuzzy_lzw.compress(data, max_dist, max_dict_size, use_transposition,
                              use_substitution, progress, stats, candidate_limit)


def lzwx_decompress(encoded: list[int], max_dict_size: int = 65536, progress: Progress | None = None) -> bytes:
    """LZWX decompression."""
    if not encoded:
        return b''

    # Initialize dictionary with single bytes
    dict_size = 256
    dictionary = {i: bytes([i]) for i in range(256)}
    # Also track entries to match compressor's "if new_entry not in dictionary" check
    entries_set = {bytes([i]) for i in range(256)}

    result = bytearray()
    idx = 0
    prev = b''
    encoded_len = len(encoded)

    while idx < encoded_len:
        if progress:
            progress.set(idx)

        code = encoded[idx]
        idx += 1

        edits, idx = decode_edits(encoded, idx)

        # Get base string
        if code in dictionary:
            entry = dictionary[code]
        elif code == dict_size:
            # Special case: code not yet in dictionary (LZW codeword-not-yet-defined case)
            entry = prev + bytes([prev[0]])
        else:
            raise ValueError(f"Invalid LZWX code: {code}")

        # Apply edits
        if edits:
            actual = apply_edits(entry, edits)
        else:
            actual = entry

        result.extend(actual)

        # Grow dictionary (match compressor logic exactly)
        if prev and idx < encoded_len:
            new_entry = prev + bytes([actual[0]])
            if new_entry not in entries_set:
                if dict_size < max_dict_size:
                    dictionary[dict_size] = new_entry
                    entries_set.add(new_entry)
                    dict_size += 1

        prev = actual

    if progress:
        progress.finish()

    return bytes(result)


# ==============================================================================
# File Format
# ==============================================================================

MAGIC_LZW = b'LZW\x00'
MAGIC_LZWX = b'LZWX'
MAGIC_LZ77X = b'LZ7X'
MAGIC_LZ77P = b'LZ7P'  # LZ77-X plus promoted phrases; edit budget up to lz77x.MAX_EDITS
VERSION = 4  # Compact typed streams, bounded models, and checksum


def separate_lzwx_streams(mixed: list[int]) -> tuple[list[int], list[int]]:
    """Split interleaved LZWX stream into [Codes] and [Edits]."""
    codes_stream = []
    edits_stream = []
    i = 0
    n = len(mixed)
    while i < n:
        # Code
        codes_stream.append(mixed[i])
        i += 1
        
        # Count
        if i >= n: break
        count = mixed[i]
        edits_stream.append(count)
        i += 1
        
        # Edit Tuples
        for _ in range(count):
            edits_stream.append(mixed[i]); i+=1 # Op
            edits_stream.append(mixed[i]); i+=1 # Pos
            edits_stream.append(mixed[i]); i+=1 # Char
            
    return codes_stream, edits_stream


def restore_lzwx_streams(codes_stream: list[int], edits_stream: list[int]) -> list[int]:
    """Merge [Codes] and [Edits] back into interleaved stream."""
    mixed = []
    e_idx = 0
    e_len = len(edits_stream)
    
    for code in codes_stream:
        mixed.append(code)
        
        if e_idx < e_len:
            count = edits_stream[e_idx]
            mixed.append(count)
            e_idx += 1
            
            for _ in range(count):
                mixed.append(edits_stream[e_idx]); e_idx+=1
                mixed.append(edits_stream[e_idx]); e_idx+=1
                mixed.append(edits_stream[e_idx]); e_idx+=1
                
    return mixed


def write_compressed(f: BinaryIO, algo: str, data: bytes, max_dict_size: int = 65536,
                     use_transposition: bool = False, use_substitution: bool = True,
                     show_progress: bool = False, max_dist: int = MAX_EDIT_DIST,
                     stats=None, candidate_limit: int = 16):
    if not 256 <= max_dict_size <= 1 << 24:
        raise ValueError('Dictionary/window size must be between 256 and 16777216')
    if not 0 <= max_dist <= lz77x.MAX_EDITS or candidate_limit < 1:
        raise ValueError('Invalid edit budget or candidate limit')
    if algo in ('lzwx',) and max_dist > 8:
        raise ValueError('LZW-X supports at most eight edits per phrase')
    progress = Progress(len(data), desc=f'Compressing ({algo.upper()})', enabled=show_progress) if show_progress else None
    if algo == 'lzw':
        codes = lzw_compress(data, max_dict_size, progress)
        magic, streams = MAGIC_LZW, [codes]
        if stats is not None:
            stats.update(phrases=len(codes), edited_phrases=0, edited_bytes=0)
    elif algo == 'lzwx':
        mixed = lzwx_compress(data, max_dist, max_dict_size, use_transposition,
                             use_substitution, progress, stats, candidate_limit)
        magic, streams = MAGIC_LZWX, wire.lzwx_streams(mixed)
    elif algo in ('lz77x', 'lz77p'):
        promote = algo == 'lz77p'
        if not promote and max_dist > 8:
            raise ValueError('LZ7X supports at most eight edits per reference; use lz77p')
        tokens = lz77x.compress(data, max_dist=max_dist, window=max_dict_size,
                              use_transposition=use_transposition,
                              use_substitution=use_substitution, stats=stats,
                              candidate_limit=candidate_limit, progress=progress,
                              promote=promote)
        magic = MAGIC_LZ77P if promote else MAGIC_LZ77X
        streams = wire.lz77_streams(tokens, promote)
        if stats is not None:
            stats['_tokens'] = tokens   # for --report; removed before JSON output
    else:
        raise ValueError(f'Unknown algorithm: {algo}')
    wire.write(f, magic, data, max_dict_size, streams, arithmetic_encode, stats)


def read_compressed(f: BinaryIO, show_progress: bool = False) -> tuple[str, bytes]:
    start = f.tell()
    magic = wire.read_exact(f, 4)
    version = wire.read_exact(f, 1)[0]
    if version == 3 and magic in (MAGIC_LZW, MAGIC_LZWX):
        f.seek(start)
        return _read_legacy(f, show_progress)
    if version != VERSION:
        raise ValueError(f'Unsupported version: {version}')
    variants = {MAGIC_LZW: ('lzw', 1), MAGIC_LZWX: ('lzwx', 5), MAGIC_LZ77X: ('lz77x', 9),
                MAGIC_LZ77P: ('lz77p', 12)}
    if magic not in variants:
        raise ValueError(f'Invalid file magic: {magic}')
    algo, count = variants[magic]
    dictionary_size, original_size, checksum, streams = wire.read(f, count, arithmetic_decode)
    if algo == 'lzw':
        data = lzw_decompress(streams[0], dictionary_size)
    elif algo == 'lzwx':
        data = lzwx_decompress(wire.lzwx_restore(streams), dictionary_size)
    elif algo == 'lz77x':
        data = lz77x.decompress(wire.lz77_restore(streams), original_size)
    else:
        tokens = wire.lz77_restore(streams, promote=True, edit_limit=lz77x.MAX_EDITS)
        data = lz77x.decompress(tokens, original_size, promote=True)
    if len(data) != original_size or zlib.crc32(data) != checksum:
        raise ValueError('Decompressed size or checksum mismatch')
    return algo, data


def _read_legacy(f: BinaryIO, show_progress: bool = False) -> tuple[str, bytes]:
    """Read and decompress file. Returns (algo, decompressed_data)."""
    magic = f.read(4)
    if magic == MAGIC_LZW:
        algo = 'lzw'
    elif magic == MAGIC_LZWX:
        algo = 'lzwx'
    else:
        raise ValueError(f"Invalid file magic: {magic}")

    version = struct.unpack('<B', f.read(1))[0]
    if version != 3:
        raise ValueError(f'Unsupported legacy version: {version}')
    max_dict_size = struct.unpack('<I', f.read(4))[0]

    original_size = struct.unpack('<Q', f.read(8))[0]
    _ = struct.unpack('<Q', f.read(8))[0] # Total symbols (ignore)
    stream_count = struct.unpack('<B', f.read(1))[0]

    # Helper to read a stream
    def read_stream():
        num_symbols = struct.unpack('<Q', f.read(8))[0]
        freq_count = struct.unpack('<I', f.read(4))[0]
        freq_table = {}
        for _ in range(freq_count):
            sym = struct.unpack('<I', f.read(4))[0]
            freq = struct.unpack('<I', f.read(4))[0]
            freq_table[sym] = freq
        
        encoded_size = struct.unpack('<Q', f.read(8))[0]
        encoded = f.read(encoded_size)
        
        return arithmetic_decode(encoded, freq_table, num_symbols)

    if algo == 'lzw':
        if stream_count != 1: raise ValueError("LZW must have 1 stream")
        codes = read_stream()
    else:
        if stream_count != 2: raise ValueError("LZW-X must have 2 streams")
        codes_stream = read_stream()
        edits_stream = read_stream()
        codes = restore_lzwx_streams(codes_stream, edits_stream)

    # LZW/LZWX decode
    progress = Progress(len(codes), desc=f"Decompressing ({algo.upper()})", enabled=show_progress) if show_progress else None

    if algo == 'lzw':
        data = lzw_decompress(codes, max_dict_size=max_dict_size, progress=progress)
    else:
        data = lzwx_decompress(codes, max_dict_size=max_dict_size, progress=progress)

    if len(data) != original_size:
        raise ValueError('Decompressed size mismatch')
    return algo, data



# ==============================================================================
# CLI
# ==============================================================================

def main():
    parser = argparse.ArgumentParser(
        description='LZW-X Compression Tool',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__
    )
    parser.add_argument('--mode', '-m', required=True, choices=['compress', 'decompress'],
                        help='Operation mode')
    parser.add_argument('--algo', '-a', choices=['lzw', 'lzwx', 'lz77x', 'lz77p'], default='lzwx',
                        help='Algorithm (default: lzwx)')
    parser.add_argument('input', help='Input file (use - for stdin)')
    parser.add_argument('output', help='Output file (use - for stdout)')
    parser.add_argument('--verbose', '-v', action='store_true',
                        help='Print compression statistics')
    parser.add_argument('--progress', '-p', action='store_true',
                        help='Show progress bar')
    parser.add_argument('--dict-size', '-d', type=int, default=65536,
                        help='Maximum dictionary size (default: 65536)')
    parser.add_argument('--use-transposition', action='store_true',
                        help='Enable adjacent transposition edits (optimal string alignment)')
    parser.add_argument('--use-substitution', action='store_true', default=True,
                        help='Enable substitutions (default)')
    parser.add_argument('--no-substitution', action='store_false', dest='use_substitution',
                        help='Disable substitution edits')
    parser.add_argument('--max-dist', type=int, default=2,
                        help='Maximum edits per reference; 0 is the exact-only control')
    parser.add_argument('--candidates', type=int, default=16,
                        help='Maximum candidate references per position')
    parser.add_argument('--stats-json', help='Write compression measurements as JSON')
    parser.add_argument('--report', help='Write a structure report (.html or .md) of repeat families, '
                        'variants and composition found while compressing (lz77x/lz77p only)')

    args = parser.parse_args()

    # Open input
    if args.input == '-':
        in_data = sys.stdin.buffer.read()
    else:
        with open(args.input, 'rb') as f:
            in_data = f.read()

    if args.mode == 'compress':
        # Compress
        import io
        buf = io.BytesIO()
        stats = {}
        started = time.perf_counter()
        write_compressed(buf, args.algo, in_data, max_dict_size=args.dict_size, 
                         use_transposition=args.use_transposition,
                         use_substitution=args.use_substitution,
                         show_progress=args.progress, max_dist=args.max_dist,
                         candidate_limit=args.candidates, stats=stats)
        out_data = buf.getvalue()
        tokens = stats.pop('_tokens', None)
        stats.update(algorithm=args.algo, original_bytes=len(in_data),
                     compressed_bytes=len(out_data), seconds=time.perf_counter() - started)
        if args.report:
            if tokens is None:
                parser.error('--report needs --algo lz77x or lz77p')
            import report
            analysis = report.analyze(in_data, tokens, promote=args.algo == 'lz77p')
            title = f'Structure of {os.path.basename(args.input)}'
            if args.report.endswith('.html'):
                text = report.html_report(analysis, title)
            else:
                import textmotifs
                text = report.markdown(analysis, title) + '\n' + textmotifs.markdown(textmotifs.analyze_text(in_data))
            with open(args.report, 'w', encoding='utf-8') as report_file:
                report_file.write(text)
        if args.stats_json:
            import json
            with open(args.stats_json, 'w') as stats_file:
                json.dump(stats, stats_file, indent=2)

        if args.verbose:
            ratio = len(out_data) / len(in_data) * 100 if in_data else 0
            print(f"Algorithm: {args.algo.upper()}", file=sys.stderr)
            print(f"Original:  {len(in_data)} bytes", file=sys.stderr)
            print(f"Compressed: {len(out_data)} bytes", file=sys.stderr)
            print(f"Ratio: {ratio:.2f}%", file=sys.stderr)
    else:
        # Decompress
        import io
        buf = io.BytesIO(in_data)
        algo, out_data = read_compressed(buf, show_progress=args.progress)

        if args.verbose:
            print(f"Algorithm: {algo.upper()}", file=sys.stderr)
            print(f"Compressed: {len(in_data)} bytes", file=sys.stderr)
            print(f"Decompressed: {len(out_data)} bytes", file=sys.stderr)

    # Write output
    if args.output == '-':
        sys.stdout.buffer.write(out_data)
    else:
        with open(args.output, 'wb') as f:
            f.write(out_data)


if __name__ == '__main__':
    main()
