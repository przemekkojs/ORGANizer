//! Mono buffers played once or looped (percussion, Zimbelstern).

use std::sync::Arc;

use organ_engine::pcm::PcmSource;
use organ_engine::source::StartParams;
use organ_engine::{Engine, EngineConfig};

const SR: u32 = 48000;

fn engine() -> Engine {
    Engine::new(EngineConfig { sample_rate: SR, max_polyphony: 16, threads: 1, seed: 7 })
}

fn source(len: usize, looped: bool, release_ms: Option<f32>) -> Arc<PcmSource> {
    Arc::new(PcmSource::new(vec![0.5f32; len].into(), SR as f32, looped, release_ms).unwrap())
}

fn params(rate: f64) -> StartParams {
    StartParams { rate, gain: 1.0, pan: 0.0, release_limit_ms: 0.0 }
}

/// Left channel of the next `frames` frames.
fn render(e: &Engine, frames: usize) -> Vec<f32> {
    let mut out = vec![0.0f32; frames * 2];
    e.render(&mut out, 2);
    out.chunks_exact(2).map(|f| f[0]).collect()
}

#[test]
fn pcm_rings_out_after_release() {
    let e = engine();
    let s = e.add_voice_source(261, source(4000, false, None)).unwrap();
    e.start(1, s, 0, params(1.0));
    assert!(render(&e, 1000)[999] > 0.4);
    e.release(1);
    let rest = render(&e, 4000);
    assert!(rest[2900] > 0.4, "still at full level near its end");
    assert!(rest[3100..].iter().all(|&x| x == 0.0), "ended with the buffer");
    assert_eq!(e.stats().active, 0);
}

#[test]
fn pcm_fades_when_release_is_set() {
    let e = engine();
    let s = e.add_voice_source(261, source(SR as usize, false, Some(10.0))).unwrap();
    e.start(1, s, 0, params(1.0));
    render(&e, 1000);
    e.release(1);
    let rest = render(&e, 2000);
    assert!(rest[240] > 0.1 && rest[240] < 0.4, "half way down the fade: {}", rest[240]);
    assert!(rest[600..].iter().all(|&x| x == 0.0));
}

#[test]
fn pcm_loops() {
    let e = engine();
    let s = e.add_voice_source(261, source(100, true, Some(10.0))).unwrap();
    e.start(1, s, 0, params(1.0));
    let out = render(&e, 5000);
    assert!(out.iter().all(|&x| x > 0.4));
    assert_eq!(e.stats().active, 1);
}

#[test]
fn pcm_rate_is_a_ratio_of_its_own_sample_rate() {
    let e = engine();
    let half = Arc::new(PcmSource::new(vec![0.5f32; 1000].into(), 24000.0, false, None).unwrap());
    let s = e.add_voice_source(261, half).unwrap();
    e.start(1, s, 0, params(1.0));
    let out = render(&e, 3000);
    assert!(out[1990] > 0.4 && out[2010] == 0.0, "1000 samples at 24 kHz last 2000 frames");
}

#[test]
fn a_loop_without_a_release_and_bad_data_are_refused() {
    assert!(PcmSource::new(vec![0.5; 8].into(), 48000.0, true, None).is_err());
    assert!(PcmSource::new(Vec::new().into(), 48000.0, false, None).is_err());
    assert!(PcmSource::new(vec![f32::NAN].into(), 48000.0, false, None).is_err());
    assert!(PcmSource::new(vec![0.5; 8].into(), 0.0, false, None).is_err());
    assert!(PcmSource::new(vec![0.5; 8].into(), 48000.0, false, Some(-1.0)).is_err());
}
