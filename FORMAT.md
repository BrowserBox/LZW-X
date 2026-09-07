# Version 4 format

All integers are unsigned little-endian base-128 varints unless stated otherwise.
New archives use version 4. Version-3 LZW and LZW-X archives remain readable;
version 2 is rejected because its layout is not established by this repository.

## Container

| Field | Encoding |
|---|---|
| Magic | Four bytes: `LZW\0`, `LZWX`, or `LZ7X` |
| Version | One byte, `4` |
| Dictionary/window limit | Varint, 256 through 16,777,216 |
| Original byte length | Varint |
| Original-data checksum | Four-byte little-endian CRC32 |
| Stream count | Varint: 1, 5, or 9 according to magic |
| Streams | Frames described below, in fixed order |

The decoder checks the reconstructed length and checksum and rejects trailing
container data. CRC32 detects accidental corruption; it is not authentication.
The implementation buffers whole files and is intended for trusted research
inputs, not as a hardened untrusted-archive service.

## Integer stream frame

Each stream is `symbol_count`, one-byte `mode`, `payload_byte_count`, then the
payload. The encoder chooses the shortest payload among these representations;
its framing cost is monotone in payload length.

| Mode | Payload |
|---|---|
| 0 | One varint repeated `symbol_count` times; empty payload for an empty stream |
| 1 | Each symbol as a varint |
| 2 | Compact frequency model followed by arithmetic-coded bytes |
| 3 | Varint bit width followed by fixed-width symbols packed MSB-first, with zero padding |

A mode-2 model starts with its distinct-symbol count, then sorted symbols as
`delta_from_previous_symbol, frequency` pairs. The initial previous symbol is
zero. Frequencies are positive and their sum is at most 2^20, leaving headroom in
the 32-bit arithmetic coder. Large histograms are deterministically rescaled;
normalized counts need not sum to the original symbol count. Model bytes are
included when comparing against raw or packed representations.

## Stream order

LZW has one stream: dictionary codes.

LZW-X has five: dictionary codes, edit counts, edit operation types, edit-position
gaps, replacement/insertion bytes.

LZ77-X has nine: token kinds, literal-run lengths, literal bytes, backward
reference distances, source lengths, edit counts, operation types, position gaps,
replacement/insertion bytes. Kind 0 consumes a literal run; kind 1 consumes a
reference and its edit count. Edit counts exist only for references, not literal
runs.

## Patch semantics

Operations are substitution=1, insertion=2, deletion=3, adjacent transposition=4.
Positions are coordinates in the unmodified source. Each position is encoded as
a nonnegative gap from the preceding edit position, starting from zero for each
reference. Only substitution and insertion consume a byte from the replacement
stream. Scripts are applied in order; insertions at the same source position are
allowed. Other overlapping/invalid operations are rejected. A reference can
contain at most eight edits, matching the supported encoder budget.

For LZW-X, a reference is the complete dictionary phrase. The dictionary begins
with the 256 single-byte phrases. After emitting a phrase, if there was a previous
phrase and this is not the final phrase, add `previous_actual + current_actual[0]`
if absent and below the dictionary limit. Both encoder and decoder perform the
same delayed update. This intentionally retains the repository's version-3
LZW-X convention; it is different from the classic LZW parser.

For LZ77-X, the source begins `distance` bytes before the current output position.
Exact references may overlap and are copied byte by byte. Patched references
must have `source_length <= distance`, so the entire patch source already exists.
Decoder work consists of copying and patching; no matching or alignment is needed.

The format does not store candidate limits, alignment policy, or search seeds.
Those affect encoding choices only. Transpositions use optimal-string-alignment
semantics in the candidate search, not unrestricted Damerau-Levenshtein distance.
