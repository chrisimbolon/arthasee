# =============================================================================
# === backend/apps/workorders/qr.py ===
# =============================================================================
"""
A small, dependency-free QR Code encoder (13 Dec 2026) — for the
"upload foto" QR card on each Work Order.

Why our own: the only thing Arthasee needs is one short URL per card,
and a 150-line encoder beats adding a package to both the backend and
the frontend for it. Scope is deliberately narrow:

  * byte mode (UTF-8), error correction level M (~15% damage tolerance —
    a card on a dashboard gets greasy), versions 1–10 (up to 213 bytes;
    the upload URL is ~90).
  * returns the module matrix as rows of "0"/"1" strings — the frontend
    draws it as SVG, so no HTML/SVG markup ever travels in the API.

It was checked by decoding thousands of generated codes with OpenCV's
QR detector (see the patch notes); tests here pin known-good output.
Reference: ISO/IEC 18004.
"""

# (total data codewords, EC codewords per block, [(blocks, data codewords per block), ...])
_M_LEVEL = {
    1: (16, 10, [(1, 16)]),
    2: (28, 16, [(1, 28)]),
    3: (44, 26, [(1, 44)]),
    4: (64, 18, [(2, 32)]),
    5: (86, 24, [(2, 43)]),
    6: (108, 16, [(4, 27)]),
    7: (124, 18, [(4, 31)]),
    8: (154, 22, [(2, 38), (2, 39)]),
    9: (182, 22, [(3, 36), (2, 37)]),
    10: (216, 26, [(4, 43), (1, 44)]),
}
_ALIGNMENT = {
    1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34],
    7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50],
}
_REMAINDER_BITS = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7, 7: 0, 8: 0, 9: 0, 10: 0}
MAX_BYTES = 213  # version 10-M: 216 data codewords - 3 for mode + 16-bit length


class QRTooLong(ValueError):
    pass


# -- Reed–Solomon over GF(256), primitive polynomial 0x11D --------------------

_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a, b):
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(degree):
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, _EXP[i])
        poly = nxt
    return poly


def _rs_remainder(data, degree):
    gen = _rs_generator(degree)
    rem = list(data) + [0] * degree
    for i in range(len(data)):
        coef = rem[i]
        if coef:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], coef)
    return rem[len(data):]


# -- data codewords -------------------------------------------------------------

def _choose_version(n_bytes):
    for version in range(1, 11):
        count_bits = 8 if version < 10 else 16
        if 4 + count_bits + 8 * n_bytes <= _M_LEVEL[version][0] * 8:
            return version
    raise QRTooLong(f"QR text too long ({n_bytes} bytes, max {MAX_BYTES}).")


def _codewords(data: bytes, version):
    capacity, ec_len, groups = _M_LEVEL[version]
    bits = []

    def put(value, length):
        bits.extend((value >> (length - 1 - i)) & 1 for i in range(length))

    put(0b0100, 4)                                   # byte mode
    put(len(data), 8 if version < 10 else 16)
    for b in data:
        put(b, 8)
    put(0, min(4, capacity * 8 - len(bits)))         # terminator
    while len(bits) % 8:
        bits.append(0)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    while len(words) < capacity:
        words.append(pad[(len(words) - len(bits) // 8) % 2])

    blocks, pos = [], 0
    for count, size in groups:
        for _ in range(count):
            blocks.append(words[pos:pos + size])
            pos += size
    ecc = [_rs_remainder(b, ec_len) for b in blocks]
    out = []
    for i in range(max(len(b) for b in blocks)):
        out += [b[i] for b in blocks if i < len(b)]
    for i in range(ec_len):
        out += [e[i] for e in ecc]
    return out


# -- matrix -------------------------------------------------------------------

def _bch(value, poly, length):
    v = value << (poly.bit_length() - 1)
    while v.bit_length() >= poly.bit_length():
        v ^= poly << (v.bit_length() - poly.bit_length())
    return (value << (poly.bit_length() - 1)) | v


def _base_matrix(version):
    size = 17 + 4 * version
    m = [[None] * size for _ in range(size)]

    def finder(r, c):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                rr, cc = r + dr, c + dc
                if 0 <= rr < size and 0 <= cc < size:
                    inside = 0 <= dr <= 6 and 0 <= dc <= 6
                    ring = inside and (dr in (0, 6) or dc in (0, 6))
                    core = 2 <= dr <= 4 and 2 <= dc <= 4
                    m[rr][cc] = 1 if (ring or core) else 0

    finder(0, 0)
    finder(0, size - 7)
    finder(size - 7, 0)
    for i in range(8, size - 8):                    # timing patterns
        m[6][i] = m[i][6] = 1 if i % 2 == 0 else 0
    pos = _ALIGNMENT[version]
    last = len(pos) - 1
    for i, r in enumerate(pos):
        for j, c in enumerate(pos):
            if (i, j) in ((0, 0), (0, last), (last, 0)):   # the three finder corners
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    m[r + dr][c + dc] = 1 if max(abs(dr), abs(dc)) != 1 else 0
    m[size - 8][8] = 1                              # dark module
    # reserve format areas (filled later)
    for i in range(9):
        if m[8][i] is None:
            m[8][i] = 0
        if m[i][8] is None:
            m[i][8] = 0
    for i in range(8):
        m[8][size - 1 - i] = 0
        if m[size - 1 - i][8] is None:
            m[size - 1 - i][8] = 0
    if version >= 7:
        info = _bch(version, 0x1F25, 12)
        for i in range(18):
            bit = (info >> i) & 1
            r, c = i // 3, i % 3 + size - 11
            m[r][c] = bit
            m[c][r] = bit
    return m


def _reserved(version):
    base = _base_matrix(version)
    return [[cell is not None for cell in row] for row in base], base


_MASKS = [
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
    lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
]


def _place_data(base, reserved, codewords, version):
    size = len(base)
    m = [row[:] for row in base]
    bits = []
    for w in codewords:
        bits += [(w >> (7 - i)) & 1 for i in range(8)]
    bits += [0] * _REMAINDER_BITS[version]
    idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for c in (col, col - 1):
                if not reserved[r][c]:
                    m[r][c] = bits[idx] if idx < len(bits) else 0
                    idx += 1
        upward = not upward
        col -= 2
    return m


def _apply_format(m, mask):
    size = len(m)
    info = _bch((0b00 << 3) | mask, 0x537, 10) ^ 0x5412   # level M = 00
    bits = [(info >> i) & 1 for i in range(15)]           # bit 0 = LSB
    # around the top-left finder
    for i in range(6):
        m[i][8] = bits[i]
    m[7][8] = bits[6]
    m[8][8] = bits[7]
    m[8][7] = bits[8]
    for i in range(9, 15):
        m[8][14 - i] = bits[i]
    # split copy: bottom-left and top-right
    for i in range(8):
        m[8][size - 1 - i] = bits[i]
    for i in range(8, 15):
        m[size - 15 + i][8] = bits[i]
    m[size - 8][8] = 1


def _penalty(m):
    size = len(m)
    score = 0
    lines = m + [list(col) for col in zip(*m)]
    for line in lines:                               # rule 1: runs of 5+
        run, prev = 0, None
        for v in line:
            if v == prev:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run, prev = 1, v
        if run >= 5:
            score += run - 2
    for r in range(size - 1):                        # rule 2: 2x2 blocks
        for c in range(size - 1):
            v = m[r][c]
            if v == m[r][c + 1] == m[r + 1][c] == m[r + 1][c + 1]:
                score += 3
    patterns = ([1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0], [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1])
    for line in lines:                               # rule 3: finder-like
        for i in range(len(line) - 10):
            if line[i:i + 11] in patterns:
                score += 40
    dark = sum(map(sum, m))                          # rule 4: balance
    score += abs(dark * 20 // (size * size) - 10) * 10
    return score


def qr_matrix(text: str):
    """Rows of "0"/"1" (1 = dark), no quiet zone — leave 4 modules around it."""
    data = text.encode("utf-8")
    if len(data) > MAX_BYTES:
        raise QRTooLong(f"QR text too long ({len(data)} bytes, max {MAX_BYTES}).")
    version = _choose_version(len(data))
    codewords = _codewords(data, version)
    reserved, base = _reserved(version)
    best = None
    for mask, fn in enumerate(_MASKS):
        m = _place_data(base, reserved, codewords, version)
        for r in range(len(m)):
            for c in range(len(m)):
                if not reserved[r][c] and fn(r, c):
                    m[r][c] ^= 1
        _apply_format(m, mask)
        p = _penalty(m)
        if best is None or p < best[0]:
            best = (p, m)
    return ["".join("1" if v else "0" for v in row) for row in best[1]]
