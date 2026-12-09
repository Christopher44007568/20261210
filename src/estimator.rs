//! Streaming weighted Beta-posterior estimator and its fixed-size state.

use std::io::{Read, Write};

use crate::beta::central_interval;
use crate::dedup::{DedupTable, InsertOutcome, Slot};
use crate::error::{Error, Result};
use crate::hash::EMPTY_KEY;

pub const SCHEMA: &str = "rate-interval/v1";
pub const SNAPSHOT_MAGIC: &[u8; 8] = b"RATEINT1";
pub const SNAPSHOT_VERSION: u32 = 1;

const FNV_OFFSET: u64 = 0xcbf2_9ce4_8422_2325;
const FNV_PRIME: u64 = 0x0000_0100_0000_01b3;

/// Deterministic FNV-1a 64-bit checksum.
#[must_use]
pub fn fnv1a64(bytes: &[u8]) -> u64 {
    let mut hash = FNV_OFFSET;
    for byte in bytes {
        hash ^= u64::from(*byte);
        hash = hash.wrapping_mul(FNV_PRIME);
    }
    hash
}

/// Tunable estimator configuration. All values are part of the persisted state
/// so a restored snapshot reproduces the exact same model.
#[derive(Clone, Debug)]
pub struct Config {
    /// Central credible level (default 0.95 -> 2.5% / 97.5% quantiles).
    pub confidence: f64,
    /// Beta prior first shape (default 1.0 = uniform/Laplace prior).
    pub prior_alpha: f64,
    /// Beta prior second shape (default 1.0).
    pub prior_beta: f64,
    /// Dedup table slot count target (rounded up to a power of two).
    pub dedup_slots: usize,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            confidence: 0.95,
            prior_alpha: 1.0,
            prior_beta: 1.0,
            dedup_slots: 1 << 21, // 2,097,152 slots * 25 B on disk / 32 B in memory
        }
    }
}

impl Config {
    pub fn validate(&self) -> Result<()> {
        if !(self.confidence > 0.0 && self.confidence < 1.0) {
            return Err(Error::InvalidArgument(format!(
                "confidence must be in (0,1), got {}",
                self.confidence
            )));
        }
        if !(self.prior_alpha > 0.0 && self.prior_alpha.is_finite()) {
            return Err(Error::InvalidArgument(format!(
                "prior_alpha must be finite and positive, got {}",
                self.prior_alpha
            )));
        }
        if !(self.prior_beta > 0.0 && self.prior_beta.is_finite()) {
            return Err(Error::InvalidArgument(format!(
                "prior_beta must be finite and positive, got {}",
                self.prior_beta
            )));
        }
        if self.dedup_slots < 16 {
            return Err(Error::InvalidArgument(
                "dedup_slots must be at least 16".into(),
            ));
        }
        Ok(())
    }
}

/// Outcome of feeding one record into the estimator.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum IngestResult {
    /// New event stored and accumulated.
    NewEvent,
    /// Same event id already seen; record ignored.
    Duplicate,
    /// Weight was missing the finite/non-negative contract; record isolated.
    InvalidWeight,
    /// Fixed dedup capacity exhausted; the caller must enlarge the table.
    TableFull,
}

/// Immutable-at-report-time result of the cumulative state.
#[derive(Clone, Debug)]
pub struct Report {
    pub schema: &'static str,
    pub confidence: f64,
    pub tail_probability: f64,
    pub prior_alpha: f64,
    pub prior_beta: f64,
    pub records_seen: u64,
    pub invalid_records: u64,
    pub duplicate_records: u64,
    pub unique_events: u64,
    pub success_events: u64,
    pub failure_events: u64,
    pub weighted_success: f64,
    pub weighted_failure: f64,
    pub alpha: f64,
    pub beta: f64,
    pub posterior_mean: f64,
    pub lower: f64,
    pub upper: f64,
    pub state_checksum: u64,
    pub dedup_capacity_slots: usize,
    pub snapshot_bytes: usize,
}

/// The streaming estimator. Its statistical state is a fixed handful of
/// accumulators plus a fixed-capacity dedup table: memory does not grow with
/// the number of processed records.
#[derive(Debug)]
pub struct Estimator {
    cfg: Config,
    table: DedupTable,
    success_events: u64,
    failure_events: u64,
    weighted_success: f64,
    success_compensation: f64,
    weighted_failure: f64,
    failure_compensation: f64,
    records_seen: u64,
    duplicate_records: u64,
    invalid_records: u64,
}

impl Estimator {
    pub fn new(cfg: Config) -> Result<Self> {
        cfg.validate()?;
        let table = DedupTable::new(cfg.dedup_slots)?;
        Ok(Self {
            cfg,
            table,
            success_events: 0,
            failure_events: 0,
            weighted_success: 0.0,
            success_compensation: 0.0,
            weighted_failure: 0.0,
            failure_compensation: 0.0,
            records_seen: 0,
            duplicate_records: 0,
            invalid_records: 0,
        })
    }

    #[must_use]
    pub fn config(&self) -> &Config {
        &self.cfg
    }

    #[must_use]
    pub fn records_seen(&self) -> u64 {
        self.records_seen
    }

    #[must_use]
    pub fn unique_events(&self) -> u64 {
        self.table.len() as u64
    }

    #[must_use]
    pub fn invalid_records(&self) -> u64 {
        self.invalid_records
    }

    #[must_use]
    pub fn duplicate_records(&self) -> u64 {
        self.duplicate_records
    }

    #[must_use]
    pub fn dedup_capacity(&self) -> usize {
        self.table.capacity()
    }

    /// Account for a row that could not be parsed: it is counted as seen and
    /// isolated as invalid, never as a statistical observation.
    pub fn note_bad_row(&mut self) {
        self.records_seen += 1;
        self.invalid_records += 1;
    }

    /// Kahan compensated summation in the fixed update order.
    fn kahan_add(sum: &mut f64, compensation: &mut f64, value: f64) {
        let adjusted = value - *compensation;
        let new_sum = *sum + adjusted;
        *compensation = (new_sum - *sum) - adjusted;
        *sum = new_sum;
    }

    /// Internal absorption used by both single-record ingestion and merge.
    /// Returns `true` when the key was new and its stats were accumulated.
    fn absorb(&mut self, key: u128, success: bool, weight: f64) -> Result<bool> {
        match self.table.insert(key, success, weight)? {
            InsertOutcome::New => {
                if success {
                    self.success_events += 1;
                    Self::kahan_add(
                        &mut self.weighted_success,
                        &mut self.success_compensation,
                        weight,
                    );
                } else {
                    self.failure_events += 1;
                    Self::kahan_add(
                        &mut self.weighted_failure,
                        &mut self.failure_compensation,
                        weight,
                    );
                }
                Ok(true)
            }
            InsertOutcome::Duplicate => Ok(false),
        }
    }

    /// Feed one record identified by a 128-bit key (see [`crate::hash`]).
    pub fn ingest_key(&mut self, key: u128, success: bool, weight: f64) -> IngestResult {
        self.records_seen += 1;
        if key == EMPTY_KEY || !weight.is_finite() || weight < 0.0 {
            self.invalid_records += 1;
            return IngestResult::InvalidWeight;
        }
        match self.absorb(key, success, weight) {
            Ok(true) => IngestResult::NewEvent,
            Ok(false) => {
                self.duplicate_records += 1;
                IngestResult::Duplicate
            }
            Err(Error::DedupTableFull { .. }) => IngestResult::TableFull,
            Err(_) => {
                self.invalid_records += 1;
                IngestResult::InvalidWeight
            }
        }
    }

    /// Feed a record with an exact numeric event id.
    pub fn ingest_u64(&mut self, event_id: u64, success: bool, weight: f64) -> IngestResult {
        self.ingest_key(crate::hash::exact_key(event_id), success, weight)
    }

    /// Feed a record with a string event id (128-bit fingerprint identity).
    pub fn ingest_text_id(&mut self, event_id: &str, success: bool, weight: f64) -> IngestResult {
        self.ingest_key(
            crate::hash::fingerprint_bytes(event_id.as_bytes()),
            success,
            weight,
        )
    }

    /// Feed an entire slice of already-parsed records in order. Empty slices
    /// are a strict no-op.
    pub fn ingest_slice(&mut self, records: &[ParsedRecord]) -> Vec<IngestResult> {
        records
            .iter()
            .map(|record| self.ingest_key(record.key, record.success, record.weight))
            .collect()
    }

    /// Merge another snapshot's state into this one.
    ///
    /// Dedup tables are unioned and each occupied slot's first-seen payload
    /// is re-absorbed, so cross-shard duplicate events are counted once.
    /// Accumulation follows fold order; the statistical result agrees with
    /// the single fixed-order stream to floating-point summation tolerance.
    pub fn merge_from(&mut self, other: &Estimator) -> Result<()> {
        for slot in other.table.occupied() {
            self.absorb(slot.key, slot.success != 0, slot.weight)?;
        }
        self.records_seen += other.records_seen;
        self.duplicate_records += other.duplicate_records;
        self.invalid_records += other.invalid_records;
        Ok(())
    }

    /// Build the cumulative report: posterior mean and ordered bounded
    /// credible endpoints.
    #[must_use]
    pub fn report(&self) -> Report {
        let alpha = self.cfg.prior_alpha + self.weighted_success;
        let beta = self.cfg.prior_beta + self.weighted_failure;
        let posterior_mean = safe_ratio(alpha, beta);
        let tail = (1.0 - self.cfg.confidence) / 2.0;
        let (lower, upper) = central_interval(self.cfg.confidence, alpha, beta);
        let body = self.encode_body();
        let checksum = fnv1a64(&body);
        Report {
            schema: SCHEMA,
            confidence: self.cfg.confidence,
            tail_probability: tail,
            prior_alpha: self.cfg.prior_alpha,
            prior_beta: self.cfg.prior_beta,
            records_seen: self.records_seen,
            invalid_records: self.invalid_records,
            duplicate_records: self.duplicate_records,
            unique_events: self.table.len() as u64,
            success_events: self.success_events,
            failure_events: self.failure_events,
            weighted_success: self.weighted_success,
            weighted_failure: self.weighted_failure,
            alpha,
            beta,
            posterior_mean,
            lower,
            upper,
            state_checksum: checksum,
            dedup_capacity_slots: self.table.capacity(),
            snapshot_bytes: body.len() + 8,
        }
    }

    /// Encode the deterministic state body (without the checksum trailer).
    fn encode_body(&self) -> Vec<u8> {
        let mut out = Vec::with_capacity(64 + self.table.slots().len() * 25);
        out.extend_from_slice(SNAPSHOT_MAGIC);
        put_u32(&mut out, SNAPSHOT_VERSION);
        put_f64(&mut out, self.cfg.confidence);
        put_f64(&mut out, self.cfg.prior_alpha);
        put_f64(&mut out, self.cfg.prior_beta);
        put_u64(&mut out, self.table.capacity() as u64);
        put_u64(&mut out, self.records_seen);
        put_u64(&mut out, self.duplicate_records);
        put_u64(&mut out, self.invalid_records);
        put_u64(&mut out, self.success_events);
        put_u64(&mut out, self.failure_events);
        put_f64(&mut out, self.weighted_success);
        put_f64(&mut out, self.success_compensation);
        put_f64(&mut out, self.weighted_failure);
        put_f64(&mut out, self.failure_compensation);
        put_u64(&mut out, self.table.len() as u64);
        for slot in self.table.slots() {
            out.extend_from_slice(&slot.key.to_le_bytes());
            put_f64(&mut out, slot.weight);
            out.push(slot.success);
        }
        out
    }

    /// Serialize the full snapshot including the FNV checksum trailer.
    #[must_use]
    pub fn snapshot_bytes(&self) -> Vec<u8> {
        let mut out = self.encode_body();
        let checksum = fnv1a64(&out);
        put_u64(&mut out, checksum);
        out
    }

    /// Write the snapshot to a writer.
    pub fn write_snapshot<W: Write>(&self, writer: &mut W) -> Result<()> {
        writer.write_all(&self.snapshot_bytes())?;
        Ok(())
    }

    /// Restore an estimator from snapshot bytes produced by
    /// [`Estimator::snapshot_bytes`].
    pub fn from_snapshot_bytes(bytes: &[u8]) -> Result<Estimator> {
        if bytes.len() < 8 + 4 + 8 * 4 + 8 * 5 + 8 * 4 + 8 + 8 {
            return Err(Error::CorruptSnapshot("snapshot too short".into()));
        }
        let trailer_start = bytes.len() - 8;
        let expected_checksum = read_u64(&bytes[trailer_start..]);
        let body = &bytes[..trailer_start];
        let actual_checksum = fnv1a64(body);
        if expected_checksum != actual_checksum {
            return Err(Error::CorruptSnapshot(
                "FNV-1a checksum mismatch (state file truncated or tampered)".into(),
            ));
        }

        let mut reader = ByteReader::new(body);
        let magic = reader.take(8)?;
        if magic != SNAPSHOT_MAGIC {
            return Err(Error::CorruptSnapshot("bad magic".into()));
        }
        let version = reader.u32()?;
        if version != SNAPSHOT_VERSION {
            return Err(Error::CorruptSnapshot(format!(
                "unsupported snapshot version {version}"
            )));
        }
        let confidence = reader.f64()?;
        let prior_alpha = reader.f64()?;
        let prior_beta = reader.f64()?;
        let capacity = reader.u64()? as usize;
        let records_seen = reader.u64()?;
        let duplicate_records = reader.u64()?;
        let invalid_records = reader.u64()?;
        let success_events = reader.u64()?;
        let failure_events = reader.u64()?;
        let weighted_success = reader.f64()?;
        let success_compensation = reader.f64()?;
        let weighted_failure = reader.f64()?;
        let failure_compensation = reader.f64()?;
        let table_len = reader.u64()? as usize;

        let cfg = Config {
            confidence,
            prior_alpha,
            prior_beta,
            dedup_slots: capacity,
        };
        cfg.validate()?;

        let mut slots = Vec::with_capacity(capacity);
        for _ in 0..capacity {
            let key_bytes = reader.take(16)?;
            let mut key_array = [0_u8; 16];
            key_array.copy_from_slice(key_bytes);
            let key = u128::from_le_bytes(key_array);
            let weight = reader.f64()?;
            let success = reader.u8()?;
            slots.push(Slot {
                key,
                weight,
                success,
            });
        }
        if !reader.is_exhausted() {
            return Err(Error::CorruptSnapshot(
                "trailing bytes after slot array".into(),
            ));
        }
        let table = DedupTable::from_slots(slots, table_len)?;

        Ok(Estimator {
            cfg,
            table,
            success_events,
            failure_events,
            weighted_success,
            success_compensation,
            weighted_failure,
            failure_compensation,
            records_seen,
            duplicate_records,
            invalid_records,
        })
    }

    /// Read a snapshot from a reader into bytes first (checksum needs the full
    /// body).
    pub fn read_snapshot<R: Read>(reader: &mut R) -> Result<Estimator> {
        let mut bytes = Vec::new();
        reader.read_to_end(&mut bytes)?;
        Estimator::from_snapshot_bytes(&bytes)
    }
}

/// A parsed input record with its resolved dedup key.
#[derive(Clone, Copy, Debug)]
pub struct ParsedRecord {
    pub key: u128,
    pub success: bool,
    pub weight: f64,
}

fn safe_ratio(a: f64, b: f64) -> f64 {
    if a.is_finite() && b.is_finite() {
        let sum = a + b;
        if sum.is_finite() && sum > 0.0 {
            return a / sum;
        }
        let scale = a.max(b);
        if scale > 0.0 && scale.is_finite() {
            return (a / scale) / (a / scale + b / scale);
        }
    }
    f64::NAN
}

fn put_u32(out: &mut Vec<u8>, value: u32) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn put_u64(out: &mut Vec<u8>, value: u64) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn put_f64(out: &mut Vec<u8>, value: f64) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn read_u64(bytes: &[u8]) -> u64 {
    let mut array = [0_u8; 8];
    array.copy_from_slice(bytes);
    u64::from_le_bytes(array)
}

/// Bounds-checked little-endian byte reader for snapshots.
struct ByteReader<'a> {
    bytes: &'a [u8],
    pos: usize,
}

impl<'a> ByteReader<'a> {
    fn new(bytes: &'a [u8]) -> Self {
        Self { bytes, pos: 0 }
    }

    fn take(&mut self, len: usize) -> Result<&'a [u8]> {
        let end = self.pos + len;
        if end > self.bytes.len() {
            return Err(Error::CorruptSnapshot("unexpected end of snapshot".into()));
        }
        let slice = &self.bytes[self.pos..end];
        self.pos = end;
        Ok(slice)
    }

    fn is_exhausted(&self) -> bool {
        self.pos == self.bytes.len()
    }

    fn u8(&mut self) -> Result<u8> {
        Ok(self.take(1)?[0])
    }

    fn u32(&mut self) -> Result<u32> {
        let mut array = [0_u8; 4];
        array.copy_from_slice(self.take(4)?);
        Ok(u32::from_le_bytes(array))
    }

    fn u64(&mut self) -> Result<u64> {
        let mut array = [0_u8; 8];
        array.copy_from_slice(self.take(8)?);
        Ok(u64::from_le_bytes(array))
    }

    fn f64(&mut self) -> Result<f64> {
        let mut array = [0_u8; 8];
        array.copy_from_slice(self.take(8)?);
        Ok(f64::from_le_bytes(array))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn test_estimator(slots: usize) -> Estimator {
        Estimator::new(Config {
            dedup_slots: slots,
            ..Config::default()
        })
        .unwrap()
    }

    #[test]
    fn empty_estimator_reports_uniform_interval() {
        let est = test_estimator(64);
        let report = est.report();
        assert_eq!(report.records_seen, 0);
        assert_eq!(report.unique_events, 0);
        assert_eq!(report.alpha, 1.0);
        assert_eq!(report.beta, 1.0);
        assert!((report.posterior_mean - 0.5).abs() < 1e-15);
        assert!((report.lower - 0.025).abs() < 1e-15);
        assert!((report.upper - 0.975).abs() < 1e-15);
        assert!(report.lower <= report.upper);
    }

    #[test]
    fn single_success_matches_beta_two_one() {
        let mut est = test_estimator(64);
        assert_eq!(est.ingest_u64(1, true, 1.0), IngestResult::NewEvent);
        let report = est.report();
        assert_eq!(report.success_events, 1);
        assert_eq!(report.alpha, 2.0);
        assert!((report.posterior_mean - 2.0 / 3.0).abs() < 1e-15);
        assert!((report.lower - 0.025_f64.sqrt()).abs() < 1e-12);
        assert!((report.upper - 0.975_f64.sqrt()).abs() < 1e-12);
    }

    #[test]
    fn duplicates_never_double_count() {
        let mut est = test_estimator(64);
        for _ in 0..5 {
            est.ingest_u64(1, true, 1.0);
        }
        est.ingest_u64(2, false, 2.5);
        let report = est.report();
        assert_eq!(report.records_seen, 6);
        assert_eq!(report.unique_events, 2);
        assert_eq!(report.duplicate_records, 4);
        assert_eq!(report.success_events, 1);
        assert_eq!(report.failure_events, 1);
        assert!((report.weighted_failure - 2.5).abs() < 1e-15);
    }

    #[test]
    fn empty_slice_is_noop() {
        let mut est = test_estimator(64);
        est.ingest_u64(1, true, 1.0);
        let before = est.snapshot_bytes();
        let results = est.ingest_slice(&[]);
        assert!(results.is_empty());
        assert_eq!(est.snapshot_bytes(), before);
    }

    #[test]
    fn snapshot_round_trip_is_byte_identical() {
        let mut est = test_estimator(256);
        for id in 0..500u64 {
            est.ingest_u64(id, id % 3 != 0, if id % 7 == 0 { 1e12 } else { 1.0 });
        }
        let bytes = est.snapshot_bytes();
        let restored = Estimator::from_snapshot_bytes(&bytes).unwrap();
        assert_eq!(restored.snapshot_bytes(), bytes);
        assert_eq!(
            restored.report().state_checksum,
            est.report().state_checksum
        );
    }

    #[test]
    fn restore_then_continue_matches_one_shot() {
        let mut one_shot = test_estimator(256);
        let mut prefix = test_estimator(256);
        let records: Vec<(u64, bool, f64)> = (0..2000u64)
            .map(|i| (i % 400, i % 2 == 0, if i % 11 == 0 { 1e9 } else { 1.0 }))
            .collect();
        for (id, ok, w) in &records {
            one_shot.ingest_u64(*id, *ok, *w);
        }
        for (id, ok, w) in &records[..800] {
            prefix.ingest_u64(*id, *ok, *w);
        }
        let prefix_bytes = prefix.snapshot_bytes();
        let mut restored = Estimator::from_snapshot_bytes(&prefix_bytes).unwrap();
        for (id, ok, w) in &records[800..] {
            restored.ingest_u64(*id, *ok, *w);
        }
        assert_eq!(restored.snapshot_bytes(), one_shot.snapshot_bytes());
    }

    #[test]
    fn corrupt_checksum_is_rejected() {
        let est = test_estimator(64);
        let mut bytes = est.snapshot_bytes();
        let last = bytes.len() - 1;
        bytes[last] ^= 0xff;
        assert!(Estimator::from_snapshot_bytes(&bytes).is_err());
    }

    #[test]
    fn merge_unions_cross_shard_duplicates() {
        let mut a = test_estimator(128);
        let mut b = test_estimator(128);
        a.ingest_u64(1, true, 1.0);
        a.ingest_u64(2, false, 1.0);
        b.ingest_u64(2, false, 1.0); // cross-shard duplicate
        b.ingest_u64(3, true, 4.0);
        a.merge_from(&b).unwrap();
        let report = a.report();
        assert_eq!(report.unique_events, 3);
        assert_eq!(report.success_events, 2);
        assert_eq!(report.failure_events, 1);
        assert!((report.weighted_success - 5.0).abs() < 1e-12);
        // The cross-shard duplicate id=2 is absorbed only from the first fold
        // side, so its weight is counted exactly once (1.0, not 2.0).
        assert!((report.weighted_failure - 1.0).abs() < 1e-12);
    }

    #[test]
    fn invalid_weight_is_isolated() {
        let mut est = test_estimator(64);
        assert_eq!(
            est.ingest_u64(1, true, f64::NAN),
            IngestResult::InvalidWeight
        );
        assert_eq!(est.ingest_u64(2, true, -1.0), IngestResult::InvalidWeight);
        assert_eq!(est.unique_events(), 0);
        assert_eq!(est.invalid_records(), 2);
    }
}
