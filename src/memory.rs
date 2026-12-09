use std::fs;

/// Return the peak resident set size in bytes from Linux `/proc/self/status`.
pub fn peak_rss_bytes() -> Option<u64> {
    let status = fs::read_to_string("/proc/self/status").ok()?;
    for line in status.lines() {
        if let Some(value) = line.strip_prefix("VmHWM:") {
            let kilobytes = value.split_whitespace().next()?.parse::<u64>().ok()?;
            return Some(kilobytes * 1024);
        }
    }
    None
}

/// Current resident set size in bytes from Linux `/proc/self/status`.
pub fn current_rss_bytes() -> Option<u64> {
    let status = fs::read_to_string("/proc/self/status").ok()?;
    for line in status.lines() {
        if let Some(value) = line.strip_prefix("VmRSS:") {
            let kilobytes = value.split_whitespace().next()?.parse::<u64>().ok()?;
            return Some(kilobytes * 1024);
        }
    }
    None
}
