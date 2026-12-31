//! sdr-core --offsets=-600000,0,400000 < iq.cu8 > mpx.s16
//!
//! На входе I/Q от `rtl_sdr -s 2394000`, на выходе MPX всех станций вперемежку
//! (s16le, 171 кГц).
//!
//! sdr-core --rds=3 < mpx.s16 > groups.json
//!
//! Декодирует RDS станций из такого потока и пишет группы построчно:
//! {"channel":0,"pi":"0x2289","raw_data":"2289 0408 ---- 4B49"}

use sdr_core::rds::{Decoder, Group};
use sdr_core::{interleave, unpack, Station, INPUT_RATE, MAX_OFFSET};
use std::io::{self, Read, Write};
use std::process::ExitCode;
use std::thread;

/// Около 48 мс: достаточно редко для потоков и достаточно часто для показа.
const BLOCK_BYTES: usize = 2 * 14 * 8192;
const MAX_THREADS: usize = 4;

enum Mode {
    Split(Vec<f64>),
    Rds(usize),
}

fn parse_arguments() -> Result<Mode, String> {
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    let [argument] = arguments.as_slice() else {
        return Err(format!("usage: sdr-core --offsets=HZ[,HZ...]  (I/Q u8 at {INPUT_RATE} Hz on stdin) | --rds=CHANNELS"));
    };
    if let Some(text) = argument.strip_prefix("--rds=") {
        return match text.parse() {
            Ok(count) if (1..=32).contains(&count) => Ok(Mode::Rds(count)),
            _ => Err(format!("wrong number of channels: {text}")),
        };
    }
    let list = argument.strip_prefix("--offsets=").ok_or_else(|| format!("unknown argument: {argument}"))?;
    list.split(',')
        .map(|text| match text.parse::<f64>() {
            Ok(value) if value.abs() <= MAX_OFFSET => Ok(value),
            _ => Err(format!("offset must be a number within ±{MAX_OFFSET} Hz: {text}")),
        })
        .collect::<Result<_, _>>()
        .map(Mode::Split)
}

fn write_groups(output: &mut impl Write, channel: usize, groups: &mut Vec<Group>) -> io::Result<()> {
    for group in groups.drain(..) {
        let blocks = group.map(|block| block.map_or("----".into(), |value| format!("{value:04X}"))).join(" ");
        let pi = group[0].map_or(String::new(), |pi| format!(r#""pi":"0x{pi:04X}","#));
        writeln!(output, r#"{{"channel":{channel},{pi}"raw_data":"{blocks}"}}"#)?;
    }
    Ok(())
}

fn decode(channels: usize) -> io::Result<()> {
    let mut decoders: Vec<Decoder> = (0..channels).map(|_| Decoder::default()).collect();
    let (mut input, mut output) = (io::stdin().lock(), io::stdout().lock());
    // Около 48 мс
    let mut block = vec![0u8; 2 * channels * 8192];
    let (mut samples, mut groups) = (Vec::new(), Vec::new());
    loop {
        let length = read_block(&mut input, &mut block)?;
        for (channel, decoder) in decoders.iter_mut().enumerate() {
            samples.clear();
            let frames = block[..length].chunks_exact(2 * channels);
            samples.extend(frames.map(|f| i16::from_le_bytes([f[2 * channel], f[2 * channel + 1]]) as f32));
            decoder.process(&samples, &mut groups);
            if length < block.len() {
                decoder.finish(&mut groups);
            }
            write_groups(&mut output, channel, &mut groups)?;
        }
        output.flush()?;
        if length < block.len() {
            return Ok(());
        }
    }
}

/// Читает блок целиком; короче он бывает только в конце потока.
fn read_block(input: &mut impl Read, block: &mut [u8]) -> io::Result<usize> {
    let mut filled = 0;
    while filled < block.len() {
        match input.read(&mut block[filled..]) {
            Ok(0) => break,
            Ok(count) => filled += count,
            Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
            Err(e) => return Err(e),
        }
    }
    Ok(filled)
}

fn run(offsets: &[f64]) -> io::Result<()> {
    let mut stations: Vec<Station> = offsets.iter().map(|&offset| Station::new(offset)).collect();
    let threads = thread::available_parallelism().map_or(1, |n| n.get()).min(MAX_THREADS).min(stations.len());
    let share = stations.len().div_ceil(threads);
    let (mut input, mut output) = (io::stdin().lock(), io::stdout().lock());
    let mut block = vec![0u8; BLOCK_BYTES];
    let (mut re, mut im, mut bytes) = (Vec::new(), Vec::new(), Vec::new());
    loop {
        let length = read_block(&mut input, &mut block)?;
        unpack(&block[..length], &mut re, &mut im);
        thread::scope(|scope| {
            for part in stations.chunks_mut(share) {
                let (re, im) = (&re, &im);
                scope.spawn(move || part.iter_mut().for_each(|station| station.process(re, im)));
            }
        });
        interleave(&stations, &mut bytes);
        output.write_all(&bytes)?;
        output.flush()?;
        if length < block.len() {
            return Ok(());
        }
    }
}

fn main() -> ExitCode {
    let mode = match parse_arguments() {
        Ok(mode) => mode,
        Err(message) => {
            eprintln!("sdr-core: {message}");
            return ExitCode::from(2);
        }
    };
    let result = match mode {
        Mode::Split(offsets) => run(&offsets),
        Mode::Rds(channels) => decode(channels),
    };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        // Получатель закрылся первым: обычное завершение
        Err(e) if e.kind() == io::ErrorKind::BrokenPipe => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("sdr-core: error: {e}");
            ExitCode::FAILURE
        }
    }
}
