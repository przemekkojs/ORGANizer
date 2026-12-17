//! Reading frame ranges of WAV files as interleaved f32 (control side only).

use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::Path;

/// Layout of a WAV data chunk (from `voicelib.read_wav_info`).
#[derive(Debug, Clone, Copy)]
pub struct PcmFormat {
    pub data_offset: u64,
    pub channels: u16,
    pub bits: u16,
    pub float: bool,
    pub block_align: u16,
    pub frames: u64,
}

#[derive(Debug)]
pub enum SampleError {
    Io(String),
    Format(String),
    Alloc(usize),
}

impl std::fmt::Display for SampleError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            SampleError::Io(m) => write!(f, "io: {m}"),
            SampleError::Format(m) => write!(f, "format: {m}"),
            SampleError::Alloc(n) => write!(f, "cannot allocate {n} bytes"),
        }
    }
}

impl std::error::Error for SampleError {}

/// Frames `[start, end)` of the data chunk as interleaved f32 in [-1, 1], with
/// `min(channels, 2)` channels. `end` is clamped to `fmt.frames`.
pub fn read_interleaved(
    path: &Path,
    fmt: &PcmFormat,
    start: u64,
    end: u64,
) -> Result<Vec<f32>, SampleError> {
    let bytes = match (fmt.bits, fmt.float) {
        (16, false) => 2usize,
        (24, false) => 3,
        (32, false) | (32, true) => 4,
        (b, f) => {
            return Err(SampleError::Format(format!(
                "unsupported sample format: {b} bit{}",
                if f { " float" } else { "" }
            )))
        }
    };
    let ch = fmt.channels as usize;
    if ch == 0 {
        return Err(SampleError::Format("zero channels".into()));
    }
    if fmt.block_align as usize != ch * bytes {
        return Err(SampleError::Format("block_align does not match the format".into()));
    }
    let end = end.min(fmt.frames);
    if start >= end {
        return Ok(Vec::new());
    }
    let frames = (end - start) as usize;
    let mut file = File::open(path).map_err(|e| SampleError::Io(e.to_string()))?;
    file.seek(SeekFrom::Start(fmt.data_offset + start * fmt.block_align as u64))
        .map_err(|e| SampleError::Io(e.to_string()))?;
    let total = frames * fmt.block_align as usize;
    let mut raw: Vec<u8> = Vec::new();
    raw.try_reserve_exact(total).map_err(|_| SampleError::Alloc(total))?;
    raw.resize(total, 0);
    file.read_exact(&mut raw).map_err(|e| SampleError::Io(e.to_string()))?;

    let out_ch = ch.min(2);
    let mut out: Vec<f32> = Vec::new();
    out.try_reserve_exact(frames * out_ch)
        .map_err(|_| SampleError::Alloc(frames * out_ch * 4))?;
    for f in 0..frames {
        for c in 0..out_ch {
            let o = f * fmt.block_align as usize + c * bytes;
            let b = &raw[o..o + bytes];
            let v = match (bytes, fmt.float) {
                (2, _) => i16::from_le_bytes([b[0], b[1]]) as f32 / 32768.0,
                (3, _) => {
                    (((u32::from_le_bytes([0, b[0], b[1], b[2]])) as i32) >> 8) as f32 / 8388608.0
                }
                (4, true) => f32::from_le_bytes([b[0], b[1], b[2], b[3]]),
                _ => i32::from_le_bytes([b[0], b[1], b[2], b[3]]) as f32 / 2147483648.0,
            };
            out.push(v);
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    fn write_wav(name: &str, channels: u16, bits: u16, float: bool, frames: u32) -> (std::path::PathBuf, PcmFormat) {
        let bytes = (bits / 8) as usize;
        let block = channels as usize * bytes;
        let mut data = Vec::new();
        for f in 0..frames {
            for c in 0..channels {
                let v = (f as f64 + c as f64 * 1000.0) / 100_000.0; // ramp
                match (bits, float) {
                    (16, _) => data.extend_from_slice(&((v * 32768.0) as i16).to_le_bytes()),
                    (24, _) => data.extend_from_slice(&((v * 8388608.0) as i32).to_le_bytes()[..3]),
                    (32, true) => data.extend_from_slice(&(v as f32).to_le_bytes()),
                    (32, false) => data.extend_from_slice(&((v * 2147483648.0) as i32).to_le_bytes()),
                    _ => data.extend(std::iter::repeat(0u8).take(bytes)),
                }
            }
        }
        let mut file = Vec::new();
        file.extend_from_slice(b"RIFF");
        file.extend_from_slice(&(36 + data.len() as u32).to_le_bytes());
        file.extend_from_slice(b"WAVEfmt ");
        file.extend_from_slice(&16u32.to_le_bytes());
        file.extend_from_slice(&(if float { 3u16 } else { 1u16 }).to_le_bytes());
        file.extend_from_slice(&channels.to_le_bytes());
        file.extend_from_slice(&48000u32.to_le_bytes());
        file.extend_from_slice(&(48000 * block as u32).to_le_bytes());
        file.extend_from_slice(&(block as u16).to_le_bytes());
        file.extend_from_slice(&bits.to_le_bytes());
        file.extend_from_slice(b"data");
        file.extend_from_slice(&(data.len() as u32).to_le_bytes());
        file.extend_from_slice(&data);
        let path = std::env::temp_dir().join(format!("organ_engine_sample_{}_{name}.wav", std::process::id()));
        File::create(&path).unwrap().write_all(&file).unwrap();
        (
            path,
            PcmFormat { data_offset: 44, channels, bits, float, block_align: block as u16, frames: frames as u64 },
        )
    }

    #[test]
    fn sample_reads_pcm16_pcm24_pcm32_and_float32_ranges() {
        for (bits, float, tol) in [(16u16, false, 1.0 / 32768.0), (24, false, 1.0 / 8388608.0), (32, false, 1e-9), (32, true, 1e-9)] {
            let (p, fmt) = write_wav(&format!("fmt{bits}{float}"), 1, bits, float, 100);
            let v = read_interleaved(&p, &fmt, 10, 20).unwrap();
            assert_eq!(v.len(), 10);
            for (i, x) in v.iter().enumerate() {
                let want = (10 + i) as f32 / 100_000.0;
                assert!((x - want).abs() <= tol as f32 * 1.01 + 1e-9, "{bits} {float}: {x} vs {want}");
            }
            std::fs::remove_file(p).ok();
        }
    }

    #[test]
    fn sample_mono_stays_mono_and_extra_channels_are_dropped() {
        let (p, fmt) = write_wav("mono", 1, 16, false, 100);
        assert_eq!(read_interleaved(&p, &fmt, 10, 20).unwrap().len(), 10);
        let (p4, fmt4) = write_wav("four", 4, 16, false, 100);
        let v = read_interleaved(&p4, &fmt4, 10, 20).unwrap();
        assert_eq!(v.len(), 20);
        assert!((v[1] - (10.0 + 1000.0) / 100_000.0).abs() < 1e-4);
        std::fs::remove_file(p).ok();
        std::fs::remove_file(p4).ok();
    }

    #[test]
    fn sample_end_is_clamped_to_the_file() {
        let (p, fmt) = write_wav("clamp", 1, 16, false, 100);
        assert_eq!(read_interleaved(&p, &fmt, 10, 10_000).unwrap().len(), 90);
        std::fs::remove_file(p).ok();
    }

    #[test]
    fn sample_eight_bit_is_a_format_error() {
        let (p, mut fmt) = write_wav("eight", 1, 16, false, 10);
        fmt.bits = 8;
        fmt.block_align = 1;
        assert!(matches!(read_interleaved(&p, &fmt, 0, 10), Err(SampleError::Format(_))));
        std::fs::remove_file(p).ok();
    }

    #[test]
    fn sample_missing_file_is_io_error() {
        let fmt = PcmFormat { data_offset: 44, channels: 1, bits: 16, float: false, block_align: 2, frames: 10 };
        let r = read_interleaved(Path::new("definitely/not/here.wav"), &fmt, 0, 10);
        assert!(matches!(r, Err(SampleError::Io(_))));
    }
}
