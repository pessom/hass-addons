# Home Assistant Add-on: SDR Scan

Runs jobs on an RTL-SDR dongle: finds FM stations and receives their RDS data
(station name, radio text, artist and title). The results are shown on the
**SDR Scan** page in the sidebar; the page is in Russian. The add-on does not
create entities in Home Assistant.

## Installation

1. Add the repository `https://github.com/pessom/hass-addons` in
   **Settings → Add-ons → Add-on Store → ⋮ → Repositories**.
2. Install the **SDR Scan** add-on. The image is built on your device, which
   takes several minutes.
3. Stop other programs that use the dongle (RTL-SDR TCP Server, rtl_433, ...):
   it can serve only one at a time.
4. Start the add-on, open **SDR Scan** in the sidebar and start `fm_survey`.

## Configuration

| Option | Description |
|---|---|
| `log_level` | `debug`, `info`, `warning` or `error`. |
| `receiver` | `wideband` (default) receives all stations within 2 MHz at once, `classic` one station at a time with `rtl_fm`. |
| `device` | Index or serial number of the dongle, `0` for a single one. |
| `gain` | `auto`, `best` or tuner gain in dB, e.g. `19.7`. `auto` is often poor in the `wideband` mode, use `best` or try `20`, `30` and `40`. |
| `ppm` | Frequency correction, usually `0` for RTL-SDR Blog V4. |
| `history_days` | How many days the history is kept. Songs are kept without a limit. |

## Jobs

Jobs are described in `jobs.yaml` in the add-on config folder
(`/addon_configs/<repository>_sdr_scan_hass`), created on the first start. After
editing it press «Перечитать jobs.yaml» on the page. If the file has an error,
the page shows it and the previous jobs keep working.

| Field | Description |
|---|---|
| `name` | Latin letters, digits, `_` and `-`. |
| `schedule` | Cron expression with five fields in local time, `@startup`, or nothing (manual start only). |
| `duration` | Time limit: `30m`, `3h`, `1h30m`. |
| `priority` | Integer, default `0`. A higher one interrupts a lower one, equal ones wait. |
| `save` | `change` (default, no repeats within 10 minutes), `all` or `none`. |
| `enabled` | `false` turns the schedule off; the job can still be started manually. |
| `steps` | Steps, in order. |

An interrupted job starts again when the dongle is free. Its `duration` is
counted from the first start.

### Steps

- `scan` finds stations: `from`, `to` (MHz), `step_khz` (default 100),
  `threshold_db` (default 8, lower finds weaker stations and more false ones),
  `integrate` (default `5s`).
- `rds` visits stations once, all stations of a 2 MHz window together:
  `stations` is `found` (by this job), `saved` (last scan) or a list of
  frequencies; `dwell` (default `30s`); `skip_silent` (default `10s`, leave a
  window without any RDS early).
- `watch` keeps listening until `duration` ends or the job is stopped, and must
  be the last step: `stations`, `mode`, `dwell` (default `20s`). Stations within
  2 MHz are received continuously. If they need several windows, `mode: rotate`
  (default) switches between the windows every `dwell`, and `mode: parallel`
  stops the job with an error.

- `record` saves the demodulated signal (171 kHz, one channel per station) for
  the analysis of the reception: `stations` (a list), `duration` (default `60s`, at most
  `5m`). The WAV files take 20 MB per minute and station, appear on the page and
  in the `records` folder next to `jobs.yaml`, and are not deleted automatically.

`found` and `saved` also include the stations whose RDS was received during the
last 30 days, even if the scan missed them. Frequencies without RDS in three
surveys in a row are left out and checked again once a week.

`rds` and `watch` accept `charset`: `auto`, `rds`, `cp1251` or `cp1253`. `auto`
detects Russian (cp1251) and Greek (cp1253) texts. If a short text is detected
wrong, set `cp1251` or `cp1253`; `rds` is the standard RDS character table.

All steps accept `gain` (`auto` or 0-50 dB), which replaces the add-on option.
`rds`, `watch` and `record` also accept:

- `best`: before the first visit of a window, 20, 30 and 40 dB and one value in
  between are tried for 8 seconds each, and values beyond 20 or 40 dB while the
  reception improves. The one with most RDS data is used and remembered for a
  week. A `scan` uses 30 dB if `best` is set in the options.
- `tune`: the same, but always measured again, e.g. after moving the antenna.

To compare values yourself, survey the same stations several times and look at
the quality in the log:

```yaml
  - name: gain_test
    steps:
      - rds: {stations: [88.5, 103.7], gain: 10}
      - rds: {stations: [88.5, 103.7], gain: 20}
      - rds: {stations: [88.5, 103.7], gain: 30}
```

### Example: watch one station, survey the band every morning

```yaml
jobs:
  - name: always
    schedule: "@startup"
    steps:
      - watch: {stations: [101.2]}
  - name: survey
    schedule: "0 6 * * *"
    priority: 5
    steps:
      - scan: {}
      - rds: {dwell: 30s}
```

## Songs

The «Песни» tab lists the songs of all jobs (except those with `save: none`): the
artist, the title, the stations, the number of plays, the first and the last time. A
song heard again within 10 minutes is the same play, also on another frequency of the
same station. Songs that could not be confirmed are only in the history. When a
station does not tell which part of the text is the artist, the whole text is shown
as the title.

Click a title to see when the song was played (the last 200 plays). For the most
played songs of a period choose «Период» and the order «чаще всего». The YouTube and
Spotify links open a search on these sites; nothing is sent to them until you click.

«Скачать CSV» saves the list with the current filter (UTF-8, separated by semicolons).
Songs are stored in the database of the add-on and included in its backups; they are
deleted together with the add-on data.

## Reception quality

While a job is running, the page shows the RDS reception quality: the share of
RDS blocks received during the last 15 seconds. The name needs four intact
blocks and a radio text up to 32, so with low quality only parts of them arrive;
missing characters are shown as dots.
A character is accepted when it was received twice in a row, so a new text
appears after its second repetition. Data that could not be confirmed is marked
on the page. Move the antenna or change `gain` and
compare the numbers.

Some stations scroll a long text through the 8 characters of the name. It is
assembled when it starts to repeat, or when it ended without losses, and stored as
«бегущая строка». With many lost packets a word may be missing, so
the text is marked as not confirmed; scrolling by letters needs good reception.

The page also shows the last 500 log lines since the add-on was started.

## The dongle stops responding

Sometimes a dongle accepts commands but sends no data («нет данных от приёмника»),
for example when it was interrupted while streaming. The add-on resets it over USB,
and `watch` tries again after 10 seconds, then with a growing pause of at most
5 minutes. If the reset does not help, unplug the dongle and plug it back in: the
job continues by itself. With several dongles set `device` to the serial number,
otherwise the add-on does not know which one to reset.

## How it works

`rtl_sdr` captures a 2.4 MHz window, `sdr-core` (Rust) separates and demodulates
its stations and decodes their RDS. The decoder looks one second ahead to find the
carrier and the clock, and corrects errors by the reliability of every bit, so data
appear about a second later.
All stations of a window share one `gain`: a very strong station may make the
weaker ones worse, so use `gain: best`.

## Data

The history is a SQLite database in the add-on data. It survives restarts and
updates and is included in backups; the add-on is stopped while a backup is made.
