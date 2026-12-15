"""Adaptive binary range coder with bit-tree symbol models (no transmitted tables).

Two stream codings are built on it:

* ``encode_small`` / ``decode_small``: symbols below 2**bits coded by one adaptive
  bit-tree, i.e. a fully adaptive model over the alphabet (bytes: 255 nodes).
* ``encode_wide`` / ``decode_wide``: any non-negative integer. The bit length is
  coded by an adaptive bit-tree (64 buckets), the next three mantissa bits by a
  per-bucket adaptive bit-tree, and remaining low bits directly. Small values
  (below 16) are therefore fully modelled; large ones pay about
  log2(value) - 3 raw bits plus an adaptive bucket cost.

The coder is the LZMA-style carry-propagating range coder: 32-bit range, 12-bit
probabilities, adaptation shift 4 (fast, suited to short streams).
"""

PROB_BITS = 12
PROB_INIT = 1 << (PROB_BITS - 1)
SHIFT = 4
TOP = 1 << 24


class Encoder:
    def __init__(self):
        self.low = 0
        self.range = 0xFFFFFFFF
        self.cache = 0
        self.cache_size = 1
        self.out = bytearray()

    def _shift_low(self):
        if self.low < 0xFF000000 or self.low >= 1 << 32:
            carry = self.low >> 32
            temp = self.cache
            while True:
                self.out.append((temp + carry) & 0xFF)
                temp = 0xFF
                self.cache_size -= 1
                if self.cache_size == 0:
                    break
            self.cache = (self.low >> 24) & 0xFF
        self.cache_size += 1
        self.low = (self.low & 0x00FFFFFF) << 8

    def bit(self, probs, index, value):
        p = probs[index]
        bound = (self.range >> PROB_BITS) * p
        if value == 0:
            self.range = bound
            probs[index] = p + (((1 << PROB_BITS) - p) >> SHIFT)
        else:
            self.low += bound
            self.range -= bound
            probs[index] = p - (p >> SHIFT)
        while self.range < TOP:
            self.range = (self.range << 8) & 0xFFFFFFFF
            self._shift_low()

    def direct(self, value, bits):
        for shift in range(bits - 1, -1, -1):
            self.range >>= 1
            if (value >> shift) & 1:
                self.low += self.range
            while self.range < TOP:
                self.range = (self.range << 8) & 0xFFFFFFFF
                self._shift_low()

    def finish(self):
        for _ in range(5):
            self._shift_low()
        return bytes(self.out)


class Decoder:
    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.range = 0xFFFFFFFF
        self.code = 0
        for _ in range(5):
            self.code = ((self.code << 8) | self._byte()) & 0xFFFFFFFF

    def _byte(self):
        if self.pos < len(self.data):
            value = self.data[self.pos]
            self.pos += 1
            return value
        self.pos += 1
        if self.pos > len(self.data) + 8:
            raise ValueError('Adaptive stream truncated')
        return 0

    def bit(self, probs, index):
        p = probs[index]
        bound = (self.range >> PROB_BITS) * p
        if self.code < bound:
            self.range = bound
            probs[index] = p + (((1 << PROB_BITS) - p) >> SHIFT)
            value = 0
        else:
            self.code -= bound
            self.range -= bound
            probs[index] = p - (p >> SHIFT)
            value = 1
        while self.range < TOP:
            self.range = (self.range << 8) & 0xFFFFFFFF
            self.code = ((self.code << 8) | self._byte()) & 0xFFFFFFFF
        return value

    def direct(self, bits):
        value = 0
        for _ in range(bits):
            self.range >>= 1
            if self.code >= self.range:
                self.code -= self.range
                value = (value << 1) | 1
            else:
                value <<= 1
            while self.range < TOP:
                self.range = (self.range << 8) & 0xFFFFFFFF
                self.code = ((self.code << 8) | self._byte()) & 0xFFFFFFFF
        return value


def _tree(bits):
    return [PROB_INIT] * (1 << bits)


def _encode_tree(enc, probs, bits, value):
    node = 1
    for shift in range(bits - 1, -1, -1):
        b = (value >> shift) & 1
        enc.bit(probs, node, b)
        node = (node << 1) | b


def _decode_tree(dec, probs, bits):
    node = 1
    for _ in range(bits):
        node = (node << 1) | dec.bit(probs, node)
    return node - (1 << bits)


def encode_small(symbols, bits):
    enc, probs = Encoder(), _tree(bits)
    for s in symbols:
        _encode_tree(enc, probs, bits, s)
    return enc.finish()


def decode_small(data, count, bits):
    dec, probs = Decoder(data), _tree(bits)
    return [_decode_tree(dec, probs, bits) for _ in range(count)]


MANTISSA = 3


def _encode_wide_value(enc, buckets, mantissas, value):
    length = value.bit_length()           # 0 for value 0
    _encode_tree(enc, buckets, 6, length)
    if length <= 1:
        return
    low_bits = length - 1                 # bits below the leading one
    if low_bits <= MANTISSA:
        _encode_tree(enc, mantissas[length], low_bits, value & ((1 << low_bits) - 1))
    else:
        rest = low_bits - MANTISSA
        _encode_tree(enc, mantissas[length], MANTISSA, (value >> rest) & ((1 << MANTISSA) - 1))
        enc.direct(value & ((1 << rest) - 1), rest)


def _decode_wide_value(dec, buckets, mantissas):
    length = _decode_tree(dec, buckets, 6)
    if length == 0:
        return 0
    if length == 1:
        return 1
    low_bits = length - 1
    if low_bits <= MANTISSA:
        return (1 << low_bits) | _decode_tree(dec, mantissas[length], low_bits)
    rest = low_bits - MANTISSA
    top = _decode_tree(dec, mantissas[length], MANTISSA)
    return (1 << low_bits) | (top << rest) | dec.direct(rest)


def encode_wide(symbols):
    enc = Encoder()
    buckets, mantissas = _tree(6), [_tree(MANTISSA) for _ in range(64)]
    for s in symbols:
        if s < 0 or s.bit_length() >= 64:
            raise ValueError('Symbol out of range for wide coding')
        _encode_wide_value(enc, buckets, mantissas, s)
    return enc.finish()


def decode_wide(data, count):
    dec = Decoder(data)
    buckets, mantissas = _tree(6), [_tree(MANTISSA) for _ in range(64)]
    return [_decode_wide_value(dec, buckets, mantissas) for _ in range(count)]


def cost_small(symbols, bits):
    """Ideal adaptive code length in bits (for parser price estimates)."""
    import math
    probs = _tree(bits)
    total = 0.0
    for s in symbols:
        node = 1
        for shift in range(bits - 1, -1, -1):
            b = (s >> shift) & 1
            p = probs[node] / (1 << PROB_BITS)
            total -= math.log2(p if b == 0 else 1 - p)
            probs[node] = probs[node] + (((1 << PROB_BITS) - probs[node]) >> SHIFT) if b == 0 else probs[node] - (probs[node] >> SHIFT)
            node = (node << 1) | b
    return total
