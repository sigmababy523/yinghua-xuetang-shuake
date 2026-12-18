# -*- coding: utf-8 -*-
"""AES-128-CBC 纯 Python 实现（只做加密 + PKCS7）。

学习通登录把账号密码按 AES-128-CBC 加密后 base64 传给 passport2，
key 与 iv 同为固定串 b"u2oh6Vu^HWe4_AES"。这里不引第三方加密库，
免得单文件 exe 多带一个 pycryptodome。
"""
from __future__ import annotations
import base64


def _build_sbox() -> tuple[list[int], list[int]]:
    """按 GF(2^8) 求逆 + 仿射变换生成 S 盒，省掉 256 个硬编码常量。"""
    sbox = [0] * 256
    inv = [0] * 256
    p = q = 1
    while True:
        # p 乘 3
        p = (p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)) & 0xFF
        # q 除 3
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        x = q ^ _rotl8(q, 1) ^ _rotl8(q, 2) ^ _rotl8(q, 3) ^ _rotl8(q, 4)
        sbox[p] = (x ^ 0x63) & 0xFF
        inv[sbox[p]] = p
        if p == 1:
            break
    sbox[0] = 0x63
    inv[0x63] = 0
    return sbox, inv


def _rotl8(x: int, shift: int) -> int:
    return ((x << shift) | (x >> (8 - shift))) & 0xFF


SBOX, INV_SBOX = _build_sbox()
RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]


def _xtime(a: int) -> int:
    a <<= 1
    return (a ^ 0x1B) & 0xFF if a & 0x100 else a & 0xFF


def _mul(a: int, b: int) -> int:
    out = 0
    while b:
        if b & 1:
            out ^= a
        a = _xtime(a)
        b >>= 1
    return out


def _expand_key(key: bytes) -> list[list[int]]:
    if len(key) != 16:
        raise ValueError("AES-128 需要 16 字节密钥")
    w = [list(key[i * 4:i * 4 + 4]) for i in range(4)]
    for i in range(4, 44):
        tmp = list(w[i - 1])
        if i % 4 == 0:
            tmp = tmp[1:] + tmp[:1]
            tmp = [SBOX[b] for b in tmp]
            tmp[0] ^= RCON[i // 4 - 1]
        w.append([w[i - 4][j] ^ tmp[j] for j in range(4)])
    return [sum(w[r * 4:r * 4 + 4], []) for r in range(11)]


def _add_round_key(s: list[int], rk: list[int]) -> None:
    for i in range(16):
        s[i] ^= rk[i]


def _sub_bytes(s: list[int]) -> None:
    for i in range(16):
        s[i] = SBOX[s[i]]


def _shift_rows(s: list[int]) -> None:
    # 状态按列主序存放：s[c*4+r]
    for r in range(1, 4):
        row = [s[c * 4 + r] for c in range(4)]
        row = row[r:] + row[:r]
        for c in range(4):
            s[c * 4 + r] = row[c]


def _mix_columns(s: list[int]) -> None:
    for c in range(4):
        a = s[c * 4:c * 4 + 4]
        s[c * 4 + 0] = _mul(a[0], 2) ^ _mul(a[1], 3) ^ a[2] ^ a[3]
        s[c * 4 + 1] = a[0] ^ _mul(a[1], 2) ^ _mul(a[2], 3) ^ a[3]
        s[c * 4 + 2] = a[0] ^ a[1] ^ _mul(a[2], 2) ^ _mul(a[3], 3)
        s[c * 4 + 3] = _mul(a[0], 3) ^ a[1] ^ a[2] ^ _mul(a[3], 2)


def encrypt_block(block: bytes, round_keys: list[list[int]]) -> bytes:
    s = list(block)
    _add_round_key(s, round_keys[0])
    for rnd in range(1, 10):
        _sub_bytes(s)
        _shift_rows(s)
        _mix_columns(s)
        _add_round_key(s, round_keys[rnd])
    _sub_bytes(s)
    _shift_rows(s)
    _add_round_key(s, round_keys[10])
    return bytes(s)


def pkcs7_pad(data: bytes, block_size: int = 16) -> bytes:
    n = block_size - len(data) % block_size
    return data + bytes([n]) * n


def cbc_encrypt(plain: bytes, key: bytes, iv: bytes | None = None) -> bytes:
    iv = iv if iv is not None else key
    if len(iv) != 16:
        raise ValueError("IV 需要 16 字节")
    rk = _expand_key(key)
    data = pkcs7_pad(plain)
    out, prev = bytearray(), iv
    for i in range(0, len(data), 16):
        chunk = bytes(a ^ b for a, b in zip(data[i:i + 16], prev))
        prev = encrypt_block(chunk, rk)
        out += prev
    return bytes(out)


def encrypt_text(text: str, key: bytes) -> str:
    """学习通登录用：AES-128-CBC(key, iv=key) + base64。"""
    return base64.b64encode(cbc_encrypt(text.encode("utf-8"), key, key)).decode("ascii")