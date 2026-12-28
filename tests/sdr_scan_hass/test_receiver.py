"""RtlReceiver с подставными rtl_fm/rtl_power. redsea настоящая, если установлена."""

import asyncio
import os
import shutil
import sys
from contextlib import aclosing

import pytest
import rds_signal

from sdrscan import receiver
from sdrscan.rds import RdsParser
from sdrscan.receiver import ReceiverError, RtlReceiver

needs_redsea = pytest.mark.skipif(not shutil.which("redsea"), reason="redsea не установлена")


@pytest.fixture
def tool(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    def make(name, body):
        path = tmp_path / name
        path.write_text(f"#!{sys.executable}\nimport sys, time, os\n{body}\n")
        path.chmod(0o755)
    return make


async def collect(charset, enough, limit=20):
    parser, events = RdsParser(charset), []
    async with asyncio.timeout(limit), aclosing(RtlReceiver().rds(101_200)) as groups:
        async for group in groups:
            events += parser.feed(group)
            if enough(events):
                return parser, events


def transmit(tool, tmp_path, groups):
    signal = tmp_path / "signal.raw"
    signal.write_bytes(rds_signal.modulate(groups))
    tool("rtl_fm", f"data = open({str(signal)!r}, 'rb').read()\nwhile True: sys.stdout.buffer.write(data)")


@needs_redsea
def test_latin_song_with_rtplus(tool, tmp_path):
    text = b"Nova - First Light"
    transmit(tool, tmp_path, rds_signal.ps_groups(b"ROCK FM") + 2 * rds_signal.text_groups(text)
             + 2 * rds_signal.rtplus_groups([(4, 0, 4), (1, 7, 11)]))
    parser, events = asyncio.run(collect("auto", lambda e: {"text", "track"} <= {x.kind for x in e}))
    assert parser.pi == "0x7201"
    found = {e.kind: e for e in events}
    assert found["text"].text == text.decode() and bytes.fromhex(found["text"].raw) == text
    assert (found["track"].artist, found["track"].title) == ("Nova", "First Light")


@needs_redsea
def test_cyrillic_cp1251(tool, tmp_path):
    text = "Анна - Утро".encode("cp1251")
    transmit(tool, tmp_path, rds_signal.ps_groups("РАДИО".encode("cp1251")) + 2 * rds_signal.text_groups(text)
             + 2 * rds_signal.rtplus_groups([(4, 0, 4), (1, 7, 4)]))
    parser, events = asyncio.run(collect("auto", lambda e: {"text", "track", "name"} <= {x.kind for x in e}))
    found = {e.kind: e for e in events}
    assert found["text"].text == "Анна - Утро"
    assert (found["track"].artist, found["track"].title) == ("Анна", "Утро")
    assert parser.ps == "РАДИО"


FAKE_REDSEA = "for line in sys.stdin.buffer: pass"


def test_missing_device(tool):
    tool("redsea", FAKE_REDSEA)
    tool("rtl_fm", "sys.exit('No supported devices found.')")
    with pytest.raises(ReceiverError, match="No supported devices"):
        asyncio.run(collect("auto", lambda e: False))


def test_unplugged_device_is_detected(tool, monkeypatch):
    monkeypatch.setattr(receiver, "STALL_SECONDS", 0.5)
    tool("redsea", FAKE_REDSEA)
    tool("rtl_fm", "sys.stdout.buffer.write(bytes(1000)); sys.stdout.flush(); time.sleep(60)")
    with pytest.raises(ReceiverError, match="нет данных от приёмника"):
        asyncio.run(collect("auto", lambda e: False))


def test_processes_are_stopped_on_timeout(tool, tmp_path):
    pid = tmp_path / "pid"
    tool("redsea", FAKE_REDSEA)
    tool("rtl_fm", f"open({str(pid)!r}, 'w').write(str(os.getpid()))\n"
                   "while True: sys.stdout.buffer.write(bytes(1000)); time.sleep(0.01)")
    with pytest.raises(TimeoutError):
        asyncio.run(collect("auto", lambda e: False, limit=1.5))
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), 0)


def test_switching_stations_does_not_leak_descriptors(tool):
    tool("redsea", """while True: print('{"pi": "0x1"}')""")
    tool("rtl_fm", "while True: sys.stdout.buffer.write(bytes(65536))")

    async def main():
        counts = []
        for _ in range(6):
            async with aclosing(RtlReceiver().rds(101_200)) as groups:
                await anext(groups)
            await asyncio.sleep(0.05)
            counts.append(len(os.listdir("/dev/fd")))
        assert counts[-1] <= counts[0], counts

    asyncio.run(main())


def test_spectrum(tool, tmp_path):
    args = tmp_path / "args"
    tool("rtl_power", f"open({str(args)!r}, 'w').write(' '.join(sys.argv[1:]))\n"
                      "print('2026-12-28, 08:00:00, 87300000, 87350000, 25000, 10, -40.0, -39.5, -38.0')")
    points = asyncio.run(RtlReceiver("0", "19.7", 2).spectrum(87_500, 108_000, 5))
    assert points == [(87_300, -40.0), (87_325, -39.5), (87_350, -38.0)]
    assert args.read_text() == "-f 87300000:108200000:25000 -i 5 -1 -c 20% -d 0 -g 19.7 -p 2 -"
    assert RtlReceiver("0", "19.7")._tuner("auto") == ["-d", "0"]
    assert RtlReceiver("0")._tuner("10") == ["-d", "0", "-g", "10"]
    # Как настоящая rtl_power: сначала причина, потом сводка
    tool("rtl_power", "print('No supported devices found.', *range(12), sep='\\n', file=sys.stderr); sys.exit(1)")
    with pytest.raises(ReceiverError, match=r"код 1\. No supported devices found\.$"):
        asyncio.run(RtlReceiver().spectrum(87_500, 108_000, 1))
