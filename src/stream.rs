use crate::alphabet::DecodeOptions;
use crate::decode::{decode_quad, decode_tail, decoded_capacity};
use crate::error::{DecodeError, ErrorKind, Result};

/// Stateful Base64 decoder for arbitrary byte chunks.
///
/// The decoder retains at most three unprocessed bytes and writes the complete
/// result into one contiguous `Vec<u8>`.  It is the reference path used to
/// prove that error offsets and output bytes are independent of chunk size.
pub struct ChunkDecoder {
    options: DecodeOptions,
    map: &'static [u8; 256],
    output: Vec<u8>,
    pending: [u8; 4],
    pending_len: usize,
    position: usize,
    terminal_seen: bool,
}

impl ChunkDecoder {
    #[must_use]
    pub fn new(options: DecodeOptions) -> Self {
        Self::with_capacity(options, 0)
    }

    #[must_use]
    pub fn with_capacity(options: DecodeOptions, capacity: usize) -> Self {
        let map = options.alphabet.decode_map();
        Self {
            options,
            map,
            output: Vec::with_capacity(capacity),
            pending: [0u8; 4],
            pending_len: 0,
            position: 0,
            terminal_seen: false,
        }
    }

    #[must_use]
    pub fn output(&self) -> &[u8] {
        &self.output
    }

    #[must_use]
    pub fn into_output(self) -> Vec<u8> {
        self.output
    }

    /// Feed one arbitrary chunk.
    pub fn push(&mut self, chunk: &[u8]) -> Result<()> {
        if self.terminal_seen {
            if chunk.is_empty() {
                return Ok(());
            }
            return Err(DecodeError::new(
                ErrorKind::UnexpectedDataAfterPadding,
                self.position,
            ));
        }

        let mut chunk_offset = 0usize;

        if self.pending_len != 0 {
            let needed = 4 - self.pending_len;
            let take = needed.min(chunk.len());
            self.pending[self.pending_len..self.pending_len + take].copy_from_slice(&chunk[..take]);
            self.pending_len += take;
            chunk_offset += take;
            self.position += take;

            if self.pending_len == 4 {
                let quad = self.pending;
                let base = self.position - 4;
                let mut decoded = [0u8; 3];
                let outcome = decode_quad(&quad, base, self.options, self.map, &mut decoded, 0)?;
                self.output.extend_from_slice(&decoded[..outcome.written]);
                self.pending_len = 0;

                if outcome.terminal {
                    self.terminal_seen = true;
                    if chunk_offset < chunk.len() {
                        return Err(DecodeError::new(
                            ErrorKind::UnexpectedDataAfterPadding,
                            base + 4,
                        ));
                    }
                    return Ok(());
                }
            } else {
                return Ok(());
            }
        }

        let remaining = &chunk[chunk_offset..];
        let mut offset = 0usize;
        while offset + 4 <= remaining.len() {
            let quad = &remaining[offset..offset + 4];
            let base = self.position + offset;
            let mut decoded = [0u8; 3];
            let outcome = decode_quad(quad, base, self.options, self.map, &mut decoded, 0)?;
            self.output.extend_from_slice(&decoded[..outcome.written]);
            offset += 4;

            if outcome.terminal {
                self.terminal_seen = true;
                if offset < remaining.len() {
                    return Err(DecodeError::new(
                        ErrorKind::UnexpectedDataAfterPadding,
                        base + 4,
                    ));
                }
                self.position += remaining.len();
                return Ok(());
            }
        }

        let leftover = &remaining[offset..];
        self.pending[..leftover.len()].copy_from_slice(leftover);
        self.pending_len = leftover.len();
        self.position += remaining.len();
        Ok(())
    }

    /// Validate and decode the final partial quantum.
    pub fn finish(mut self) -> Result<Vec<u8>> {
        if self.pending_len != 0 {
            let base = self.position - self.pending_len;
            let mut decoded = [0u8; 3];
            let written = decode_tail(
                &self.pending[..self.pending_len],
                base,
                self.options,
                self.map,
                &mut decoded,
                0,
            )?;
            self.output.extend_from_slice(&decoded[..written]);
        }
        Ok(self.output)
    }
}

/// Decode input by feeding fixed-size blocks through [`ChunkDecoder`].
///
/// `block_size` is a testing/streaming parameter.  It does not alter the
/// output bytes or the global error offset.
pub fn decode_chunked(input: &[u8], options: DecodeOptions, block_size: usize) -> Result<Vec<u8>> {
    if block_size == 0 {
        return Err(DecodeError::new(ErrorKind::InvalidArgument, 0));
    }
    let mut decoder = ChunkDecoder::with_capacity(options, decoded_capacity(input.len()));
    for block in input.chunks(block_size) {
        decoder.push(block)?;
    }
    decoder.finish()
}

/// Convenience wrapper using the library default options: standard alphabet,
/// canonical missing-padding acceptance and strict trailing-bit checks.
pub fn decode_chunked_default(input: &[u8], block_size: usize) -> Result<Vec<u8>> {
    decode_chunked(input, DecodeOptions::default(), block_size)
}
