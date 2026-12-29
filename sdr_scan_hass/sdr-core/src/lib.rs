//! Разделяет широкополосный сигнал RTL-SDR на FM-станции.
//!
//! Для каждой станции: полосовой фильтр с прореживанием в 7 раз и сдвигом к
//! нулевой частоте, канальный фильтр, FM-демодуляция на 342 кГц и прореживание до 171 кГц.
//! Полосы 342 кГц хватает на всё отклонение частоты, а канальный фильтр подавляет
//! соседние станции, которые на FM бывают всего в 200 кГц.

use std::f64::consts::PI;

pub mod rds;

pub const INPUT_RATE: u32 = 2_394_000;
pub const OUTPUT_RATE: u32 = 171_000;
const FIRST_FACTOR: usize = 7;
const SECOND_FACTOR: usize = 2;
const CHANNEL_RATE: f64 = INPUT_RATE as f64 / FIRST_FACTOR as f64;
/// Дальше от центра фильтр приёмника уже ослабляет сигнал.
pub const MAX_OFFSET: f64 = 1_080_000.0;
/// Отклонение 75 кГц даёт половину шкалы: остаётся запас на перемодуляцию.
const GAIN: f32 = (16384.0 * CHANNEL_RATE / (2.0 * PI * 75_000.0)) as f32;

/// Функция Бесселя для окна Кайзера.
fn bessel_i0(x: f64) -> f64 {
    let (mut sum, mut term, mut k) = (1.0, 1.0, 1.0);
    while term > sum * 1e-12 {
        term *= (x / (2.0 * k)).powi(2);
        sum += term;
        k += 1.0;
    }
    sum
}

/// Фильтр нижних частот: усиление 1, подавление около 70 дБ за частотой `stop`.
pub fn low_pass(rate: f64, pass: f64, stop: f64) -> Vec<f32> {
    let attenuation = 70.0;
    let beta = 0.1102 * (attenuation - 8.7);
    let width = 2.0 * PI * (stop - pass) / rate;
    let half = ((attenuation - 7.95) / (2.285 * width) / 2.0).ceil() as i64;
    let cutoff = (pass + stop) / rate; // удвоенная частота среза в долях частоты дискретизации
    let taps: Vec<f64> = (-half..=half)
        .map(|n| {
            let n = n as f64;
            let sinc = if n == 0.0 { cutoff } else { (PI * cutoff * n).sin() / (PI * n) };
            let edge = n / half as f64;
            sinc * bessel_i0(beta * (1.0 - edge * edge).max(0.0).sqrt()) / bessel_i0(beta)
        })
        .collect();
    let sum: f64 = taps.iter().sum();
    taps.iter().map(|t| (t / sum) as f32).collect()
}

/// Скалярное произведение по 8 дорожкам, чтобы компилятор применил SIMD.
fn dot(a: &[f32], b: &[f32]) -> f32 {
    let mut lanes = [0f32; 8];
    let (a8, b8) = (a.chunks_exact(8), b.chunks_exact(8));
    let tail: f32 = a8.remainder().iter().zip(b8.remainder()).map(|(x, y)| x * y).sum();
    for (x, y) in a8.zip(b8) {
        for i in 0..8 {
            lanes[i] += x[i] * y[i];
        }
    }
    lanes.iter().sum::<f32>() + tail
}

struct Decimator {
    taps: Vec<f32>,
    factor: usize,
    buffer: Vec<f32>,
}

impl Decimator {
    fn new(taps: Vec<f32>, factor: usize) -> Self {
        assert!(taps.len() >= factor);
        Self { buffer: vec![0.0; taps.len() - 1], taps, factor }
    }

    fn process(&mut self, input: &[f32], output: &mut Vec<f32>) {
        output.clear();
        self.buffer.extend_from_slice(input);
        let mut position = 0;
        while position + self.taps.len() <= self.buffer.len() {
            output.push(dot(&self.buffer[position..position + self.taps.len()], &self.taps));
            position += self.factor;
        }
        self.buffer.drain(..position);
    }
}

/// Первый каскад: фильтр уже сдвинут на частоту станции, поэтому умножать на
/// несущую нужно только прореженные отсчёты, а не весь входной поток.
struct Tuner {
    taps_re: Vec<f32>,
    taps_im: Vec<f32>,
    re: Vec<f32>,
    im: Vec<f32>,
    rotor: (f64, f64),
    step: (f64, f64),
}

impl Tuner {
    fn new(taps: &[f32], offset: f64) -> Self {
        let angle = -2.0 * PI * offset / INPUT_RATE as f64;
        let turn = angle * FIRST_FACTOR as f64;
        let carrier = |n: usize| angle * n as f64;
        Self {
            taps_re: taps.iter().enumerate().map(|(n, &t)| (t as f64 * carrier(n).cos()) as f32).collect(),
            taps_im: taps.iter().enumerate().map(|(n, &t)| (t as f64 * carrier(n).sin()) as f32).collect(),
            re: vec![0.0; taps.len() - 1],
            im: vec![0.0; taps.len() - 1],
            rotor: (1.0, 0.0),
            step: (turn.cos(), turn.sin()),
        }
    }

    fn process(&mut self, re: &[f32], im: &[f32], output: &mut Pair) {
        output.re.clear();
        output.im.clear();
        self.re.extend_from_slice(re);
        self.im.extend_from_slice(im);
        let (length, mut position) = (self.taps_re.len(), 0);
        while position + length <= self.re.len() {
            let (i, q) = (&self.re[position..position + length], &self.im[position..position + length]);
            let x = (dot(i, &self.taps_re) - dot(q, &self.taps_im)) as f64;
            let y = (dot(i, &self.taps_im) + dot(q, &self.taps_re)) as f64;
            let (c, s) = self.rotor;
            output.re.push((x * c - y * s) as f32);
            output.im.push((x * s + y * c) as f32);
            self.rotor = (c * self.step.0 - s * self.step.1, c * self.step.1 + s * self.step.0);
            position += FIRST_FACTOR;
        }
        self.re.drain(..position);
        self.im.drain(..position);
        // Округления не должны накапливаться за часы работы
        let size = self.rotor.0.hypot(self.rotor.1);
        self.rotor = (self.rotor.0 / size, self.rotor.1 / size);
    }
}

#[derive(Default)]
struct Pair {
    re: Vec<f32>,
    im: Vec<f32>,
}

/// Приём одной станции. Состояние сохраняется между блоками.
pub struct Station {
    tuner: Tuner,
    channel: [Decimator; 2],
    audio: Decimator,
    previous: (f32, f32),
    coarse: Pair,
    narrow: Pair,
    phase: Vec<f32>,
    pub output: Vec<f32>,
}

impl Station {
    /// `offset` - расстояние станции от центра окна в герцах.
    pub fn new(offset: f64) -> Self {
        let first = low_pass(INPUT_RATE as f64, 110_000.0, CHANNEL_RATE - 110_000.0);
        let channel = low_pass(CHANNEL_RATE, 85_000.0, 125_000.0);
        let audio = low_pass(CHANNEL_RATE, 60_500.0, OUTPUT_RATE as f64 - 60_500.0);
        Self {
            tuner: Tuner::new(&first, offset),
            channel: [Decimator::new(channel.clone(), 1), Decimator::new(channel, 1)],
            audio: Decimator::new(audio, SECOND_FACTOR),
            previous: (1.0, 0.0),
            coarse: Pair::default(),
            narrow: Pair::default(),
            phase: Vec::new(),
            output: Vec::new(),
        }
    }

    /// Обрабатывает блок и кладёт результат в `output`.
    pub fn process(&mut self, re: &[f32], im: &[f32]) {
        self.tuner.process(re, im, &mut self.coarse);
        self.channel[0].process(&self.coarse.re, &mut self.narrow.re);
        self.channel[1].process(&self.coarse.im, &mut self.narrow.im);

        self.phase.clear();
        let mut previous = self.previous;
        for (&i, &q) in self.narrow.re.iter().zip(&self.narrow.im) {
            let re = i * previous.0 + q * previous.1;
            let im = q * previous.0 - i * previous.1;
            self.phase.push(im.atan2(re) * GAIN);
            previous = (i, q);
        }
        self.previous = previous;
        self.audio.process(&self.phase, &mut self.output);
    }
}

/// Переводит байты приёмника (I, Q, I, Q, ...) в два массива отсчётов.
pub fn unpack(bytes: &[u8], re: &mut Vec<f32>, im: &mut Vec<f32>) {
    re.clear();
    im.clear();
    for pair in bytes.chunks_exact(2) {
        re.push((pair[0] as f32 - 127.5) / 127.5);
        im.push((pair[1] as f32 - 127.5) / 127.5);
    }
}

/// Записывает отсчёты станций вперемежку, как их ждёт `redsea --channels`.
pub fn interleave(stations: &[Station], output: &mut Vec<u8>) {
    output.clear();
    let length = stations.iter().map(|s| s.output.len()).min().unwrap_or(0);
    for index in 0..length {
        for station in stations {
            let sample = station.output[index].clamp(-32768.0, 32767.0) as i16;
            output.extend_from_slice(&sample.to_le_bytes());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Станция с тоном `tone` и девиацией `deviation`.
    fn add(re: &mut [f32], im: &mut [f32], offset: f64, tone: f64, deviation: f64, level: f64) {
        for (n, (i, q)) in re.iter_mut().zip(im.iter_mut()).enumerate() {
            let t = n as f64 / INPUT_RATE as f64;
            let phase = 2.0 * PI * offset * t + deviation / tone * (2.0 * PI * tone * t).sin();
            *i += (level * phase.cos()) as f32;
            *q += (level * phase.sin()) as f32;
        }
    }

    /// Амплитуда тона в сигнале.
    fn tone_level(samples: &[f32], tone: f64) -> f64 {
        let (mut re, mut im) = (0.0, 0.0);
        for (n, &x) in samples.iter().enumerate() {
            let angle = 2.0 * PI * tone * n as f64 / OUTPUT_RATE as f64;
            re += x as f64 * angle.cos();
            im += x as f64 * angle.sin();
        }
        2.0 * re.hypot(im) / samples.len() as f64
    }

    fn receive(offset: f64, re: &[f32], im: &[f32], block: usize) -> Vec<f32> {
        let mut station = Station::new(offset);
        let mut result = Vec::new();
        for (i, q) in re.chunks(block).zip(im.chunks(block)) {
            station.process(i, q);
            result.extend_from_slice(&station.output);
        }
        result
    }

    #[test]
    fn deviation_gives_expected_level() {
        let mut re = vec![0f32; 239_400];
        let mut im = re.clone();
        add(&mut re, &mut im, -700_000.0, 10_000.0, 75_000.0, 0.5);
        let audio = receive(-700_000.0, &re, &im, 239_400);
        assert_eq!(audio.len(), 17_100);
        let level = tone_level(&audio[200..200 + 15_390], 10_000.0);
        assert!((level - 16384.0).abs() < 500.0, "{level}");
    }

    #[test]
    fn stronger_neighbour_is_rejected() {
        // Сосед в 200 кГц и на 20 дБ сильнее; слабый тон 57 кГц, как у RDS.
        let mut re = vec![0f32; 239_400];
        let mut im = re.clone();
        add(&mut re, &mut im, 300_000.0, 57_000.0, 4_000.0, 0.05);
        add(&mut re, &mut im, 500_000.0, 3_000.0, 40_000.0, 0.5);
        let audio = receive(300_000.0, &re, &im, 239_400);
        let part = &audio[200..200 + 15_390];
        let level = tone_level(part, 57_000.0);
        assert!((level - 16384.0 * 4.0 / 75.0).abs() < 90.0, "{level}");
        assert!(tone_level(part, 3_000.0) < level / 10.0);
    }

    #[test]
    fn result_does_not_depend_on_block_size() {
        let mut re = vec![0f32; 40_000];
        let mut im = re.clone();
        add(&mut re, &mut im, 123_456.0, 5_000.0, 50_000.0, 0.5);
        let whole = receive(123_456.0, &re, &im, 40_000);
        for block in [1, 13, 4096] {
            let parts = receive(123_456.0, &re, &im, block);
            assert_eq!(whole.len(), parts.len());
            assert!(whole.iter().zip(&parts).all(|(a, b)| (a - b).abs() < 1.0), "{block}");
        }
    }

    #[test]
    fn filter_shape() {
        let taps = low_pass(CHANNEL_RATE, 85_000.0, 125_000.0);
        let response = |frequency: f64| {
            let (mut re, mut im) = (0.0, 0.0);
            for (n, &t) in taps.iter().enumerate() {
                let angle = 2.0 * PI * frequency * n as f64 / CHANNEL_RATE;
                re += t as f64 * angle.cos();
                im += t as f64 * angle.sin();
            }
            20.0 * f64::hypot(re, im).log10()
        };
        assert!(response(0.0).abs() < 0.01 && response(85_000.0).abs() < 0.1);
        assert!(response(125_000.0) < -65.0 && response(165_000.0) < -65.0);
    }
}
