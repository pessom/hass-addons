//! sdr-core --offsets=-600000,0,400000 < iq.cu8 > mpx.s16
//!
//! На входе I/Q от `rtl_sdr -s 2394000`, на выходе MPX всех станций вперемежку
//! (s16le, 171 кГц) для `redsea --channels N`.

use sdr_core::{interleave, unpack, Station, INPUT_RATE, MAX_OFFSET};
use std::io::{self, Read, Write};
use std::process::ExitCode;
use std::thread;

/// Около 48 мс: достаточно редко для потоков и достаточно часто для показа.
const BLOCK_BYTES: usize = 2 * 14 * 8192;
const MAX_THREADS: usize = 4;

fn parse_offsets() -> Result<Vec<f64>, String> {
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    let [argument] = arguments.as_slice() else {
        return Err(format!("usage: sdr-core --offsets=HZ[,HZ...]  (I/Q u8 at {INPUT_RATE} Hz on stdin)"));
    };
    let list = argument.strip_prefix("--offsets=").ok_or_else(|| format!("unknown argument: {argument}"))?;
    list.split(',')
        .map(|text| match text.parse::<f64>() {
            Ok(value) if value.abs() <= MAX_OFFSET => Ok(value),
            _ => Err(format!("offset must be a number within ±{MAX_OFFSET} Hz: {text}")),
        })
        .collect()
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
    let offsets = match parse_offsets() {
        Ok(offsets) => offsets,
        Err(message) => {
            eprintln!("sdr-core: {message}");
            return ExitCode::from(2);
        }
    };
    match run(&offsets) {
        Ok(()) => ExitCode::SUCCESS,
        // Получатель закрылся первым: обычное завершение
        Err(e) if e.kind() == io::ErrorKind::BrokenPipe => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("sdr-core: error: {e}");
            ExitCode::FAILURE
        }
    }
}
