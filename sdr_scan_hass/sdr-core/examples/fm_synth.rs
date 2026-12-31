//! Синтетический эфир для тестов: fm_synth СЕКУНДЫ ШУМ СДВИГ:УРОВЕНЬ:ФАЙЛ ... > iq.cu8
//!
//! ФАЙЛ - MPX станции (s16le, 171 кГц, повторяется по кругу) или «-» для станции
//! без RDS. К каждой станции добавляются звук и пилот-тон.

use sdr_core::{INPUT_RATE, OUTPUT_RATE};
use std::f64::consts::PI;
use std::io::{self, BufWriter, Write};

struct Source {
    offset: f64,
    level: f64,
    mpx: Vec<f64>,
    phase: f64,
}

/// Нормальный шум из равномерных чисел xorshift.
fn noise(state: &mut u64) -> f64 {
    let mut sum = 0.0;
    for _ in 0..12 {
        *state ^= *state << 13;
        *state ^= *state >> 7;
        *state ^= *state << 17;
        sum += (*state >> 11) as f64 / (1u64 << 53) as f64;
    }
    sum - 6.0
}

fn main() -> io::Result<()> {
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    let seconds: f64 = arguments[0].parse().expect("seconds");
    let noise_level: f64 = arguments[1].parse().expect("noise");
    let mut sources: Vec<Source> = arguments[2..]
        .iter()
        .map(|text| {
            let parts: Vec<&str> = text.splitn(3, ':').collect();
            let mpx = if parts[2] == "-" {
                vec![0.0]
            } else {
                let bytes = std::fs::read(parts[2]).expect("mpx file");
                bytes.chunks_exact(2).map(|b| i16::from_le_bytes([b[0], b[1]]) as f64 / 6000.0).collect()
            };
            Source { offset: parts[0].parse().expect("offset"), level: parts[1].parse().expect("level"), mpx, phase: 0.0 }
        })
        .collect();
    let mut output = BufWriter::new(io::stdout().lock());
    let (ratio, mut state) = (OUTPUT_RATE as f64 / INPUT_RATE as f64, 88_172_645_463_325_252u64);
    for n in 0..(seconds * INPUT_RATE as f64) as u64 {
        let (mut i, mut q, t) = (0.0, 0.0, n as f64 / INPUT_RATE as f64);
        for (index, source) in sources.iter_mut().enumerate() {
            let position = n as f64 * ratio;
            let at = position as usize;
            let (a, b) = (source.mpx[at % source.mpx.len()], source.mpx[(at + 1) % source.mpx.len()]);
            let rds = a + (b - a) * position.fract();
            let sound = 45_000.0 * (2.0 * PI * (400.0 + 170.0 * index as f64) * t).sin();
            let pilot = 6_750.0 * (2.0 * PI * 19_000.0 * t).sin();
            source.phase += 2.0 * PI * (source.offset + sound + pilot + 3_000.0 * rds) / INPUT_RATE as f64;
            source.phase %= 2.0 * PI;
            i += source.level * source.phase.cos();
            q += source.level * source.phase.sin();
        }
        for x in [i, q] {
            let x = x + noise_level * noise(&mut state);
            output.write_all(&[(127.5 + 127.5 * x).round().clamp(0.0, 255.0) as u8])?;
        }
    }
    output.flush()
}
