use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::atomic::{AtomicUsize, Ordering};

use delta_block_codec::encode_i64_chunked;

struct CountingAllocator {
    current: AtomicUsize,
    peak: AtomicUsize,
}

unsafe impl GlobalAlloc for CountingAllocator {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let pointer = System.alloc(layout);
        if !pointer.is_null() {
            let current = self.current.fetch_add(layout.size(), Ordering::Relaxed) + layout.size();
            self.peak.fetch_max(current, Ordering::Relaxed);
        }
        pointer
    }

    unsafe fn dealloc(&self, pointer: *mut u8, layout: Layout) {
        System.dealloc(pointer, layout);
        self.current.fetch_sub(layout.size(), Ordering::Relaxed);
    }
}

#[global_allocator]
static ALLOCATOR: CountingAllocator = CountingAllocator {
    current: AtomicUsize::new(0),
    peak: AtomicUsize::new(0),
};

#[test]
fn encoder_peak_logical_allocation_is_within_1_2x_output() {
    let count = 2_000_000usize;
    let values: Vec<i64> = (0..count)
        .map(|index| {
            let state = index
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            (state >> 17) as i64
        })
        .collect();

    let baseline = ALLOCATOR.current.load(Ordering::Relaxed);
    ALLOCATOR.peak.store(baseline, Ordering::Relaxed);

    let encoded = encode_i64_chunked(&values, delta_block_codec::DEFAULT_BLOCK_ELEMENTS).unwrap();
    let peak = ALLOCATOR.peak.load(Ordering::Relaxed);
    let extra_peak = peak.saturating_sub(baseline);

    let limit = (encoded.len() as f64 * 1.2).ceil() as usize;
    assert!(
        extra_peak <= limit,
        "encoder allocated {extra_peak} logical bytes at peak but output is {} bytes; limit {limit}",
        encoded.len()
    );

    let decoded = delta_block_codec::decode_i64(&encoded).unwrap();
    assert_eq!(decoded, values);
}
