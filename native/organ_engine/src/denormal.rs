//! Flush-to-zero / denormals-are-zero for the current thread.
//!
//! Decaying envelopes, filters and limiter gains drift into subnormal floats,
//! which are very slow on x86. `FtzGuard` sets FTZ (MXCSR bit 15) and DAZ
//! (bit 6) for its lifetime and restores the saved MXCSR on drop. No-op on
//! other architectures.

use std::marker::PhantomData;

/// Restores MXCSR on drop; bound to the thread that created it.
pub struct FtzGuard {
    #[cfg(target_arch = "x86_64")]
    saved: u32,
    /// MXCSR is per thread: the guard must be dropped where it was made.
    _not_send: PhantomData<*const ()>,
}

#[cfg(target_arch = "x86_64")]
const FTZ_DAZ: u32 = (1 << 15) | (1 << 6);

#[cfg(target_arch = "x86_64")]
fn read_mxcsr() -> u32 {
    let mut csr: u32 = 0;
    // SAFETY: stmxcsr stores the 32-bit MXCSR into the pointed-to u32.
    unsafe {
        core::arch::asm!("stmxcsr [{}]", in(reg) &mut csr as *mut u32, options(nostack, preserves_flags));
    }
    csr
}

#[cfg(target_arch = "x86_64")]
fn write_mxcsr(csr: u32) {
    // SAFETY: ldmxcsr loads MXCSR from the pointed-to u32; callers pass a value
    // read from MXCSR, with at most the FTZ and DAZ bits added.
    unsafe {
        core::arch::asm!("ldmxcsr [{}]", in(reg) &csr as *const u32, options(nostack, preserves_flags, readonly));
    }
}

impl FtzGuard {
    #[cfg(target_arch = "x86_64")]
    pub fn new() -> FtzGuard {
        let saved = read_mxcsr();
        write_mxcsr(saved | FTZ_DAZ);
        FtzGuard {
            saved,
            _not_send: PhantomData,
        }
    }

    #[cfg(not(target_arch = "x86_64"))]
    pub fn new() -> FtzGuard {
        FtzGuard {
            _not_send: PhantomData,
        }
    }
}

impl Default for FtzGuard {
    fn default() -> Self {
        Self::new()
    }
}

impl Drop for FtzGuard {
    fn drop(&mut self) {
        #[cfg(target_arch = "x86_64")]
        write_mxcsr(self.saved);
    }
}

#[cfg(all(test, target_arch = "x86_64"))]
mod tests {
    use super::*;

    #[test]
    fn nested_guards_restore_in_order() {
        let before = read_mxcsr();
        {
            let _a = FtzGuard::new();
            assert_eq!(read_mxcsr() & FTZ_DAZ, FTZ_DAZ);
            {
                let _b = FtzGuard::new();
            }
            assert_eq!(read_mxcsr() & FTZ_DAZ, FTZ_DAZ);
        }
        assert_eq!(read_mxcsr(), before);
    }
}
