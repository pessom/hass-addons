# SDR Scan for developers

Comments in the code are in Russian, the documentation for users is in English.

## Signal path

```
RTL-SDR ── rtl_sdr ──> sdr-core --offsets ──> Python ──> sdr-core --rds ──> Python
           I/Q u8       MPX, s16le 171 kHz     watches    JSON lines,        texts, songs,
           2.394 MS/s   one channel per station the stream one per group     SQLite, page
```

- The full stream goes from `rtl_sdr` to `sdr-core` through a pipe and never passes
  Python. Python copies only the demodulated signal, to notice when the dongle stops
  sending data.
- `receiver: classic` replaces the first two programs with `rtl_fm` and one station.
- `rtl_power` measures the spectrum for the `scan` step.

A window is a set of stations within 2 MHz, at most 12 (`windows.py`). Its center is
chosen away from the stations, because the dongle has a false signal there.

## Code

| Path | Purpose |
|---|---|
| `sdr-core/src/lib.rs` | Channel filters and FM demodulation |
| `sdr-core/src/rds.rs` | RDS decoder |
| `sdr-core/examples/fm_synth.rs` | Generator of a band with FM stations for tests |
| `sdrscan/config.py`, `cron.py` | `jobs.yaml` and schedules |
| `sdrscan/engine.py` | Queue with priorities, steps, choice of the gain, retries |
| `sdrscan/receiver.py`, `usb.py` | Child processes, simulated receiver, USB reset |
| `sdrscan/groups.py`, `rds.py`, `ticker.py`, `songs.py` | RDS groups → confirmed names, texts, scrolling names and songs |
| `sdrscan/store.py` | SQLite: stations, messages, songs, plays, gains, names, runs |
| `sdrscan/transfer.py` | Download, check and replacement of the database |
| `sdrscan/web.py`, `static/` | API and page, without external libraries |

The Python package is in `rootfs/opt/sdr-scan`. `sdr-core` has no dependencies, so the
image is built without downloading crates.

## RDS decoder

RDS is sent at 1187.5 bit/s on a 57 kHz subcarrier, in blocks of 26 bits (16 of data
and 10 of checksum), four blocks in a group.

1. The subcarrier is moved to zero, decimated to 16 samples per symbol and passed
   through a filter matched to the biphase symbol.
2. The square of the signal does not depend on the data. The speed of its rotation gives
   the carrier offset (up to ±18 Hz), its angle the phase, and the maximum of its size
   the symbol clock. Real stations are off by up to 10 Hz, so the carrier is searched
   and not taken from the 19 kHz pilot.
3. The estimates for a moment also use the signal after it, therefore the output is
   about a second late.
4. Every symbol keeps its reliability: its value divided by the noise nearby.
5. Block positions are accepted when several blocks without errors match them. That is
   practically impossible in noise, so there is no output without a station.
6. Blocks with errors are corrected by changing up to three of the least reliable symbols.
   A correction is accepted when it is cheap and clearly better than the next one.

Blocks received on one-minute recordings of real stations, compared with redsea 1.3.1:

| Station | redsea | sdr-core |
|---|---|---|
| 88.5 | 39% | 83% |
| 95.0 | 40% | 89% |
| 98.6 | 24% | 82% |
| 99.0 | 71% | 97% |
| 102.5 | 88% | 94% |

About 3% of the blocks of weak stations are still wrong. That is why the application
accepts a character only when it came twice in a row.

## Running without a dongle

Python 3.11 or newer with `aiohttp` and `PyYAML` is enough:

```bash
cd sdr_scan_hass/rootfs/opt/sdr-scan
python3 -m sdrscan --simulate --jobs ../../etc/sdr-scan/jobs.yaml --data /tmp/sdr-scan
```

The page is at <http://127.0.0.1:8099>.

## Tests

```bash
tests/sdr_scan_hass/run.sh                # everything, inside the built image (Docker)
tests/addon_upgrade.sh sdr_scan_hass      # update from the version in main

cd sdr_scan_hass/sdr-core && cargo test   # only the Rust part
```

Without Docker the Python tests need `pytest` and, for the tests of the whole signal
path, `sdr-core` and `fm_synth` in `PATH` (otherwise those tests are skipped):

```bash
(cd sdr_scan_hass/sdr-core && cargo build --release --bins --examples)
export PATH="$PWD/sdr_scan_hass/sdr-core/target/release:$PWD/sdr_scan_hass/sdr-core/target/release/examples:$PATH"
python3 -m pytest tests/sdr_scan_hass
```

The signals in the tests are synthetic. To examine real reception use the `record` step
and decode the file (skip the 44 bytes of the WAV header):

```bash
tail -c +45 20261229-210115_88.5.wav | sdr-core --rds=1
```

## Third-party software

The image contains [rtl-sdr-blog](https://github.com/rtlsdrblog/rtl-sdr-blog)
(GPL-2.0), built from source at a fixed commit, and Debian packages. The programs run
as separate processes.
