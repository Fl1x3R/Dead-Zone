"""
core/aes.py
===========
Мінімальний AES-128/192/256 (FIPS-197) на чистому Python: розшифрування й шифрування CBC з PKCS#7.

Потрібен драйверу Tenda нових прошивок: роутер віддає дані, зашифровані AES-CBC ключем сесії.
Окрема криптобібліотека (cryptography / pycryptodome) заради кількох кілобайт на хвилину не потрібна.
Не для захисту ваших даних - лише щоб прочитати відповідь роутера.
"""

from __future__ import annotations

from typing import List


def _xtime(a: int) -> int:
    a <<= 1
    return (a ^ 0x11B) & 0xFF if a & 0x100 else a


def _mul(a: int, b: int) -> int:
    r = 0
    while b:
        if b & 1:
            r ^= a
        a = _xtime(a)
        b >>= 1
    return r


def _build_sbox():
    sbox = [0] * 256
    p = q = 1
    while True:
        p = p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)      # p * 3
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        x = q ^ (((q << 1) | (q >> 7)) & 0xFF) ^ (((q << 2) | (q >> 6)) & 0xFF) \
            ^ (((q << 3) | (q >> 5)) & 0xFF) ^ (((q << 4) | (q >> 4)) & 0xFF)
        sbox[p] = x ^ 0x63
        if p == 1:
            break
    sbox[0] = 0x63
    inv = [0] * 256
    for i, v in enumerate(sbox):
        inv[v] = i
    return sbox, inv


_SBOX, _INV_SBOX = _build_sbox()


def _expand_key(key: bytes) -> List[List[int]]:
    nk = len(key) // 4
    if len(key) not in (16, 24, 32):
        raise ValueError("AES key must be 16, 24 or 32 bytes")
    rounds = nk + 6
    words = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    rcon = 1
    for i in range(nk, 4 * (rounds + 1)):
        t = list(words[i - 1])
        if i % nk == 0:
            t = [_SBOX[b] for b in t[1:] + t[:1]]
            t[0] ^= rcon
            rcon = _xtime(rcon)
        elif nk > 6 and i % nk == 4:
            t = [_SBOX[b] for b in t]
        words.append([a ^ b for a, b in zip(words[i - nk], t)])
    return [sum(words[4 * r:4 * r + 4], []) for r in range(rounds + 1)]


def _add(state, rk):
    return [a ^ b for a, b in zip(state, rk)]


def _shift(state, inverse=False):
    out = [0] * 16
    for c in range(4):
        for r in range(4):
            src = (c + r) % 4 if not inverse else (c - r) % 4
            out[4 * c + r] = state[4 * src + r]
    return out


def _mix(state, coeffs):
    out = []
    for c in range(4):
        col = state[4 * c:4 * c + 4]
        for r in range(4):
            out.append(_mul(col[0], coeffs[(0 - r) % 4]) ^ _mul(col[1], coeffs[(1 - r) % 4])
                       ^ _mul(col[2], coeffs[(2 - r) % 4]) ^ _mul(col[3], coeffs[(3 - r) % 4]))
    return out


def encrypt_block(block: bytes, round_keys) -> bytes:
    s = _add(list(block), round_keys[0])
    last = len(round_keys) - 1
    for rnd in range(1, last + 1):
        s = _shift([_SBOX[b] for b in s])
        if rnd != last:
            s = _mix(s, (2, 3, 1, 1))
        s = _add(s, round_keys[rnd])
    return bytes(s)


def decrypt_block(block: bytes, round_keys) -> bytes:
    last = len(round_keys) - 1
    s = _add(list(block), round_keys[last])
    for rnd in range(last - 1, -1, -1):
        s = [_INV_SBOX[b] for b in _shift(s, inverse=True)]
        s = _add(s, round_keys[rnd])
        if rnd != 0:
            s = _mix(s, (14, 11, 13, 9))
    return bytes(s)


def cbc_decrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    """AES-CBC + зняття PKCS#7. ValueError, якщо довжина чи доповнення некоректні (не той ключ)."""
    if not data or len(data) % 16 or len(iv) != 16:
        raise ValueError("bad AES-CBC input")
    rk = _expand_key(key)
    out, prev = bytearray(), iv
    for i in range(0, len(data), 16):
        block = data[i:i + 16]
        out += bytes(a ^ b for a, b in zip(decrypt_block(block, rk), prev))
        prev = block
    pad = out[-1]
    if not 1 <= pad <= 16 or out[-pad:] != bytes([pad]) * pad:
        raise ValueError("bad PKCS#7 padding")
    return bytes(out[:-pad])


def cbc_encrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    rk = _expand_key(key)
    pad = 16 - len(data) % 16
    data += bytes([pad]) * pad
    out, prev = bytearray(), iv
    for i in range(0, len(data), 16):
        prev = encrypt_block(bytes(a ^ b for a, b in zip(data[i:i + 16], prev)), rk)
        out += prev
    return bytes(out)
