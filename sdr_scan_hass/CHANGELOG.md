<!-- https://developers.home-assistant.io/docs/add-ons/presentation#keeping-a-changelog -->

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
