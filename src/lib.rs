//! # rate_interval
//!
//! A zero-dependency, streaming weighted success-rate interval estimator.
//!
//! Each input record is a (event id, success flag, weight) observation. Event
//! ids are deduplicated through a fixed-capacity open-addressing table (the
//! state footprint is allocated once and never grows with history). Accepted
//! events feed Kahan-compensated weighted Bernoulli totals and the conjugate
//! Beta posterior `Beta(a0 + W_success, b0 + W_failure)`; credible endpoints
//! are Beta quantiles from a stable incomplete-beta kernel.
//!
//! The binary snapshot codec is deterministic and checksummed, so a state can
//! be persisted, restored in a fresh process, and continued with byte-identical
//! results.

pub mod beta;
pub mod cli;
pub mod dedup;
pub mod error;
pub mod estimator;
pub mod hash;
pub mod json;
pub mod report;

pub use error::{Error, Result};
pub use estimator::{Config, Estimator, IngestResult, ParsedRecord, Report, SCHEMA};
pub use report::report_json;
