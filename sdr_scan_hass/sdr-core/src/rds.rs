//! Декодер RDS для слабого сигнала.
//!
//! Поднесущая 57 кГц переносится на ноль и фильтруется согласованным фильтром,
//! 16 отсчётов на символ. Квадрат сигнала не зависит от данных, поэтому по нему
//! находятся сдвиг частоты, фаза и такт. Всё это оценивается с задержкой около
//! секунды: будущие символы уточняют оценку для текущих. Ошибки исправляются с учётом
//! надёжности каждого символа, а решётка групп ищется по блокам без ошибок.

use crate::{dot, low_pass, OUTPUT_RATE};
use std::collections::VecDeque;
use std::f64::consts::PI;

const SUBCARRIER: f64 = 57_000.0;
const FACTOR: usize = 9;
const RATE: f64 = OUTPUT_RATE as f64 / FACTOR as f64;
/// Отсчётов на символ.
const PHASES: usize = 16;
/// Символов в блоке, по которому накапливается квадрат сигнала. От него зависит
/// диапазон поиска: ±18 Гц. У реальных станций встречается сдвиг около 10 Гц.
const SPAN: usize = 16;
/// Блоков для поиска частоты (3,4 с), для фазы и такта (по 0,5 с в обе стороны), задержка решения.
const HISTORY: usize = 256;
const SMOOTH: usize = 36;
const DELAY: usize = 90;
const SEARCH_EVERY: usize = 32;
const BINS: usize = 1024;
/// Полный перебор частот делается раз в столько поисков, а между ними - только рядом с найденной.
const FULL_SEARCH: usize = 8;
/// Символов по обе стороны для оценки шума.
const NOISE: usize = 48;

const GROUP: usize = 104;
const BLOCK: usize = 26;
/// Групп в окне, по которому проверяется решётка.
const WINDOW: usize = 40;
/// Предел суммарной надёжности исправленных символов и отрыв от следующего варианта.
const MAX_COST: f32 = 2.5;
const MIN_GAP: f32 = 0.7;
const DOUBTFUL: usize = 10;

#[derive(Clone, Copy, Default)]
struct Complex {
    re: f64,
    im: f64,
}

impl Complex {
    fn turn(angle: f64) -> Self {
        Self { re: angle.cos(), im: angle.sin() }
    }
    fn mul(self, other: Self) -> Self {
        Self { re: self.re * other.re - self.im * other.im, im: self.re * other.im + self.im * other.re }
    }
    fn add(self, other: Self) -> Self {
        Self { re: self.re + other.re, im: self.im + other.im }
    }
    fn power(self) -> f64 {
        self.re * self.re + self.im * self.im
    }
}

/// Переносит поднесущую на ноль и прореживает до 16 отсчётов на символ.
struct Mixer {
    taps_re: Vec<f32>,
    taps_im: Vec<f32>,
    buffer: Vec<f32>,
}

impl Mixer {
    fn new() -> Self {
        let taps = low_pass(OUTPUT_RATE as f64, 2_400.0, RATE - 2_400.0);
        let angle = |n: usize| -2.0 * PI * SUBCARRIER * n as f64 / OUTPUT_RATE as f64;
        Self {
            taps_re: taps.iter().enumerate().map(|(n, &t)| (t as f64 * angle(n).cos()) as f32).collect(),
            taps_im: taps.iter().enumerate().map(|(n, &t)| (t as f64 * angle(n).sin()) as f32).collect(),
            buffer: vec![0.0; taps.len() - 1],
        }
    }

    fn process(&mut self, input: &[f32], re: &mut Vec<f32>, im: &mut Vec<f32>) {
        // 57 кГц - ровно треть частоты дискретизации, и за 9 отсчётов фаза делает 3 оборота,
        // поэтому поворачивать результат не нужно.
        self.buffer.extend_from_slice(input);
        let (length, mut position) = (self.taps_re.len(), 0);
        while position + length <= self.buffer.len() {
            let part = &self.buffer[position..position + length];
            re.push(dot(part, &self.taps_re));
            im.push(dot(part, &self.taps_im));
            position += FACTOR;
        }
        self.buffer.drain(..position);
    }
}

/// Согласованный фильтр двухфазного символа: спектр cos(πfT/4) до 2/T.
fn matched_filter() -> Vec<f32> {
    let symbol = PHASES as f64;
    let pulse = |t: f64| -> f64 {
        let steps = 400;
        let limit = 2.0 / symbol;
        (0..=steps)
            .map(|n| {
                let f = limit * n as f64 / steps as f64;
                let weight = if n == 0 || n == steps { 0.5 } else { 1.0 };
                weight * (PI * f * symbol / 4.0).cos() * (2.0 * PI * f * t).cos()
            })
            .sum::<f64>()
            / steps as f64
    };
    (-32..=32).map(|n| (pulse(n as f64 + symbol / 4.0) - pulse(n as f64 - symbol / 4.0)) as f32).collect()
}

/// На сколько отсчётов уходит такт за блок: он получен из той же частоты, что и несущая.
fn drift(turn: f64) -> f64 {
    let cycles = turn / 2.0 / (2.0 * PI);
    -cycles * PHASES as f64 / (SUBCARRIER / (RATE / PHASES as f64))
}

/// Складывает блоки, убирая вращение и уход такта относительно блока `center`.
fn combine<'a>(blocks: impl Iterator<Item = &'a [Complex; PHASES]>, turn: f64, center: f64) -> [Complex; PHASES] {
    let (step, drift) = (Complex::turn(-turn), drift(turn));
    let mut rotor = Complex::turn(turn * center);
    let mut sums = [Complex::default(); PHASES];
    for (n, block) in blocks.enumerate() {
        let shift = ((n as f64 - center) * drift).round().rem_euclid(PHASES as f64) as usize;
        for (phase, sum) in sums.iter_mut().enumerate() {
            *sum = sum.add(block[(phase + shift) % PHASES].mul(rotor));
        }
        rotor = rotor.mul(step);
    }
    sums
}

/// Символ: знак несёт данные, величина - надёжность в единицах шума.
type Symbols = VecDeque<f32>;

/// Находит частоту, фазу и такт и выдаёт мягкие символы.
struct Tracker {
    mixer: Mixer,
    filter: Vec<f32>,
    raw: [Vec<f32>; 2],
    /// Отфильтрованный сигнал, начиная с блока `first`.
    re: Vec<f32>,
    im: Vec<f32>,
    first: usize,
    /// Сумма квадратов по блокам и фазам такта, начиная с блока `first_square`.
    squares: VecDeque<[Complex; PHASES]>,
    first_square: usize,
    /// Следующий блок, для которого нужны символы.
    next: usize,
    /// Поворот квадрата сигнала за блок.
    turn: f64,
    found: bool,
    searched: usize,
    searches: usize,
    phase: f64,
    timing: f64,
    /// Положение следующего символа.
    position: f64,
    /// Символы до деления на шум: синфазная и квадратурная части.
    pending: VecDeque<(f32, f32)>,
    before: usize,
    pub output: Vec<f32>,
}

impl Tracker {
    fn new() -> Self {
        let filter = matched_filter();
        Self {
            mixer: Mixer::new(),
            raw: [vec![0.0; filter.len() - 1], vec![0.0; filter.len() - 1]],
            filter,
            re: Vec::new(),
            im: Vec::new(),
            first: 0,
            squares: VecDeque::new(),
            first_square: 0,
            next: 0,
            turn: 0.0,
            found: false,
            searched: 0,
            searches: 0,
            phase: 0.0,
            timing: 0.0,
            position: 0.0,
            pending: VecDeque::new(),
            before: 0,
            output: Vec::new(),
        }
    }

    fn end_square(&self) -> usize {
        self.first_square + self.squares.len()
    }

    fn process(&mut self, input: &[f32]) {
        let [re, im] = &mut self.raw;
        self.mixer.process(input, re, im);
        let length = self.filter.len();
        let count = (re.len() + 1).saturating_sub(length);
        for n in 0..count {
            self.re.push(dot(&re[n..n + length], &self.filter));
            self.im.push(dot(&im[n..n + length], &self.filter));
        }
        re.drain(..count);
        im.drain(..count);

        let size = SPAN * PHASES;
        while (self.end_square() - self.first + 1) * size <= self.re.len() {
            let start = (self.end_square() - self.first) * size;
            let mut sums = [Complex::default(); PHASES];
            for n in 0..size {
                let (i, q) = (self.re[start + n] as f64, self.im[start + n] as f64);
                let sum = &mut sums[n % PHASES];
                sum.re += i * i - q * q;
                sum.im += 2.0 * i * q;
            }
            self.squares.push_back(sums);
            if self.end_square() >= self.next + DELAY + 2 {
                self.advance();
            }
        }
    }

    /// Досчитывает хвост, когда поток закончился.
    fn finish(&mut self) {
        while self.next + 2 < self.end_square() {
            self.advance();
        }
        self.normalize(true);
    }

    /// Ищет сдвиг частоты: по нему сумма квадратов вращается равномерно.
    fn search(&mut self) {
        let from = self.end_square().saturating_sub(HISTORY).max(self.first_square) - self.first_square;
        let power = |turn: f64| -> f64 {
            combine(self.squares.range(from..), turn, 0.0).iter().map(|s| s.power()).sum()
        };
        let bin = 2.0 * PI / BINS as f64;
        let (mut best, mut most) = (self.turn, if self.found { 1.3 * power(self.turn) } else { 0.0 });
        // Пока история коротка, оценка ещё грубая
        let full = self.searches % FULL_SEARCH == 0 || self.next < HISTORY;
        self.searches += 1;
        for n in 0..if full { BINS } else { 0 } {
            let turn = (n as f64 - BINS as f64 / 2.0) * bin;
            let value = power(turn);
            if value > most {
                (best, most) = (turn, value);
            }
        }
        // Уточнение: у выбранной частоты сдвиг между бинами заметно ослабляет сумму
        let mut step = bin / 2.0;
        most = power(best);
        for _ in 0..5 {
            for turn in [best - step, best + step] {
                let value = power(turn);
                if value > most {
                    (best, most) = (turn, value);
                }
            }
            step /= 2.0;
        }
        self.turn = best;
        self.found = true;
    }

    /// Выдаёт символы блока `next`.
    fn advance(&mut self) {
        if !self.found || self.next >= self.searched + SEARCH_EVERY {
            self.search();
            self.searched = self.next;
        }
        let low = self.next.saturating_sub(SMOOTH).max(self.first_square);
        let high = (self.next + SMOOTH + 1).min(self.end_square());
        let range = low - self.first_square..high - self.first_square;
        let sums = combine(self.squares.range(range), self.turn, (self.next - low) as f64);
        // Такт: положение максимума по первой гармонике
        let mut harmonic = Complex::default();
        for (n, sum) in sums.iter().enumerate() {
            let size = sum.power().sqrt();
            let angle = 2.0 * PI * n as f64 / PHASES as f64;
            harmonic = harmonic.add(Complex { re: size * angle.cos(), im: size * angle.sin() });
        }
        let rough = harmonic.im.atan2(harmonic.re) / (2.0 * PI) * PHASES as f64;
        // Рядом с ним - вершина самой кривой, с уточнением по параболе
        let height = |n: i64| sums[n.rem_euclid(PHASES as i64) as usize].power().sqrt();
        let near_rough = rough.round() as i64 - 2..=rough.round() as i64 + 2;
        let top = near_rough.max_by(|&a, &b| height(a).total_cmp(&height(b))).unwrap_or(0);
        let (left, middle, right) = (height(top - 1), height(top), height(top + 1));
        let bend = left - 2.0 * middle + right;
        let timing = top as f64 + if bend < 0.0 { (0.5 * (left - right) / bend).clamp(-0.5, 0.5) } else { 0.0 };
        let phases = PHASES as f64;
        let near = |value: f64, target: f64, period: f64| value + ((target - value) / period).round() * period;
        let timing = if self.next == 0 { timing.rem_euclid(phases) } else { near(timing, self.timing, phases) };
        let sum = sums[(timing.round() as i64).rem_euclid(PHASES as i64) as usize];
        let start_phase = if self.next == 0 { 0.0 } else { self.phase };
        let phase = near(sum.im.atan2(sum.re) / 2.0, start_phase, PI);
        if self.next == 0 {
            self.position = timing;
        }

        // Символы от середины предыдущего блока до середины этого не разрываются:
        // положение следующего символа считается непрерывно и лишь подтягивается к такту.
        let drift = drift(self.turn);
        let size = (SPAN * PHASES) as f64;
        let end = (self.next + 1) as f64 * size;
        let base = (self.first * SPAN * PHASES) as f64;
        while self.position < end {
            let at = self.position - base;
            let index = at.floor();
            let part = (at - index) as f32;
            let index = index.max(0.0) as usize;
            if index + 1 >= self.re.len() {
                break;
            }
            let i = self.re[index] * (1.0 - part) + self.re[index + 1] * part;
            let q = self.im[index] * (1.0 - part) + self.im[index + 1] * part;
            let place = (self.position - self.next as f64 * size) / size - 0.5;
            let (s, c) = (-(phase + self.turn / 2.0 * place)).sin_cos();
            let (s, c) = (s as f32, c as f32);
            self.pending.push_back((i * c - q * s, i * s + q * c));
            let expected = near(timing + drift * place, self.position, phases);
            self.position += phases + drift / SPAN as f64 + 0.05 * (expected - self.position);
        }
        self.timing = timing + drift;
        self.phase = phase + self.turn / 2.0;
        self.next += 1;
        self.normalize(false);
        self.forget();
    }

    /// Делит символы на местный уровень шума, который виден в квадратурной части.
    fn normalize(&mut self, last: bool) {
        while self.before < self.pending.len() && (last || self.pending.len() > self.before + NOISE) {
            let high = (self.before + NOISE + 1).min(self.pending.len());
            let low = self.before.saturating_sub(NOISE);
            let sum: f32 = self.pending.range(low..high).map(|(_, q)| q * q).sum();
            let noise = (sum / (high - low) as f32).sqrt().max(1e-6);
            self.output.push(self.pending[self.before].0 / noise);
            if self.before == NOISE {
                self.pending.pop_front();
            } else {
                self.before += 1;
            }
        }
    }

    fn forget(&mut self) {
        while self.first_square + HISTORY + DELAY < self.next + DELAY {
            self.squares.pop_front();
            self.first_square += 1;
        }
        let keep = self.next.saturating_sub(2);
        if keep > self.first + 128 {
            let size = (keep - self.first) * SPAN * PHASES;
            self.re.drain(..size);
            self.im.drain(..size);
            self.first = keep;
        }
    }
}

const fn syndrome(mut word: u32) -> u16 {
    let mut bit = 25;
    while bit >= 10 {
        if word >> bit & 1 == 1 {
            word ^= 0b101_1011_1001 << (bit - 10);
        }
        bit -= 1;
    }
    word as u16
}

/// Синдромы смещений: блок и допустимые для него варианты (у третьего их два).
const OFFSETS: [[u16; 2]; 4] = [[0x0FC, 0x0FC], [0x198, 0x198], [0x168, 0x350], [0x1B4, 0x1B4]];

/// Синдром после инверсии символа: он входит в два соседних бита.
fn flips() -> [u16; BLOCK + 1] {
    let mut result = [0; BLOCK + 1];
    for (n, flip) in result.iter_mut().enumerate() {
        if n > 0 {
            *flip ^= syndrome(1 << (BLOCK - n));
        }
        if n < BLOCK {
            *flip ^= syndrome(1 << (BLOCK - 1 - n));
        }
    }
    result
}

pub type Group = [Option<u16>; 4];

/// Собирает группы из мягких символов.
struct Blocks {
    flips: [u16; BLOCK + 1],
    symbols: Symbols,
    /// Номер первого символа в `symbols`.
    first: u64,
    word: u32,
    count: u64,
    /// Номера групп, где для данного сдвига решётки встретились блоки без ошибок.
    hits: Vec<VecDeque<u64>>,
    lattice: Option<usize>,
    /// Начало следующей невыданной группы.
    next: u64,
}

impl Blocks {
    fn new() -> Self {
        Self {
            flips: flips(),
            symbols: Symbols::new(),
            first: 0,
            word: 0,
            count: 0,
            hits: vec![VecDeque::new(); GROUP],
            lattice: None,
            next: 0,
        }
    }

    /// Блоков без ошибок за последние `groups` групп.
    fn recent(&self, lattice: usize, groups: usize) -> usize {
        let from = (self.count / GROUP as u64).saturating_sub(groups as u64);
        self.hits[lattice].iter().rev().take_while(|&&group| group >= from).count()
    }

    /// В шуме такое число совпадений на одном сдвиге почти невозможно.
    fn is_locked(&self, lattice: usize) -> bool {
        [(2, 3), (10, 5), (25, 6), (WINDOW, 7)].iter().any(|&(groups, hits)| self.recent(lattice, groups) >= hits)
    }

    fn push(&mut self, symbol: f32, output: &mut Vec<Group>) {
        let previous = self.symbols.back().copied().unwrap_or(1.0);
        self.symbols.push_back(symbol);
        // Бит номер n передан разностью символов n и n + 1
        if self.first + self.symbols.len() as u64 > 1 {
            self.word = (self.word << 1 | u32::from(symbol.is_sign_negative() != previous.is_sign_negative())) & 0x3FF_FFFF;
            self.count += 1;
        }
        if self.count >= BLOCK as u64 {
            self.check();
        }
        self.emit(output);
        if self.symbols.len() > (WINDOW + 2) * GROUP {
            self.symbols.pop_front();
            self.first += 1;
        }
    }

    /// Проверяет, не закончился ли сейчас блок без ошибок.
    fn check(&mut self) {
        let (found, start) = (syndrome(self.word), self.count - BLOCK as u64);
        for (block, offsets) in OFFSETS.iter().enumerate() {
            if !offsets.contains(&found) {
                continue;
            }
            let lattice = ((start + GROUP as u64 - (block * BLOCK) as u64) % GROUP as u64) as usize;
            let group = self.count / GROUP as u64;
            let hits = &mut self.hits[lattice];
            hits.push_back(group);
            while hits.front().is_some_and(|&g| g + (WINDOW as u64) < group) {
                hits.pop_front();
            }
            let better = match self.lattice {
                None => true,
                Some(current) => {
                    current != lattice && self.recent(lattice, WINDOW / 4) > 2 * self.recent(current, WINDOW / 4)
                }
            };
            if better && self.is_locked(lattice) {
                // Группы, пришедшие до захвата, тоже ещё можно разобрать
                let earliest = self.hits[lattice].front().map_or(0, |&g| g.saturating_sub(1) * GROUP as u64);
                let from = earliest.max(self.first).max(self.next);
                self.next = from + (lattice as u64 + GROUP as u64 - from % GROUP as u64) % GROUP as u64;
                self.lattice = Some(lattice);
            }
        }
    }

    fn emit(&mut self, output: &mut Vec<Group>) {
        while let Some(lattice) = self.lattice {
            if self.next + GROUP as u64 > self.count {
                return;
            }
            if self.recent(lattice, WINDOW) < 3 {
                self.lattice = None;
                return;
            }
            let start = (self.next - self.first) as usize;
            let mut group: Group = [None; 4];
            for (block, value) in group.iter_mut().enumerate() {
                *value = self.decode(start + block * BLOCK, &OFFSETS[block]);
            }
            if group.iter().any(Option::is_some) {
                output.push(group);
            }
            self.next += GROUP as u64;
        }
    }

    /// Ищет самое правдоподобное исправление: чем слабее символы, тем охотнее они меняются.
    fn decode(&self, start: usize, offsets: &[u16; 2]) -> Option<u16> {
        let symbols: [f32; BLOCK + 1] = std::array::from_fn(|n| self.symbols[start + n]);
        let word = |changed: &[usize]| {
            let negative = |n: usize| symbols[n].is_sign_negative() != changed.contains(&n);
            (1..=BLOCK).fold(0u32, |word, n| word << 1 | u32::from(negative(n) != negative(n - 1)))
        };
        let plain = word(&[]);
        let found = syndrome(plain);
        if offsets.contains(&found) {
            return Some((plain >> 10) as u16);
        }
        let mut order: [usize; BLOCK + 1] = std::array::from_fn(|n| n);
        order.sort_by(|&a, &b| symbols[a].abs().total_cmp(&symbols[b].abs()));
        let (mut best, mut second, mut change) = (f32::MAX, f32::MAX, ([0; 3], 0));
        let mut consider = |changed: &[usize]| {
            let left = changed.iter().fold(found, |value, &n| value ^ self.flips[n]);
            if !offsets.contains(&left) {
                return;
            }
            let cost: f32 = changed.iter().map(|&n| symbols[n].abs()).sum();
            if cost < best {
                second = best;
                best = cost;
                change.0[..changed.len()].copy_from_slice(changed);
                change.1 = changed.len();
            } else {
                second = second.min(cost);
            }
        };
        for (i, &a) in order.iter().enumerate() {
            consider(&[a]);
            if i >= DOUBTFUL {
                continue;
            }
            for (j, &b) in order.iter().enumerate().take(DOUBTFUL).skip(i + 1) {
                consider(&[a, b]);
                for &c in order.iter().take(DOUBTFUL).skip(j + 1) {
                    consider(&[a, b, c]);
                }
            }
        }
        let accepted = best <= MAX_COST && second - best >= MIN_GAP;
        accepted.then(|| (word(&change.0[..change.1]) >> 10) as u16)
    }
}

/// Приём RDS одной станции из сигнала MPX на 171 кГц.
pub struct Decoder {
    tracker: Tracker,
    blocks: Blocks,
}

impl Default for Decoder {
    fn default() -> Self {
        Self { tracker: Tracker::new(), blocks: Blocks::new() }
    }
}

impl Decoder {
    /// Принимает очередные отсчёты и добавляет в `output` готовые группы.
    pub fn process(&mut self, input: &[f32], output: &mut Vec<Group>) {
        self.tracker.process(input);
        self.collect(output);
    }

    pub fn finish(&mut self, output: &mut Vec<Group>) {
        self.tracker.finish();
        self.collect(output);
    }

    fn collect(&mut self, output: &mut Vec<Group>) {
        for symbol in std::mem::take(&mut self.tracker.output) {
            self.blocks.push(symbol, output);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const PLAIN: [u16; 4] = [0x0FC, 0x198, 0x168, 0x1B4];

    /// Группы с кодом станции 0x2289 и счётчиком, чтобы заметить любую ошибку.
    fn sent(count: usize) -> Vec<[u16; 4]> {
        (0..count as u16).map(|n| [0x2289, 0x0400 | n % 16, n.wrapping_mul(0x9E37), n ^ 0x5A5A]).collect()
    }

    /// MPX со сдвигом несущей `offset` Гц (такт сдвигается вместе с ней) и шумом.
    fn modulate(groups: &[[u16; 4]], offset: f64, noise: f64) -> Vec<f32> {
        let mut bits = Vec::new();
        for group in groups {
            for (&data, &check) in group.iter().zip(&PLAIN) {
                let word = (data as u32) << 10;
                let word = word | u32::from(syndrome(word) ^ check);
                bits.extend((0..BLOCK).rev().map(|n| word >> n & 1 == 1));
            }
        }
        let mut level = false;
        let levels: Vec<f64> = bits
            .iter()
            .map(|&bit| {
                level ^= bit;
                if level { 1.0 } else { -1.0 }
            })
            .collect();
        let carrier = SUBCARRIER + offset;
        let rate = OUTPUT_RATE as f64;
        let mut state = 88_172_645_463_325_252u64;
        let mut random = || {
            (0..12).fold(-6.0, |sum, _| {
                state ^= state << 13;
                state ^= state >> 7;
                state ^= state << 17;
                sum + (state >> 11) as f64 / (1u64 << 53) as f64
            })
        };
        let length = (levels.len() as f64 * 48.0 * rate / carrier) as usize;
        (0..length)
            .map(|n| {
                let cycles = n as f64 * carrier / rate;
                let place = cycles / 48.0;
                let value = levels[(place as usize).min(levels.len() - 1)] * (2.0 * PI * place).sin();
                (1000.0 * (value * (2.0 * PI * cycles + 0.7).cos() + noise * random())) as f32
            })
            .collect()
    }

    fn receive(signal: &[f32], chunk: usize) -> Vec<Group> {
        let (mut decoder, mut groups) = (Decoder::default(), Vec::new());
        for part in signal.chunks(chunk) {
            decoder.process(part, &mut groups);
        }
        decoder.finish(&mut groups);
        groups
    }

    /// Доля верно принятых блоков и число неверных.
    fn score(groups: &[Group], sent: &[[u16; 4]]) -> (f64, usize) {
        // Номер группы восстанавливается по последнему блоку
        let (mut good, mut bad) = (0, 0);
        for group in groups {
            let number = group[3].map(|d| (d ^ 0x5A5A) as usize).filter(|&n| n < sent.len());
            for (block, value) in group.iter().enumerate() {
                match (value, number) {
                    (Some(value), Some(n)) if *value == sent[n][block] => good += 1,
                    (Some(value), None) if block == 0 && *value == 0x2289 => good += 1,
                    (Some(_), Some(_)) => bad += 1,
                    _ => {}
                }
            }
        }
        (good as f64 / (4 * sent.len()) as f64, bad)
    }

    #[test]
    fn clean_signal_with_any_offset() {
        let sent = sent(80);
        for offset in [0.0, 2.9, -9.7, 12.0] {
            let groups = receive(&modulate(&sent, offset, 0.02), 8192);
            let (good, bad) = score(&groups, &sent);
            assert!(good > 0.95 && bad == 0, "{offset} Гц: {good} {bad}");
        }
    }

    #[test]
    fn weak_signal() {
        let sent = sent(200);
        let (good, bad) = score(&receive(&modulate(&sent, -3.0, 2.6), 8192), &sent);
        assert!(good > 0.8 && bad < 25, "{good} {bad}");
    }

    #[test]
    fn noise_gives_no_groups() {
        let signal: Vec<f32> = modulate(&sent(500), 0.0, 40.0);
        assert!(receive(&signal, 8192).is_empty());
    }

    #[test]
    fn result_does_not_depend_on_chunks() {
        let signal = modulate(&sent(60), 5.0, 1.5);
        let whole = receive(&signal, signal.len());
        for chunk in [997, 8192] {
            assert_eq!(whole, receive(&signal, chunk));
        }
    }

    #[test]
    fn returns_after_a_break() {
        let sent = sent(60);
        let mut signal = modulate(&sent, 1.0, 0.5);
        signal.extend(modulate(&[], 0.0, 1.0));
        signal.extend(std::iter::repeat_n(0.0, 5 * OUTPUT_RATE as usize + 77));
        let first = receive(&signal, 8192).len();
        signal.extend(modulate(&sent, -6.0, 0.5));
        assert!(receive(&signal, 8192).len() >= first + 40);
    }
}
