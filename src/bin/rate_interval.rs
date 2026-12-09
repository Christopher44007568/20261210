use rate_interval::cli;
use std::env;

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    let exit_code = cli::run(&args);
    if exit_code != 0 {
        std::process::exit(exit_code);
    }
}
