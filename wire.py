"""Version-4 framing: compact static models and typed edit contexts."""
import io
import struct
import zlib
from collections import Counter
import adaptive
from matching import SUB, INS


def varint(value):
    if value < 0:
        raise ValueError('Negative unsigned integer')
    result = bytearray()
    while value >= 128:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


def read_exact(f, count):
    value = f.read(count)
    if len(value) != count:
        raise ValueError('Truncated compressed file')
    return value


def read_varint(f):
    value = 0
    for shift in range(0, 70, 7):
        byte = read_exact(f, 1)[0]
        value |= (byte & 127) << shift
        if not byte & 128:
            if shift and byte == 0:
                raise ValueError('Noncanonical integer')
            return value
    raise ValueError('Integer too large')


def normalize(frequencies, limit=1 << 20):
    total = sum(frequencies.values())
    if total <= limit:
        return frequencies
    if len(frequencies) >= limit:
        raise ValueError('Too many arithmetic symbols')
    scale = limit - len(frequencies)
    return {symbol: max(1, frequency * scale // total) for symbol, frequency in frequencies.items()}


def pack_bits(symbols, width):
    output = bytearray()
    accumulator = bits = 0
    for symbol in symbols:
        accumulator = (accumulator << width) | symbol
        bits += width
        while bits >= 8:
            bits -= 8
            output.append((accumulator >> bits) & 255)
        accumulator &= (1 << bits) - 1
    if bits:
        output.append(accumulator << (8 - bits))
    return bytes(output)


def unpack_bits(payload, count, width):
    if not 1 <= width <= 64:
        raise ValueError('Invalid packed symbol width')
    raw = read_exact(payload, (count * width + 7) // 8)
    accumulator = bits = at = 0
    output = []
    for _ in range(count):
        while bits < width:
            accumulator = (accumulator << 8) | raw[at]
            at += 1
            bits += 8
        bits -= width
        output.append(accumulator >> bits)
        accumulator &= (1 << bits) - 1
    if accumulator:
        raise ValueError('Nonzero packed padding')
    return output


def pack_stream(symbols, arithmetic_encode):
    """Choose the smallest complete representation, including model overhead."""
    count = len(symbols)
    raw = b''.join(varint(s) for s in symbols)
    if not count:
        mode, payload, model_size = 0, b'', 0
    elif len(set(symbols)) == 1:
        mode, payload, model_size = 0, varint(symbols[0]), 0
    else:
        frequencies = normalize(dict(Counter(symbols)))
        model = bytearray(varint(len(frequencies)))
        previous = 0
        for symbol in sorted(frequencies):
            model.extend(varint(symbol - previous))
            model.extend(varint(frequencies[symbol]))
            previous = symbol
        coded, _ = arithmetic_encode(symbols, frequencies)
        if len(model) + len(coded) < len(raw):
            mode, payload, model_size = 2, bytes(model) + coded, len(model)
        else:
            mode, payload, model_size = 1, raw, 0
    if count:
        width = max(1, max(symbols).bit_length())
        packed = varint(width) + pack_bits(symbols, width)
        if len(packed) < len(payload):
            mode, payload, model_size = 3, packed, 0
        # Adaptive codings transmit no model: mode 4 is a full adaptive tree over a
        # small alphabet, mode 5 a bit-length/mantissa decomposition for any range.
        if width <= 8:
            small = bytes([width]) + adaptive.encode_small(symbols, width)
            if len(small) < len(payload):
                mode, payload, model_size = 4, small, 0
        wide = adaptive.encode_wide(symbols)
        if len(wide) < len(payload):
            mode, payload, model_size = 5, wide, 0
    prefix = varint(count) + bytes([mode]) + varint(len(payload))
    return prefix + payload, dict(symbols=count, mode=mode, model_bytes=model_size,
                                 payload_bytes=len(payload) - model_size,
                                 framing_bytes=len(prefix))


def unpack_stream(f, arithmetic_decode, symbol_limit):
    count = read_varint(f)
    if count > symbol_limit:
        raise ValueError('Stream symbol count exceeds output bound')
    mode = read_exact(f, 1)[0]
    payload = io.BytesIO(read_exact(f, read_varint(f)))
    if mode == 0:
        result = [read_varint(payload)] * count if count else []
    elif mode == 1:
        result = [read_varint(payload) for _ in range(count)]
    elif mode == 2:
        distinct = read_varint(payload)
        if not 1 <= distinct <= count:
            raise ValueError('Invalid model size')
        frequencies, symbol = {}, 0
        for i in range(distinct):
            delta = read_varint(payload)
            if i and delta == 0:
                raise ValueError('Duplicate model symbol')
            symbol += delta
            frequency = read_varint(payload)
            if not frequency:
                raise ValueError('Zero arithmetic frequency')
            frequencies[symbol] = frequency
        if sum(frequencies.values()) > 1 << 20:
            raise ValueError('Arithmetic model exceeds precision bound')
        coded = payload.read()
        if not coded:
            raise ValueError('Missing arithmetic payload')
        result = arithmetic_decode(coded, frequencies, count)
    elif mode == 3:
        result = unpack_bits(payload, count, read_varint(payload))
    elif mode == 4:
        width = read_exact(payload, 1)[0]
        if not 1 <= width <= 8:
            raise ValueError('Invalid adaptive alphabet width')
        result = adaptive.decode_small(payload.read(), count, width)
    elif mode == 5:
        result = adaptive.decode_wide(payload.read(), count)
    else:
        raise ValueError('Unknown stream encoding')
    if mode < 4 and payload.read(1):
        raise ValueError('Trailing stream data')
    return result


def edit_streams(scripts):
    counts, operations, gaps, characters = [], [], [], []
    for script in scripts:
        counts.append(len(script))
        previous = 0
        for op, position, character in script:
            operations.append(op)
            gaps.append(position - previous)
            if op in (SUB, INS):
                characters.append(character)
            previous = position
    return [counts, operations, gaps, characters]


def scripts_from_streams(streams, limit=8):
    counts, operations, gaps, characters = streams
    operations, gaps, characters = map(iter, (operations, gaps, characters))
    scripts = []
    try:
        for count in counts:
            if count > limit:
                raise ValueError('Edit budget exceeded')
            position, script = 0, []
            for _ in range(count):
                op = next(operations)
                if not 1 <= op <= 4:
                    raise ValueError('Invalid edit operation')
                position += next(gaps)
                character = next(characters) if op in (SUB, INS) else 0
                if character > 255:
                    raise ValueError('Invalid edit byte')
                script.append((op, position, character))
            scripts.append(script)
    except StopIteration as error:
        raise ValueError('Truncated edit streams') from error
    for iterator in (operations, gaps, characters):
        if next(iterator, None) is not None:
            raise ValueError('Trailing edit symbols')
    return scripts


def lzwx_streams(mixed):
    codes, scripts, at = [], [], 0
    while at < len(mixed):
        codes.append(mixed[at])
        count = mixed[at + 1]
        at += 2
        scripts.append([tuple(mixed[i:i + 3]) for i in range(at, at + 3 * count, 3)])
        at += 3 * count
    return [codes] + edit_streams(scripts)


def lzwx_restore(streams):
    codes, *edits = streams
    scripts = scripts_from_streams(edits)
    if len(codes) != len(scripts):
        raise ValueError('Code/edit count mismatch')
    mixed = []
    for code, script in zip(codes, scripts):
        mixed.extend((code, len(script)))
        for edit in script:
            mixed.extend(edit)
    return mixed


def lz77_streams(tokens, promote=False):
    """LZ7X: 9 streams. LZ7P (promote): 12 streams, adding phrase ages, skips and
    trims for kind-2 tokens; kind-1 tokens keep using the distance/length streams."""
    kinds, run_lengths, literals, distances, lengths, scripts = [], [], [], [], [], []
    ages, skips, trims = [], [], []
    for token in tokens:
        kinds.append(token[0])
        if token[0] == 0:
            run_lengths.append(len(token[1]))
            literals.extend(token[1])
        elif token[0] == 1:
            distances.append(token[1])
            lengths.append(token[2])
            scripts.append(token[3])
        elif token[0] == 2 and promote:
            ages.append(token[1])
            skips.append(token[2])
            trims.append(token[3])
            scripts.append(token[4])
        else:
            raise ValueError('Invalid LZ77 token')
    streams = [kinds, run_lengths, literals, distances, lengths]
    if promote:
        streams += [ages, skips, trims]
    return streams + edit_streams(scripts)


def lz77_restore(streams, promote=False, edit_limit=8):
    if promote:
        kinds, run_lengths, literals, distances, lengths, ages, skips, trims, *edits = streams
    else:
        kinds, run_lengths, literals, distances, lengths, *edits = streams
        ages, skips, trims = [], [], []
    scripts = iter(scripts_from_streams(edits, edit_limit))
    run_lengths, distances, lengths, ages, skips, trims = map(
        iter, (run_lengths, distances, lengths, ages, skips, trims))
    if any(value > 255 for value in literals):
        raise ValueError('Invalid literal byte')
    literals = bytes(literals)
    tokens, at = [], 0
    try:
        for kind in kinds:
            if kind == 0:
                length = next(run_lengths)
                if not length or at + length > len(literals):
                    raise ValueError('Invalid literal run')
                tokens.append((0, literals[at:at + length]))
                at += length
            elif kind == 1:
                tokens.append((1, next(distances), next(lengths), next(scripts)))
            elif kind == 2 and promote:
                tokens.append((2, next(ages), next(skips), next(trims), next(scripts)))
            else:
                raise ValueError('Invalid LZ77 token')
    except StopIteration as error:
        raise ValueError('Truncated LZ77 streams') from error
    if at != len(literals) or any(next(it, None) is not None
                                  for it in (run_lengths, distances, lengths, ages, skips, trims, scripts)):
        raise ValueError('Trailing LZ77 symbols')
    return tokens


def write(f, magic, original, dictionary_size, streams, arithmetic_encode, stats=None):
    header = magic + b'\x04' + varint(dictionary_size) + varint(len(original))
    header += struct.pack('<I', zlib.crc32(original)) + varint(len(streams))
    f.write(header)
    details = []
    for stream in streams:
        encoded, info = pack_stream(stream, arithmetic_encode)
        f.write(encoded)
        details.append(info)
    if stats is not None:
        stats['streams'] = details
        stats['model_bytes'] = sum(s['model_bytes'] for s in details)
        stats['payload_bytes'] = sum(s['payload_bytes'] for s in details)
        stats['framing_bytes'] = len(header) + sum(s['framing_bytes'] for s in details)


def read(f, expected_streams, arithmetic_decode):
    dictionary_size, original_size = read_varint(f), read_varint(f)
    if not 256 <= dictionary_size <= 1 << 24:
        raise ValueError('Invalid dictionary/window size')
    checksum = struct.unpack('<I', read_exact(f, 4))[0]
    if read_varint(f) != expected_streams:
        raise ValueError('Invalid stream count')
    streams = [unpack_stream(f, arithmetic_decode, original_size * 8 + 1)
               for _ in range(expected_streams)]
    if f.read(1):
        raise ValueError('Trailing compressed data')
    return dictionary_size, original_size, checksum, streams
