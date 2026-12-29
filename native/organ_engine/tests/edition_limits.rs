//! The limits an edition compiles in (`ORGAN_MAX_VOICES`, `ORGAN_MAX_POLYPHONY`).

use std::sync::Arc;

use organ_engine::source::SourceId;
use organ_engine::table::TableSource;
use organ_engine::{Engine, EngineConfig, EngineError, MAX_POLYPHONY, MAX_VOICES};

/// A counted voice number beyond the fixed ones.
const OTHER: u32 = 1000;

fn engine(max_polyphony: u32) -> Engine {
    Engine::new(EngineConfig { sample_rate: 48000, max_polyphony, threads: 1, seed: 1 })
}

fn source() -> Arc<TableSource> {
    Arc::new(TableSource::new(vec![0.0f32; 4].into(), 8.0, 20.0).unwrap())
}

fn add(e: &Engine, voice: u32) -> Result<SourceId, EngineError> {
    e.add_voice_source(voice, source())
}

fn fill(e: &Engine) -> Vec<SourceId> {
    (0..MAX_VOICES).map(|voice| add(e, voice).unwrap()).collect()
}

#[test]
fn polyphony_above_the_cap_is_clamped() {
    assert_eq!(engine(MAX_POLYPHONY + 1).max_polyphony(), MAX_POLYPHONY);
    assert_eq!(engine(1).max_polyphony(), 1);
    let e = engine(1);
    e.set_max_polyphony(u32::MAX);
    assert_eq!(e.max_polyphony(), MAX_POLYPHONY);
}

#[test]
fn voice_over_the_limit_is_refused() {
    let e = engine(16);
    fill(&e);
    assert!(matches!(add(&e, OTHER), Err(EngineError::TooManyVoices)));
    // Another source of a voice that is already there costs nothing.
    assert!(add(&e, 0).is_ok());
}

#[test]
fn removing_a_voice_frees_its_place() {
    let e = engine(16);
    let ids = fill(&e);
    let second = add(&e, 0).unwrap();
    e.remove_source(ids[0]);
    assert!(add(&e, OTHER).is_err(), "voice 0 still has a source");
    e.remove_source(second);
    e.remove_source(second); // twice is harmless
    assert!(add(&e, OTHER).is_ok());
}

#[test]
fn sources_can_move_to_other_voices_within_the_limit() {
    let e = engine(16);
    let ids = fill(&e);
    let second = add(&e, 1).unwrap();
    // Voice 1 leaves with both its sources; one new voice takes them.
    let moves = [(ids[1], OTHER), (second, OTHER)];
    assert!(e.set_source_voices(&moves).is_ok());
    assert!(add(&e, 1).is_err());
    let extra = add(&e, 0).unwrap();
    assert!(matches!(e.set_source_voices(&[(extra, 1)]), Err(EngineError::TooManyVoices)));
    // Nothing changed: voice 0 still holds both of its sources.
    e.remove_source(ids[0]);
    assert!(add(&e, 1).is_err());
}

#[test]
fn ledger_ignores_fixed_voices() {
    let e = engine(16);
    let ids = fill(&e);
    // Fixed voices are taken with every place used...
    let fixed = add(&e, 256).unwrap();
    add(&e, 271).unwrap();
    assert!(add(&e, 272).is_err(), "the next number is an ordinary voice");
    // ...and use none: one freed place is still there for an ordinary voice.
    e.remove_source(ids[0]);
    assert!(add(&e, OTHER).is_ok());
    e.remove_source(fixed);
    assert!(add(&e, 0).is_err(), "removing a fixed voice freed no place");
}

#[test]
fn sources_moved_from_a_fixed_voice_take_a_place() {
    let e = engine(16);
    fill(&e);
    let shared = add(&e, 261).unwrap();
    assert!(matches!(e.set_source_voices(&[(shared, OTHER)]), Err(EngineError::TooManyVoices)));
    assert!(e.set_source_voices(&[(shared, 0)]).is_ok(), "voice 0 is already there");
}
