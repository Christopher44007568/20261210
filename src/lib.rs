pub mod error;
pub mod hash;
pub mod io;
pub mod json_lite;
pub mod report;
pub mod stats;
pub mod table;

pub use error::{ContingencyError, Result};
pub use io::{HeaderMode, InputFormat, LoadOptions, LoadStats};
pub use report::render_report;
pub use stats::{chi2_quantile, chi2_survival, evaluate, ExtraTest, TestOutcome, TestStatus};
pub use table::{CategoryOrder, ContingencyTable};
