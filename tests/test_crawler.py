import asyncio
import struct
import time

import pytest

from db import crawler


def entry(ip, port=17020, age=60):
    packed = crawler._net_addr(ip, port)
    return struct.pack("<I", int(time.time()) - age) + packed


def message(*entries):
    return crawler._varint(len(entries)) + b"".join(entries)


def test_addr_filter():
    count, nodes = crawler._parse_addr(message(
        entry("8.8.8.8"), entry("10.0.0.1"), entry("127.0.0.1"), entry("1.1.1.1", port=22556),
        entry("9.9.9.9", age=86400 * 60)))
    assert (count, nodes) == (5, [("8.8.8.8", 17020)])
    assert crawler._parse_addr(b"") == (0, [])
    assert crawler._parse_addr(b"\x05" + entry("8.8.8.8"))[1] == [("8.8.8.8", 17020)]


def test_ipv6_entry():
    raw = struct.pack("<IQ", int(time.time()), 0) + bytes.fromhex("20014860486000000000000000008888") + struct.pack(">H", 17020)
    assert crawler._parse_addr(b"\x01" + raw)[1] == [("2001:4860:4860::8888", 17020)]


def test_other_coins_are_not_nyc():
    assert crawler.is_nyc("/NewYorkCoin:1.14.3/") and crawler.is_nyc("/NewYorkCoinCore:2.1.1/")
    assert not crawler.is_nyc("/Shibetoshi:1.14.9/")
    assert crawler.peer_info({"addr": "8.8.8.8:22556", "subver": "/Shibetoshi:1.14.9/"}) is None
    assert crawler.peer_info({"addr": "[2001:4860:4860::8888]:5000", "subver": "/NewYorkCoin:1/"})["ip"] == "2001:4860:4860::8888"


async def fake_node(name, first, answer, reader, writer):
    """Announces itself before answering getaddr, as real nodes do."""
    try:
        await answer_crawler(name, first, answer, reader, writer)
    except (asyncio.IncompleteReadError, ConnectionError):
        pass  # the crawler hung up on a node of another coin
    finally:
        writer.close()


async def answer_crawler(name, first, answer, reader, writer):
    await crawler._read_msg(reader, 2)
    version = struct.pack("<iQq", 70012, 1, 0) + bytes(60) + crawler._varstr(name) + struct.pack("<i", 123)
    writer.write(crawler._build_msg("version", version) + crawler._build_msg("verack"))
    while (await crawler._read_msg(reader, 2))[0] != "getaddr":
        pass
    writer.write(crawler._build_msg("addr", first) + crawler._build_msg("addr", answer))
    await writer.drain()


@pytest.mark.parametrize("name,expected", [
    (b"/NewYorkCoin:1.14.3/", [("8.8.8.8", 17020), ("8.8.4.4", 17020), ("1.1.1.1", 17020)]),
    (b"/Shibetoshi:1.14.9/", None)])
def test_waits_past_the_self_announcement(name, expected):
    async def run():
        handler = lambda r, w: fake_node(name, message(entry("8.8.8.8")), message(entry("8.8.4.4"), entry("1.1.1.1")), r, w)
        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        async with server:
            return await crawler._crawl_node("127.0.0.1", server.sockets[0].getsockname()[1])
    info = asyncio.run(run())
    if expected is None:
        assert info is None
    else:
        assert info["addrs"] == expected and info["height"] == 123


def test_firewalled_node_goes_offline_when_it_disconnects(tmp_path, monkeypatch):
    db = crawler.connect(str(tmp_path / "t.db"))
    peers = [{"addr": "8.8.8.8:5555", "subver": "/NewYorkCoin:1.14.3/", "inbound": True, "startingheight": 5}]

    async def getpeerinfo():
        return peers
    monkeypatch.setattr(crawler.rpc, "getpeerinfo", getpeerinfo)
    state = lambda: db.execute("SELECT reachable, listening, height FROM crawled_nodes").fetchall()
    asyncio.run(crawler._record_peers(db))
    assert state() == [(1, 0, 5)]
    peers.clear()
    asyncio.run(crawler._record_peers(db))
    assert state() == [(0, 0, 5)]


def test_first_crawl_visits_connected_peers(tmp_path, monkeypatch):
    visited = []

    async def getpeerinfo():
        return [{"addr": "8.8.8.8:5555", "subver": "/NewYorkCoin:1.14.3/", "inbound": True}]

    async def call(method, *params):
        return []

    async def visit(ip, port):
        visited.append((ip, port))

    async def stop(*args):
        raise asyncio.CancelledError
    monkeypatch.setattr(crawler.rpc, "getpeerinfo", getpeerinfo)
    monkeypatch.setattr(crawler.rpc, "call", call)
    monkeypatch.setattr(crawler, "_crawl_node", visit)
    monkeypatch.setattr(crawler, "locate", stop)
    monkeypatch.setattr(crawler.settings, "DB_PATH", str(tmp_path / "t.db"))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(crawler.run_crawler())
    assert visited == [("8.8.8.8", 17020)]
