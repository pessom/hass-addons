<!-- https://developers.home-assistant.io/docs/add-ons/presentation#keeping-a-changelog -->

## 0.3.0-ha7

- The database can be downloaded and uploaded on the «Журнал» tab: the songs, the history and the stations can be moved to another installation, e.g. when the repository URL has changed

## 0.3.0-ha6

- Documentation: quick start, examples of jobs, troubleshooting, limitations; a separate description for developers
- Icon and logo

## 0.3.0-ha5

- The list of songs can be limited to the last day, 7 or 30 days, e.g. to see the most played ones
- A click on a song shows when it was played, links find it on YouTube and Spotify

## 0.3.0-ha4

- List of songs with the number of plays, search and CSV download; songs are kept without a time limit, those received earlier are taken from the history
- The page is divided into tabs: now and jobs, songs, stations, history, log

## 0.3.0-ha3

- When the dongle accepts commands but sends no data, it is reset over USB
- `watch` is not stopped by receiver failures any more: it tries again with a growing pause, at most 5 minutes
- The page and the log advise to replug the dongle when the reset does not help

## 0.3.0-ha2

- `redsea`, its libraries and the `decoder` option are removed: RDS is always decoded by `sdr-core`

## 0.3.0-ha1

- Own RDS decoder in `sdr-core` for weak stations: on recordings of real stations it received up to three times as many blocks as `redsea`
- `decoder: redsea` returns to the previous decoder

## 0.2.0-ha6

- Songs are recognised in plain radio texts such as `On air: … - …` and `Station | … - …`
- `stations: found` and `saved` also include the stations whose RDS was received during the last 30 days, and leave out frequencies without RDS in three surveys in a row; those are checked again once a week
- New `record` step: saves the demodulated signal of stations as a WAV file, which can be downloaded from the page

## 0.2.0-ha5

- The artist is taken from the radio text when the station marks only the title of the song
- The names shown by a station are counted across job runs, so the name of a station with a scrolling text gets more accurate with time
- Incomplete names and texts are marked in the survey log

## 0.2.0-ha4

- `gain: best` continues beyond 20 and 40 dB while the reception improves
- With `gain: best` in the options a `scan` uses 30 dB instead of `auto`, which overloads the tuner and finds false stations
- The name of a station with a scrolling text is chosen better, and names without letters and digits are ignored
- A scrolling text starts with the name of the station when the radio text does
- The survey log shows the confirmed text instead of the latest one with errors

## 0.2.0-ha3

- Scrolling station names, by words or by letters, are assembled into one text and stored in the history as «бегущая строка»; the name shown most often stays the name of the station

## 0.2.0-ha2

- `gain: best`: the gain with the best RDS reception is measured for every window (about 40 seconds) and remembered for a week; `gain: tune` in a step measures it again
- Fix: a station that changes its name on air no longer gets a name mixed from two different ones
- Fix: switching between windows could take 3 seconds longer, with a false "sdr-core не завершился сам" warning

## 0.2.0-ha1

- Wideband reception: all stations within 2 MHz are received at once by the new `sdr-core` program written in Rust, so a survey needs fewer retunes
- `mode: parallel` in the `watch` step: all stations must fit in one window and are received without gaps; `rotate` switches between windows
- The page shows every station that is being received
- `receiver: classic` returns to one station at a time

## 0.1.0-ha4

- Names and texts are accepted when every character was received twice in a row, programme type and traffic announcements when repeated three times: no more false data on a weak signal
- A text received only once during a survey is stored as not confirmed; records of the previous versions are marked the same way
- Incomplete names and texts are shown in the list of stations
- `gain` in the `scan`, `rds` and `watch` steps: compare gains without restarting the add-on

## 0.1.0-ha3

- Fix: after an update the browser could keep the old page script and show "Загрузка…" forever
- Greek RDS texts sent in cp1253 are detected and decoded; `charset: cp1253` selects it for a job

## 0.1.0-ha2

- Current activity on the page: job, step, station, time left, RDS reception quality and the name and text as they are being received
- Log on the page, with a summary for every station visited
- Station code (PI) and RDS reception quality in the list of stations

## 0.1.0-ha1

- First release: job scheduler for RTL-SDR dongles, including RTL-SDR Blog V4
- FM band scan, RDS survey of the stations found and continuous watching of chosen stations
- Jobs in `jobs.yaml`: cron schedule, start on boot, duration and priority
- History of songs and radio texts, stations and job runs in the Home Assistant sidebar
- Cyrillic RDS texts sent in cp1251 are detected and decoded
