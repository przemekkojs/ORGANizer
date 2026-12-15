//! Python bindings: the `organ_engine` extension module.

use pyo3::prelude::*;

/// Bumped on every incompatible change; `sound/native.py` checks it.
const API_VERSION: u32 = 1;

#[pymodule]
fn organ_engine(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("API_VERSION", API_VERSION)?;
    module.add("SOURCE_HASH", env!("ORGAN_ENGINE_SOURCE_HASH"))?;
    Ok(())
}
