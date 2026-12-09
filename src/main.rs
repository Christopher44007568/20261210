use bitbatch::Bitmap;

fn main() {
    let arguments: Vec<String> = std::env::args().collect();
    match arguments.get(1).map(String::as_str) {
        Some("selftest") => run_selftest(),
        Some("demo") => run_demo(),
        Some("help") | Some("--help") | Some("-h") | None => print_help(),
        Some(command) => {
            eprintln!("unknown command: {command}");
            print_help();
            std::process::exit(2);
        }
    }
}

fn print_help() {
    println!(
        "bitbatch {}\n\n\
Usage:\n  bitbatch selftest   Run a small in-process semantic check\n\
  bitbatch demo        Show a tiny intersection/union/difference example\n\
  bitbatch-bench       Run throughput comparisons against HashSet\n\
  bitbatch-acceptance  Run correctness, round-trip, speed and memory gates\n",
        env!("CARGO_PKG_VERSION")
    );
}

fn run_selftest() {
    let left = Bitmap::from_ids([0, 1, 2, 65_535, 65_536, u64::MAX, 1, 2]);
    let right = Bitmap::from_ids([2, 3, 65_535, 65_537, u64::MAX, u64::MAX]);

    let intersection = left.intersection(&right);
    assert_eq!(intersection.to_ids(), vec![2, 65_535, u64::MAX]);

    let union = left.union(&right);
    assert_eq!(
        union.to_ids(),
        vec![0, 1, 2, 3, 65_535, 65_536, 65_537, u64::MAX]
    );

    let difference = left.difference(&right);
    assert_eq!(difference.to_ids(), vec![0, 1, 65_536]);

    let encoded = union.encode();
    let decoded = Bitmap::decode(&encoded).expect("round-trip");
    assert_eq!(decoded, union);
    println!("bitbatch selftest passed: {} ids", union.len());
}

fn run_demo() {
    let left = Bitmap::from_ids([1, 2, 3, 4, 100]);
    let right = Bitmap::from_ids([3, 4, 5, 6, 100]);
    println!("left:        {:?}", left.to_ids());
    println!("right:       {:?}", right.to_ids());
    println!("intersection: {:?}", left.intersection(&right).to_ids());
    println!("union:        {:?}", left.union(&right).to_ids());
    println!("difference:  {:?}", left.difference(&right).to_ids());
    println!("contains 100: {}", left.contains(100));
}
