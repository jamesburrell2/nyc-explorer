import pytest

from db.chain import (TxOut, address_script, data_text, difficulty, op_return_data,
                      parse_block, script_address)

GENESIS_BITS = 0x1E0FFFF0


def test_op_return_pushes():
    assert op_return_data(b"\x6a\x05hello") == b"hello"
    assert op_return_data(b"\x6a\x4c\x03abc\x02de") == b"abcde"
    assert op_return_data(b"\x6a\x51\x02hi") == b"hi"
    assert op_return_data(b"\x6a") == b""
    assert op_return_data(b"\x6a\x20short") == b"\x20short"   # length runs past the end
    assert op_return_data(b"\x76\xa9\x14" + bytes(20) + b"\x88\xac") is None


def test_text_is_readable_only():
    assert data_text("Café <b>NYC</b>\n2026".encode()) == "Café <b>NYC</b> 2026"
    assert data_text(bytes(range(128, 160))) == ""
    assert data_text(b"ab") == ""
    assert data_text(bytes.fromhex("7d424a7a5520d0a1e4e541579fe25be1807a3001e7e92043")) == ""  # a hash, not text


@pytest.mark.parametrize("script", [
    b"\x76\xa9\x14" + bytes(range(20)) + b"\x88\xac",
    b"\xa9\x14" + bytes(range(20)) + b"\x87",
    b"\x00\x14" + bytes(range(20)),
    b"\x00\x20" + bytes(32),
    b"\x51\x20" + bytes(range(32)),
])
def test_address_round_trip(script):
    assert address_script(script_address(script)) == script


@pytest.mark.parametrize("bad", ["", "R", "RAqy9g9PUkjb5c6TsBNjuYncrZX5y9bYVX", "nyc1", "nyc1qqqq",
                                 "z" * 35, "0OIl" * 8, "é" * 30,
                                 "nyc1qqqqsyqcyq5rqwzqfpg9scrgwpugpzysn2u9l4q"])
def test_bad_addresses(bad):
    with pytest.raises(ValueError):
        address_script(bad)


def test_known_address():
    assert script_address(address_script("RAqy9g9PUkjb5c6TsBNjuYncrZX5y9bYVg")) == "RAqy9g9PUkjb5c6TsBNjuYncrZX5y9bYVg"


def test_difficulty():
    assert difficulty(0x1D00FFFF) == 1.0
    assert difficulty(GENESIS_BITS) == pytest.approx(0.000244140625, rel=1e-3)
    assert difficulty(0) == 0.0


def test_truncated_block():
    with pytest.raises((ValueError, IndexError)):
        parse_block(bytes(90))


def test_txout_keeps_large_amounts():
    assert TxOut(2 ** 63 + 1, b"").value == 9223372036854775809
