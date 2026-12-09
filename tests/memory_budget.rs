use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};

use base64_batch::{
    decode_into, decoded_capacity, encode_into, encoded_len, Alphabet, ChunkDecoder, DecodeOptions,
    EncodeOptions, PaddingPolicy, TailPolicy, EXTRA_MEMORY_RATIO_LIMIT,
};

struct CountingAllocator {
    live_bytes: AtomicUsize,
    allocations: AtomicU64,
    deallocations: AtomicU64,
}

unsafe impl GlobalAlloc for CountingAllocator {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let pointer = System.alloc(layout);
        if !pointer.is_null() {
            self.live_bytes.fetch_add(layout.size(), Ordering::Relaxed);
            self.allocations.fetch_add(1, Ordering::Relaxed);
        }
        pointer
    }

    unsafe fn dealloc(&self, pointer: *mut u8, layout: Layout) {
        System.dealloc(pointer, layout);
        self.live_bytes.fetch_sub(layout.size(), Ordering::Relaxed);
        self.deallocations.fetch_add(1, Ordering::Relaxed);
    }
}

#[global_allocator]
static ALLOCATOR: CountingAllocator = CountingAllocator {
    live_bytes: AtomicUsize::new(0),
    allocations: AtomicU64::new(0),
    deallocations: AtomicU64::new(0),
};

fn deterministic(len: usize) -> Vec<u8> {
    let mut state = 0x4242_4242_4242_4242u64;
    let mut data = vec![0u8; len];
    for byte in &mut data {
        state = state
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        *byte = (state >> 33) as u8;
    }
    data
}

#[test]
fn codec_into_paths_have_no_extra_heap_allocations() {
    let input = deterministic(8 * 1024 * 1024);
    let encode_options = EncodeOptions {
        alphabet: Alphabet::Standard,
        padded: true,
    };
    let encoded_length = encoded_len(input.len(), true);
    let mut encoded = vec![0u8; encoded_length];

    ALLOCATOR.allocations.store(0, Ordering::Relaxed);
    ALLOCATOR.deallocations.store(0, Ordering::Relaxed);
    let written = encode_into(&input, encode_options, &mut encoded).unwrap();
    assert_eq!(written, encoded_length);
    assert_eq!(ALLOCATOR.allocations.load(Ordering::Relaxed), 0);
    assert_eq!(ALLOCATOR.deallocations.load(Ordering::Relaxed), 0);

    let decode_options = DecodeOptions {
        alphabet: Alphabet::Standard,
        padding: PaddingPolicy::AllowMissing,
        tail: TailPolicy::Strict,
    };
    let capacity = decoded_capacity(encoded.len());
    let mut decoded = vec![0u8; capacity];

    ALLOCATOR.allocations.store(0, Ordering::Relaxed);
    ALLOCATOR.deallocations.store(0, Ordering::Relaxed);
    let decoded_length = decode_into(&encoded, decode_options, &mut decoded).unwrap();
    assert_eq!(decoded_length, input.len());
    assert_eq!(&decoded[..decoded_length], input.as_slice());
    assert_eq!(ALLOCATOR.allocations.load(Ordering::Relaxed), 0);
    assert_eq!(ALLOCATOR.deallocations.load(Ordering::Relaxed), 0);

    let io_bytes = input.len() + encoded.len();
    let static_codec_bytes =
        std::mem::size_of::<Alphabet>() + 2 * 256 + 2 * 64 + std::mem::size_of::<ChunkDecoder>();
    let budget = (io_bytes as f64 * EXTRA_MEMORY_RATIO_LIMIT) as usize;
    assert!(
        static_codec_bytes <= budget,
        "static/state overhead {static_codec_bytes} exceeds 2% budget {budget} for IO {io_bytes}"
    );
}
