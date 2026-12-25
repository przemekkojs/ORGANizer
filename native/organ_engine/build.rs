//! Embeds a hash of the crate sources, so a stale build can be detected.
//! `source_hash` in `sound/native.py` computes the same value.

use std::fs;
use std::path::Path;

fn collect(root: &Path, dir: &Path, names: &mut Vec<String>) {
    for entry in fs::read_dir(dir).expect("read source directory") {
        let path = entry.expect("read directory entry").path();
        if path.is_dir() {
            collect(root, &path, names);
        } else if path.extension().is_some_and(|ext| ext == "rs") {
            let parts: Vec<_> = path
                .strip_prefix(root)
                .expect("source inside the crate")
                .iter()
                .map(|part| part.to_string_lossy())
                .collect();
            names.push(parts.join("/"));
        }
    }
}

/// FNV-1a 64.
fn feed(mut hash: u64, bytes: &[u8]) -> u64 {
    for &byte in bytes {
        hash = (hash ^ u64::from(byte)).wrapping_mul(0x100000001b3);
    }
    hash
}

fn main() {
    let root = std::env::var("CARGO_MANIFEST_DIR").expect("set by cargo");
    let root = Path::new(&root);
    let mut names = vec!["Cargo.toml".to_string(), "build.rs".to_string()];
    collect(root, &root.join("src"), &mut names);
    names.sort();

    let mut hash = 0xcbf29ce484222325;
    for name in &names {
        hash = feed(hash, name.as_bytes());
        hash = feed(hash, &[0]);
        hash = feed(hash, &fs::read(root.join(name)).expect("read source file"));
        hash = feed(hash, &[0]);
    }

    println!("cargo:rustc-env=ORGAN_ENGINE_SOURCE_HASH={hash:016x}");
    for limit in ["ORGAN_MAX_VOICES", "ORGAN_MAX_POLYPHONY"] {
        println!("cargo:rerun-if-env-changed={limit}");
    }
    for input in ["src", "Cargo.toml", "build.rs"] {
        println!("cargo:rerun-if-changed={input}");
    }
}
