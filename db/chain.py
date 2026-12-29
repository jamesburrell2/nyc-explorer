"""Exact parsing of NYC blocks, scripts and addresses.

Amounts stay integers throughout: NYC's supply (about 1.44e19 units) does not fit
a signed 64-bit integer, and single amounts can exceed what a float holds exactly.
"""
import hashlib
from typing import NamedTuple

PUBKEY_VERSION = 60
SCRIPT_VERSION = 52
SCRIPT_VERSION_OLD = 22
BECH32_HRP = "nyc"
AUXPOW_FLAG = 0x100
MAX_SCRIPT_SIZE = 10_000
WITNESS_COMMITMENT = bytes.fromhex("aa21a9ed")

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_BECH = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


class TxOut(NamedTuple):
    value: int
    script: bytes


class Tx(NamedTuple):
    txid: str
    inputs: list  # [(prev_txid, prev_vout)], empty for a coinbase
    outputs: list  # [TxOut]


class Block(NamedTuple):
    hash: str
    prev_hash: str
    time: int
    bits: int
    txs: list


def dsha(data: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()


def _varint(b, o):
    n = b[o]
    if n < 0xFD:
        return n, o + 1
    size = {0xFD: 2, 0xFE: 4, 0xFF: 8}[n]
    return int.from_bytes(b[o + 1:o + 1 + size], "little"), o + 1 + size


def _take(b, o, n):
    if o + n > len(b):
        raise ValueError("truncated data")
    return b[o:o + n], o + n


def parse_tx(b: bytes, start: int = 0):
    """Parse one transaction, returning (Tx, offset after it)."""
    o = start + 4
    segwit = b[o] == 0
    if segwit:
        # Flag 8 marks MWEB data, which NYC cannot activate before block 15,000,000.
        if b[o + 1] != 1:
            raise ValueError(f"unsupported transaction flag {b[o + 1]}")
        o += 2
    body = o
    n_in, o = _varint(b, o)
    inputs = []
    for _ in range(n_in):
        prev, o = _take(b, o, 36)
        size, o = _varint(b, o)
        o += size + 4
        if prev[:32] != bytes(32):
            inputs.append((prev[31::-1].hex(), int.from_bytes(prev[32:], "little")))
    n_out, o = _varint(b, o)
    outputs = []
    for _ in range(n_out):
        value, o = _take(b, o, 8)
        size, o = _varint(b, o)
        script, o = _take(b, o, size)
        outputs.append(TxOut(int.from_bytes(value, "little"), bytes(script)))
    end = o
    if segwit:
        for _ in range(n_in):
            items, o = _varint(b, o)
            for _ in range(items):
                size, o = _varint(b, o)
                o += size
    lock, o = _take(b, o, 4)
    raw = b[start:start + 4] + b[body:end] + lock if segwit else b[start:o]
    return Tx(dsha(raw)[::-1].hex(), inputs, outputs), o


def parse_block(b: bytes) -> Block:
    header, o = _take(b, 0, 80)
    if int.from_bytes(header[:4], "little") & AUXPOW_FLAG:
        # Merged-mining proof: parent coinbase, parent hash, two branches, parent header.
        _, o = parse_tx(b, o)
        o += 32
        for _ in range(2):
            n, o = _varint(b, o)
            o += 32 * n + 4
        o += 80
    count, o = _varint(b, o)
    txs = []
    for _ in range(count):
        tx, o = parse_tx(b, o)
        txs.append(tx)
    if o != len(b):
        raise ValueError("block has the wrong length")
    return Block(dsha(header)[::-1].hex(), header[35:3:-1].hex(),
                 int.from_bytes(header[68:72], "little"),
                 int.from_bytes(header[72:76], "little"), txs)


def difficulty(bits: int) -> float:
    exponent, mantissa = bits >> 24, bits & 0xFFFFFF
    return 0xFFFF / mantissa * 256.0 ** (29 - exponent) if mantissa else 0.0


# ── Scripts ──────────────────────────────────────────────────────────────────

def is_unspendable(script: bytes) -> bool:
    return script[:1] == b"\x6a" or len(script) > MAX_SCRIPT_SIZE


def op_return_data(script: bytes) -> bytes | None:
    """The pushed data of an OP_RETURN output, or None for any other script."""
    if script[:1] != b"\x6a":
        return None
    out, o = b"", 1
    while o < len(script):
        op, o = script[o], o + 1
        if 1 <= op <= 75:
            size = op
        elif op in (76, 77, 78):
            width = 1 << (op - 76)
            size, o = int.from_bytes(script[o:o + width], "little"), o + width
        elif op == 0 or 79 <= op <= 96:
            continue  # small numbers carry no data
        else:
            return script[1:]
        if o + size > len(script):
            return script[1:]
        out, o = out + script[o:o + size], o + size
    return out


def data_text(data: bytes) -> str:
    """Readable text in the data, or '' when it is mostly binary."""
    text = data.decode("utf-8", "replace")
    clean = "".join(c if c.isprintable() and c != "\ufffd" else " " for c in text)
    readable = sum(not c.isspace() for c in clean)
    unreadable = sum(c == "\ufffd" or not (c.isprintable() or c.isspace()) for c in text)
    return " ".join(clean.split()) if readable >= 3 and readable >= 10 * unreadable else ""


# ── Addresses ────────────────────────────────────────────────────────────────

def _b58check(version: int, payload: bytes) -> str:
    raw = bytes([version]) + payload
    raw += dsha(raw)[:4]
    n, out = int.from_bytes(raw, "big"), ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    return "1" * (len(raw) - len(raw.lstrip(b"\0"))) + out


def _polymod(values):
    chk = 1
    for v in values:
        top = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i, g in enumerate((0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)):
            chk ^= g if top >> i & 1 else 0
    return chk


_HRP = [ord(c) >> 5 for c in BECH32_HRP] + [0] + [ord(c) & 31 for c in BECH32_HRP]


def _regroup(data, from_bits, to_bits, pad):
    acc = bits = 0
    out = []
    for v in data:
        acc, bits = acc << from_bits | v, bits + from_bits
        while bits >= to_bits:
            bits -= to_bits
            out.append(acc >> bits & (1 << to_bits) - 1)
        acc &= (1 << bits) - 1
    if pad and bits:
        out.append(acc << to_bits - bits & (1 << to_bits) - 1)
    elif not pad and (bits >= from_bits or acc):
        raise ValueError("bad padding")
    return out


def _segwit_address(version: int, program: bytes) -> str:
    data = [version] + _regroup(program, 8, 5, True)
    const = 0x2BC830A3 if version else 1
    chk = _polymod(_HRP + data + [0] * 6) ^ const
    data += [chk >> 5 * (5 - i) & 31 for i in range(6)]
    return BECH32_HRP + "1" + "".join(_BECH[d] for d in data)


def script_address(script: bytes) -> str | None:
    """The address a script pays, or None.

    Early mining rewards pay a bare public key. They are credited to that key's
    address, as our Rosetta API does; the node itself shows no address for them.
    """
    n = len(script)
    if n == 25 and script[:3] == b"\x76\xa9\x14" and script[23:] == b"\x88\xac":
        return _b58check(PUBKEY_VERSION, script[3:23])
    if n == 23 and script[:2] == b"\xa9\x14" and script[22] == 0x87:
        return _b58check(SCRIPT_VERSION, script[2:22])
    if n in (35, 67) and script[0] == n - 2 and script[-1] == 0xAC:
        key_hash = hashlib.new("ripemd160", hashlib.sha256(script[1:-1]).digest()).digest()
        return _b58check(PUBKEY_VERSION, key_hash)
    if 4 <= n <= 42 and script[1] == n - 2 and (script[0] == 0 or 81 <= script[0] <= 96):
        version = script[0] - 80 if script[0] else 0
        if version or n in (22, 34):
            return _segwit_address(version, script[2:])
    return None


def address_script(address: str) -> bytes:
    """The output script for an address. Raises ValueError if it is not valid."""
    if address.lower().startswith(BECH32_HRP + "1"):
        if address not in (address.lower(), address.upper()) or len(address) > 90:
            raise ValueError("invalid address")
        data = [_BECH.find(c) for c in address.lower()[len(BECH32_HRP) + 1:]]
        if len(data) < 8 or -1 in data or data[0] > 16:
            raise ValueError("invalid address")
        if _polymod(_HRP + data) != (0x2BC830A3 if data[0] else 1):
            raise ValueError("invalid address")
        program = bytes(_regroup(data[1:-6], 5, 8, False))
        if not 2 <= len(program) <= 40 or data[0] == 0 and len(program) not in (20, 32):
            raise ValueError("invalid address")
        return bytes([data[0] + 80 if data[0] else 0, len(program)]) + program
    if not 25 <= len(address) <= 35 or any(c not in _B58 for c in address):
        raise ValueError("invalid address")
    n = 0
    for c in address:
        n = n * 58 + _B58.index(c)
    if n >> 200:
        raise ValueError("invalid address")
    raw = n.to_bytes(25, "big")
    if dsha(raw[:21])[:4] != raw[21:]:
        raise ValueError("invalid address")
    if raw[0] == PUBKEY_VERSION:
        return b"\x76\xa9\x14" + raw[1:21] + b"\x88\xac"
    if raw[0] in (SCRIPT_VERSION, SCRIPT_VERSION_OLD):
        return b"\xa9\x14" + raw[1:21] + b"\x87"
    raise ValueError("invalid address")
