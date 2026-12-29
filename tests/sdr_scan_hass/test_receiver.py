"""RtlReceiver с подставными rtl_fm/rtl_power. redsea настоящая, если установлена."""

import asyncio
import os
import shutil
import subprocess
import sys
from contextlib import aclosing

import pytest
import rds_signal

from sdrscan import receiver
from sdrscan.rds import RdsParser
from sdrscan.receiver import ReceiverError, RtlReceiver, WidebandReceiver
from sdrscan.windows import choose_center

needs_core = pytest.mark.skipif(
    not all(map(shutil.which, ("redsea", "sdr-core", "fm_synth"))), reason="нет redsea, sdr-core или fm_synth")


@pytest.fixture
def tool(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    def make(name, body):
        path = tmp_path / name
        path.write_text(f"#!{sys.executable}\nimport sys, time, os\n{body}\n")
        path.chmod(0o755)
    return make


async def collect(charset, enough, decoder="redsea", limit=20):
    parser, events = RdsParser(charset), []
    async with asyncio.timeout(limit), aclosing(
            RtlReceiver(decoder=decoder).rds([101_200])) as groups:
        async for _, group in groups:
            events += parser.feed(group)
            if enough(events):
                return parser, events


def transmit(tool, tmp_path, groups):
    signal = tmp_path / "signal.raw"
    signal.write_bytes(rds_signal.modulate(groups))
    tool("rtl_fm", f"data = open({str(signal)!r}, 'rb').read()\nwhile True: sys.stdout.buffer.write(data)")


@needs_core
@pytest.mark.parametrize("decoder", ["own", "redsea"])
def test_latin_song_with_rtplus(tool, tmp_path, decoder):
    text = b"Nova - First Light"
    transmit(tool, tmp_path, rds_signal.ps_groups(b"ROCK FM") + 2 * rds_signal.text_groups(text)
             + 2 * rds_signal.rtplus_groups([(4, 0, 4), (1, 7, 11)]))
    parser, events = asyncio.run(collect("auto", lambda e: {"text", "track"} <= {x.kind for x in e}, decoder))
    assert parser.pi == "0x7201"
    found = {e.kind: e for e in events}
    assert found["text"].text == text.decode() and bytes.fromhex(found["text"].raw) == text
    assert (found["track"].artist, found["track"].title) == ("Nova", "First Light")


@needs_core
@pytest.mark.parametrize("decoder", ["own", "redsea"])
def test_cyrillic_cp1251(tool, tmp_path, decoder):
    text = "Анна - Утро".encode("cp1251")
    transmit(tool, tmp_path, rds_signal.ps_groups("РАДИО".encode("cp1251")) + 2 * rds_signal.text_groups(text)
             + 2 * rds_signal.rtplus_groups([(4, 0, 4), (1, 7, 4)]))
    parser, events = asyncio.run(collect("auto", lambda e: {"text", "track", "name"} <= {x.kind for x in e}, decoder))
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
            async with aclosing(RtlReceiver(decoder="redsea").rds([101_200])) as groups:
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


@needs_core
@pytest.mark.parametrize("decoder", ["own", "redsea"])
def test_wideband_receives_all_stations(tool, tmp_path, decoder):
    """Полная цепочка на синтетическом эфире: соседи в 200 кГц и станция без RDS."""
    window, songs, sources = [102_300, 102_500, 102_900, 103_700], {}, []
    center = choose_center(window)
    for index, khz in enumerate(window):
        mpx = "-"
        if khz != 102_900:
            songs[khz] = f"Artist {index} - Song {index}"
            mpx = tmp_path / f"{khz}.raw"
            mpx.write_bytes(rds_signal.modulate(
                3 * (rds_signal.ps_groups(f"FM {index}".encode()) + rds_signal.text_groups(songs[khz].encode()))))
        sources.append(f"{(khz - center) * 1000}:{0.05 if index == 1 else 0.2}:{mpx}")
    iq, args = tmp_path / "iq", tmp_path / "args"
    with iq.open("wb") as output:
        subprocess.run(["fm_synth", "4", "0.01", *sources], stdout=output, check=True)
    tool("rtl_sdr", f"open({str(args)!r}, 'w').write(' '.join(sys.argv[1:]))\ndata = open({str(iq)!r}, 'rb').read()\n"
                    "while True: sys.stdout.buffer.write(data)")

    async def main():
        parsers, texts = {khz: RdsParser() for khz in window}, {}
        async with asyncio.timeout(30), aclosing(WidebandReceiver("0", "20", decoder=decoder).rds(window)) as groups:
            async for khz, group in groups:
                texts.update({khz: e.text for e in parsers[khz].feed(group) if e.kind == "text"})
                if len(texts) == 3 and all(parsers[k].ps for k in texts):
                    return texts, {k: parsers[k].ps for k in texts}

    texts, names = asyncio.run(main())
    assert texts == songs and names == {102_300: "FM 0", 102_500: "FM 1", 103_700: "FM 3"}
    assert args.read_text() == f"-f {center * 1000} -s 2394000 -d 0 -g 20 -"


@needs_core
def test_recorded_signal_is_decodable(tool, tmp_path):
    """Запись, которую сделает шаг record, читается redsea."""
    window, mpx = [102_300, 103_700], tmp_path / "mpx"
    mpx.write_bytes(rds_signal.modulate(6 * rds_signal.ps_groups(b"FM ONE")))
    center = choose_center(window)
    iq = tmp_path / "iq"
    with iq.open("wb") as output:
        subprocess.run(["fm_synth", "3", "0.01", *(f"{(khz - center) * 1000}:0.2:{mpx}" for khz in window)],
                       stdout=output, check=True)
    tool("rtl_sdr", f"data = open({str(iq)!r}, 'rb').read()\nwhile True: sys.stdout.buffer.write(data)")

    async def main():
        data = b""
        async with asyncio.timeout(20), aclosing(WidebandReceiver().samples(window)) as chunks:
            async for chunk in chunks:
                data += chunk
                if len(data) >= 3 * 171_000 * 4:
                    return data

    decoded = subprocess.run(["redsea", "-i", "mpx", "-r", "171k", "-c", "2"], input=asyncio.run(main()),
                             capture_output=True, check=True).stdout.decode()
    assert {'"channel":0', '"channel":1'} <= {part for part in decoded.replace("}", ",").replace("{", ",").split(",")}
    assert "FM ONE" in decoded


FAKE_CORE = "while data := sys.stdin.buffer.read1(65536): sys.stdout.buffer.write(data); sys.stdout.flush()"


def run_wideband(limit=20):
    async def main():
        async with asyncio.timeout(limit), aclosing(
                WidebandReceiver(decoder="redsea").rds([101_200, 102_000])) as groups:
            async for _ in groups:
                pass
    asyncio.run(main())


def test_wideband_errors_name_the_cause(tool, monkeypatch):
    tool("redsea", FAKE_REDSEA)
    tool("sdr-core", FAKE_CORE)
    tool("rtl_sdr", "sys.exit('No supported devices found.')")
    with pytest.raises(ReceiverError, match="rtl_sdr: .*No supported devices"):
        run_wideband()
    monkeypatch.setattr(receiver, "STALL_SECONDS", 0.7)
    tool("rtl_sdr", "sys.stdout.buffer.write(bytes(1000)); sys.stdout.flush(); time.sleep(60)")
    with pytest.raises(ReceiverError, match="нет данных от приёмника"):
        run_wideband()


def test_wideband_stops_every_process(tool, tmp_path):
    pid = "open({!r}, 'w').write(str(os.getpid()))\n"
    tool("redsea", FAKE_REDSEA)
    tool("sdr-core", pid.format(str(tmp_path / "core")) + FAKE_CORE)
    tool("rtl_sdr", pid.format(str(tmp_path / "sdr")) + "while True: sys.stdout.buffer.write(bytes(65536)); time.sleep(0.01)")
    before = len(os.listdir("/dev/fd"))
    with pytest.raises(TimeoutError):
        run_wideband(1.5)
    for name in ("core", "sdr"):
        with pytest.raises(ProcessLookupError):
            os.kill(int((tmp_path / name).read_text()), 0)
    assert len(os.listdir("/dev/fd")) <= before


def test_unread_output_does_not_delay_stopping(tool, caplog):
    tool("flood", "while True: sys.stdout.buffer.write(bytes(65536))")

    async def main():
        process = await receiver._Process.start("flood")
        await process.process.stdout.read(1)
        await asyncio.sleep(0.5)  # буфер переполнен, чтение приостановлено
        await asyncio.wait_for(process.stop(), 2)
        assert process.process.returncode is not None

    asyncio.run(main())
    assert not caplog.records


def test_automatic_gain_modes_are_not_passed_to_the_driver():
    for mode in ("auto", "best", "tune"):
        assert "-g" not in RtlReceiver("0", mode)._tuner(None)
    assert RtlReceiver("0", "best")._tuner("30")[-2:] == ["-g", "30"]
