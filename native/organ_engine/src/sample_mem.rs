//! Sample buffers: `VirtualAlloc` memory that can be locked in RAM.
//!
//! Lock accounting is global and never touched by the audio thread: a
//! `SampleMemory` is dropped on the control side (garbage ring and `flush`).

use crate::sample_load::SampleError;
use std::ptr::NonNull;
use std::sync::Mutex;

pub const WS_RESERVE: usize = 128 << 20;
pub const WS_STEP: usize = 256 << 20;
const WS_MAX_EXTRA: usize = 1 << 30;
const WS_SHRINK_SLACK: u64 = 512 << 20;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LockOutcome {
    Locked,
    /// `GetLastError` code of the first failure.
    NotLocked(u32),
    NotRequested,
}

struct LockState {
    locked: u64,
    ws_min: u64,
    disabled: Option<u32>,
    forced: Option<u32>,
}

static STATE: Mutex<LockState> =
    Mutex::new(LockState { locked: 0, ws_min: 0, disabled: None, forced: None });

fn state() -> std::sync::MutexGuard<'static, LockState> {
    STATE.lock().unwrap_or_else(|e| e.into_inner())
}

/// Bytes currently locked by live `SampleMemory` buffers.
pub fn locked_bytes() -> u64 {
    state().locked
}

/// Test hook: every `lock()` returns `NotLocked(code)` without calling Windows.
pub fn force_lock_failure(code: Option<u32>) {
    state().forced = code;
}

pub struct SampleMemory {
    ptr: NonNull<u8>,
    len: usize,
    locked: bool,
    #[cfg(not(windows))]
    _heap: Vec<u8>,
}

// SAFETY: the buffer is written only before the memory is shared (built, then
// wrapped in an Arc); afterwards it is read-only, so sharing across threads is
// sound.
unsafe impl Send for SampleMemory {}
unsafe impl Sync for SampleMemory {}

#[cfg(windows)]
mod win {
    pub use windows_sys::Win32::Foundation::GetLastError;
    pub use windows_sys::Win32::System::Memory::{
        SetProcessWorkingSetSizeEx, VirtualAlloc, VirtualFree, VirtualLock, MEM_COMMIT, MEM_RELEASE, MEM_RESERVE, PAGE_READWRITE,
    };
    pub use windows_sys::Win32::System::Threading::GetCurrentProcess;
    pub const HARDWS_MIN_DISABLE: u32 = 0x2;
    pub const HARDWS_MAX_DISABLE: u32 = 0x8;
}

impl SampleMemory {
    /// Zeroed memory; `VirtualAlloc` on Windows, a `Vec<u8>` elsewhere.
    pub fn alloc(len: usize) -> Result<SampleMemory, SampleError> {
        let len = len.max(1);
        #[cfg(windows)]
        {
            // SAFETY: plain allocation request; null result is handled.
            let p = unsafe {
                win::VirtualAlloc(std::ptr::null(), len, win::MEM_COMMIT | win::MEM_RESERVE, win::PAGE_READWRITE)
            };
            match NonNull::new(p as *mut u8) {
                Some(ptr) => Ok(SampleMemory { ptr, len, locked: false }),
                None => Err(SampleError::Alloc(len)),
            }
        }
        #[cfg(not(windows))]
        {
            let mut v: Vec<u8> = Vec::new();
            v.try_reserve_exact(len).map_err(|_| SampleError::Alloc(len))?;
            v.resize(len, 0);
            let ptr = NonNull::new(v.as_mut_ptr()).ok_or(SampleError::Alloc(len))?;
            Ok(SampleMemory { ptr, len, locked: false, _heap: v })
        }
    }

    pub fn as_slice(&self) -> &[u8] {
        // SAFETY: ptr/len describe a live allocation owned by self.
        unsafe { std::slice::from_raw_parts(self.ptr.as_ptr(), self.len) }
    }

    pub fn as_mut_slice(&mut self) -> &mut [u8] {
        // SAFETY: as above, and &mut self is exclusive.
        unsafe { std::slice::from_raw_parts_mut(self.ptr.as_ptr(), self.len) }
    }

    pub fn len(&self) -> usize {
        self.len
    }

    pub fn is_empty(&self) -> bool {
        self.len == 0
    }

    /// Grows the working set, then `VirtualLock`s the buffer. After the first
    /// failure locking is disabled for the process.
    pub fn lock(&mut self) -> LockOutcome {
        if self.locked {
            return LockOutcome::Locked;
        }
        let mut st = state();
        if let Some(code) = st.forced {
            return LockOutcome::NotLocked(code);
        }
        if let Some(code) = st.disabled {
            return LockOutcome::NotLocked(code);
        }
        #[cfg(windows)]
        {
            let need = st.locked + self.len as u64 + WS_RESERVE as u64;
            if need > st.ws_min {
                let step = WS_STEP as u64;
                let min = need.div_ceil(step) * step;
                let max = min + WS_MAX_EXTRA as u64;
                // SAFETY: documented call on the current process pseudo-handle.
                let ok = unsafe {
                    win::SetProcessWorkingSetSizeEx(
                        win::GetCurrentProcess(),
                        min as usize,
                        max as usize,
                        win::HARDWS_MIN_DISABLE | win::HARDWS_MAX_DISABLE,
                    )
                };
                if ok == 0 {
                    let code = unsafe { win::GetLastError() };
                    st.disabled = Some(code);
                    return LockOutcome::NotLocked(code);
                }
                st.ws_min = min;
            }
            // SAFETY: the range is our own committed allocation.
            let ok = unsafe { win::VirtualLock(self.ptr.as_ptr() as *const _, self.len) };
            if ok == 0 {
                let code = unsafe { win::GetLastError() };
                st.disabled = Some(code);
                return LockOutcome::NotLocked(code);
            }
            st.locked += self.len as u64;
            self.locked = true;
            LockOutcome::Locked
        }
        #[cfg(not(windows))]
        {
            let _ = &mut *st;
            LockOutcome::NotRequested
        }
    }
}

impl Drop for SampleMemory {
    fn drop(&mut self) {
        if self.locked {
            let mut st = state();
            st.locked = st.locked.saturating_sub(self.len as u64);
            #[cfg(windows)]
            if st.ws_min > 0 && st.ws_min > st.locked + WS_RESERVE as u64 + WS_SHRINK_SLACK {
                let step = WS_STEP as u64;
                let min = (st.locked + WS_RESERVE as u64).div_ceil(step) * step;
                // SAFETY: as in lock(); shrinking the minimum is always allowed.
                let ok = unsafe {
                    win::SetProcessWorkingSetSizeEx(
                        win::GetCurrentProcess(),
                        min as usize,
                        min as usize + WS_MAX_EXTRA,
                        win::HARDWS_MIN_DISABLE | win::HARDWS_MAX_DISABLE,
                    )
                };
                if ok != 0 {
                    st.ws_min = min;
                }
            }
        }
        #[cfg(windows)]
        // SAFETY: ptr came from VirtualAlloc; MEM_RELEASE with size 0 frees
        // (and unlocks) the whole region.
        unsafe {
            win::VirtualFree(self.ptr.as_ptr() as *mut _, 0, win::MEM_RELEASE);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    // The lock state is global: tests that read it run one at a time.
    static SERIAL: Mutex<()> = Mutex::new(());

    #[test]
    fn sample_alloc_is_zeroed_and_writable() {
        let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
        let mut m = SampleMemory::alloc(10_000).unwrap();
        assert!(m.as_slice().iter().all(|&b| b == 0));
        m.as_mut_slice()[9_999] = 7;
        assert_eq!(m.as_slice()[9_999], 7);
        assert_eq!(m.len(), 10_000);
    }

    #[test]
    fn sample_locked_bytes_return_to_zero_after_drop() {
        let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
        let before = locked_bytes();
        let mut m = SampleMemory::alloc(1 << 20).unwrap();
        let out = m.lock();
        if cfg!(windows) && out == LockOutcome::Locked {
            assert_eq!(locked_bytes(), before + (1 << 20));
        }
        drop(m);
        assert_eq!(locked_bytes(), before);
    }

    #[test]
    fn sample_forced_failure_reports_the_code_and_locks_nothing() {
        let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
        let before = locked_bytes();
        force_lock_failure(Some(1453));
        let mut m = SampleMemory::alloc(4096).unwrap();
        let out = m.lock();
        force_lock_failure(None);
        assert_eq!(out, LockOutcome::NotLocked(1453));
        assert_eq!(locked_bytes(), before);
    }
}
