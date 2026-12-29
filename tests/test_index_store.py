import pytest

from db import index_store as store
from db.chain import Block, Tx, TxOut, address_script

A, B = "RAqy9g9PUkjb5c6TsBNjuYncrZX5y9bYVg", None
SCRIPT_A = address_script(A)
SCRIPT_B = b"\x76\xa9\x14" + bytes(20) + b"\x88\xac"
from db.chain import script_address  # noqa: E402
B = script_address(SCRIPT_B)


def block(n, prev, *txs):
    return Block(f"{n:064x}", prev, 1000 + n, 0x1D00FFFF, list(txs))


@pytest.fixture
def db(tmp_path):
    db = store.connect(str(tmp_path / "t.db"))
    yield db
    db.close()


def balance(db, address):
    return db.execute("SELECT balance_sat, coins FROM balances WHERE address=?", (address,)).fetchone()


def fill(db):
    b0 = block(0, "", Tx("aa", [], [TxOut(100, SCRIPT_A)]))
    store.apply_block(db, 0, b0, {})
    b1 = block(1, b0.hash,
               Tx("bb", [("aa", 0)], [TxOut(60, SCRIPT_B), TxOut(30, SCRIPT_A), TxOut(5, b"\x6a\x05Hello")]),
               Tx("cc", [("bb", 1)], [TxOut(30, SCRIPT_B)]))  # spends an output of its own block
    assert store.block_inputs(b1) == {"aa"}
    store.apply_block(db, 1, b1, {"aa": b0.txs[0].outputs})
    return b0, b1


def test_balances_and_supply(db):
    fill(db)
    assert balance(db, A) is None
    assert balance(db, B) == (90, 2)
    assert store.get_state(db, "supply_sat") == "90"   # the OP_RETURN's 5 units are gone


def test_same_block_twice_is_refused(db):
    b0, b1 = fill(db)
    with pytest.raises(store.ReorgError):
        store.apply_block(db, 1, b1, {"aa": b0.txs[0].outputs})
    assert balance(db, B) == (90, 2)


def test_undo_restores_everything(db):
    b0, _ = fill(db)
    assert store.undo_block(db) == 0
    assert balance(db, A) == (100, 1) and balance(db, B) is None
    assert store.tip(db) == (0, b0.hash) and store.get_state(db, "supply_sat") == "100"
    assert store.search_op_returns(db, "hello") == []


def test_supply_can_exceed_64_bits(db):
    big = 9 * 10 ** 18
    store.apply_block(db, 0, block(0, "", Tx("aa", [], [TxOut(big, SCRIPT_A), TxOut(big, SCRIPT_B)])), {})
    assert store.get_state(db, "supply_sat") == str(2 * big)


def test_failed_block_changes_nothing(db):
    b0, _ = fill(db)
    with pytest.raises(KeyError):
        store.apply_block(db, 2, block(2, f"{1:064x}", Tx("dd", [("missing", 0)], [])), {})
    assert store.tip(db)[0] == 1


def test_search(db):
    for n, data in enumerate([b"Hello World", "Grüße \"NYC\" 100%".encode(), bytes.fromhex("deadbeef"), b"\x1d\xea\xdb\xee\xf0"]):
        store.add_op_return(db, n, n, f"{n:064x}", 0, data)
    found = lambda q, **k: [r["height"] for r in store.search_op_returns(db, q, **k)]
    assert found("") == [3, 2, 1, 0]
    assert found("", limit=2, offset=1) == [2, 1]
    assert found("hello w") == [0]
    assert found("grüße") == [1]
    assert found('"nyc"') == [1]
    assert found("100%") == [1]
    assert found("deadbeef") == [2]          # not height 3, where it straddles bytes
    assert found("0xDEADBEEF") == [2]
    assert found("48656c6c6f") == [0]
    store.add_op_return(db, 4, 4, "ff" * 32, 0, b"\xff\xfe\x90\x91\x92\x93\x94Memo\x80\x81\x82")
    assert found("Memo") == [4]              # text inside binary data
    assert found("deadbeef") == [2]
    for hostile in ('" OR 1=1 --', "hex:dead*", "NEAR(", "'; DROP TABLE op_returns;", "text : x", "***"):
        assert found(hostile) == []
