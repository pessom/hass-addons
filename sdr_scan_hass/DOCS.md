# Home Assistant Add-on: SDR Scan

Listens to FM radio with an RTL-SDR dongle and keeps a history of what was on air:
station names, radio texts and songs. The data comes from RDS, the digital channel
of FM stations, so nothing is recorded or sent to the internet.

- Scans the FM band and finds the stations
- Receives all stations within 2 MHz at the same time
- Own RDS decoder for weak stations
- List of songs with the number of plays, search and CSV download
- Jobs with a schedule and priorities in a YAML file

The results are shown on the **SDR Scan** page in the sidebar; the page is in Russian.
The add-on does not create entities in Home Assistant.

![Current reception and jobs](https://raw.githubusercontent.com/pessom/hass-addons/main/docs/images/sdr-scan-now.png)

## Requirements

- An RTL-SDR dongle. It is developed with an RTL-SDR Blog V4; its driver also
  supports the other RTL2832U dongles, but they were not tested.
- An FM antenna. A place near a window is much better than one inside a cabinet.
- An amd64 or aarch64 device. It was used on amd64 with a real dongle; aarch64 is
  only covered by automatic tests.

## Quick start

1. Add the repository `https://github.com/pessom/hass-addons` in
   **Settings → Add-ons → Add-on Store → ⋮ → Repositories**.
2. Install the **SDR Scan** add-on. The image is built on your device, which
   takes several minutes.
3. Stop other programs that use the dongle (RTL-SDR TCP Server, rtl_433, ...):
   it can serve only one at a time.
4. Set `gain` to `best` in the configuration, start the add-on and open **SDR Scan**
   in the sidebar.
5. Start the `fm_survey` job. In a few minutes the «Станции» tab shows the stations
   with their names and reception quality.
6. Choose the stations with a quality of 80% or more and write a job which listens
   to them all the time, see the first example below.

## The page

| Tab | Contents |
|---|---|
| «Сейчас» (now) | The running job, the reception of the current stations, buttons to start and stop jobs |
| «Песни» (songs) | Songs, the number of plays and their time, CSV download |
| «Станции» (stations) | All stations found, their level, quality and last text |
| «История» (history) | All received names, texts and songs with filters |
| «Журнал» (log) | The last 500 log lines, the last runs of jobs, recorded files, download and upload of the database |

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

### Examples

Collect the songs of one station without pauses:

```yaml
jobs:
  - name: songs
    schedule: "@startup"
    priority: -1          # other jobs may interrupt it, then it continues
    steps:
      - watch: {stations: [102.3], gain: best}
```

Two stations far from each other, a minute each:

```yaml
      - watch: {stations: [88.5, 102.3], mode: rotate, dwell: 60s, gain: best}
```

A song lasts longer than the pause, so most of them are still found. Stations within
2 MHz do not need to take turns.

Survey the band every morning:

```yaml
  - name: survey
    schedule: "0 6 * * *"
    priority: 5
    steps:
      - scan: {}
      - rds: {dwell: 30s}
```

After moving the antenna, measure the gain again and compare the quality in the log:

```yaml
  - name: place_test
    steps:
      - rds: {stations: [88.5, 102.3], dwell: 30s, gain: tune}
```

A running job keeps its old settings after «Перечитать jobs.yaml»: stop it and start
it again.

## Songs

![Songs with the number of plays](https://raw.githubusercontent.com/pessom/hass-addons/main/docs/images/sdr-scan-songs.png)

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

## The dongle stops responding

Sometimes a dongle accepts commands but sends no data («нет данных от приёмника»),
for example when it was interrupted while streaming. The add-on resets it over USB,
and `watch` tries again after 10 seconds, then with a growing pause of at most
5 minutes. If the reset does not help, unplug the dongle and plug it back in: the
job continues by itself. With several dongles set `device` to the serial number,
otherwise the add-on does not know which one to reset.

## Troubleshooting

| Problem | What to do |
|---|---|
| `No supported devices found` | Check that the dongle is plugged in and visible in **Settings → System → Hardware**. |
| `usb_claim_interface error` | Another program uses the dongle. Stop it, e.g. RTL-SDR TCP Server. |
| «приёмник завис» | See above: the add-on resets the dongle; if it does not help, replug it. |
| The station has a name but no songs | Many stations send songs only at times or never. Look at its texts in «История»: only what the station sends can be shown. |
| Low quality | Move the antenna and run a job with `gain: tune`. Too much gain near strong stations is as bad as too little. |
| Many stations without RDS after a scan | Strong stations produce false ones. They are left out after three surveys; raise `threshold_db` to find fewer. |
| The page looks old after an update | Reload it in the browser. |

When you open an [issue](https://github.com/pessom/hass-addons/issues), add the lines
of the «Журнал» tab.

## Limitations

- The dongle receives about 2 MHz at once: distant stations take turns.
- Songs are known only when the station sends them in RDS. There is no recognition by sound.
- The page and the log messages are in Russian.

## Data

The history and the songs are in a SQLite database in the add-on data, `jobs.yaml` and
the recordings of the `record` step are in the add-on config folder. They survive
restarts and updates and are included in backups; the add-on is stopped while a backup
is made. Delete recordings you do not need: they make backups large.

### Moving to another installation

Home Assistant treats the same add-on from another repository URL or branch as a
different one with its own data. To move:

1. Update both add-ons to the same version.
2. In the old one open «Журнал» → «База данных» and press «Скачать базу».
3. Copy `jobs.yaml` and note the options, then stop the old add-on: the dongle can
   serve only one.
4. Start the new add-on, put `jobs.yaml` into its config folder, set the options.
5. Press «Загрузить базу…» there, choose the file and restart the add-on.

The uploaded database **replaces** the current one. The replaced database is kept as
`previous.db` in the add-on data until the next upload. Files of the `record` step are
not moved.

The page is available only through Home Assistant (ingress), the add-on opens no ports.

## How it works

`rtl_sdr` captures a 2.4 MHz window, `sdr-core` (Rust) separates and demodulates its
stations and decodes their RDS, and a Python application runs the jobs, puts texts
and songs together and stores them. Details for developers are in
[DEVELOPMENT.md](https://github.com/pessom/hass-addons/blob/main/sdr_scan_hass/DEVELOPMENT.md).
