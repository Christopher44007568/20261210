package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"path/filepath"

	thriftcompact "thriftcompact"
)

func main() {
	bytesTarget := flag.Int("bytes", 64<<20, "target stream bytes (rounded up to whole workload messages)")
	block := flag.Int("block", 32<<10, "Feed block size for benchmark")
	runs := flag.Int("runs", 3, "measured benchmark runs")
	out := flag.String("out", "artifacts/benchmark-report.json", "JSON report output path")
	workload := flag.String("workload", "bulk", "benchmark workload: bulk or rich")
	verify := flag.Bool("verify", false, "run rich-message chunk-equivalence verification before benchmark")
	flag.Parse()

	schema := thriftcompact.RichSchema()
	message := thriftcompact.BuildRichMessage()
	var stream []byte
	var count int
	switch *workload {
	case "rich":
		message = thriftcompact.BuildRichMessage()
		stream, count = thriftcompact.BuildRepeatedStream(*bytesTarget)
	case "bulk":
		message = thriftcompact.BuildBulkMessage()
		stream, count = thriftcompact.BuildBulkStream(*bytesTarget)
	default:
		fmt.Fprintf(os.Stderr, "unknown workload %q (want bulk or rich)\n", *workload)
		os.Exit(2)
	}
	fmt.Printf("workload=%s message=%d bytes; stream=%d bytes across %d messages; block=%d\n",
		*workload, len(message), len(stream), count, *block)

	if *verify {
		if err := verifyChunks(message, schema); err != nil {
			fmt.Fprintf(os.Stderr, "verification failed: %v\n", err)
			os.Exit(1)
		}
		fmt.Println("chunk verification: whole/byte/fixed/random canonical traces identical")
	}

	report := thriftcompact.RunBenchmark(stream, schema, *block, *runs, message, count)
	report.Workload = *workload
	fmt.Printf("best=%.2f MB/s median=%.2f MB/s memory_high=%d/%d bytes passed=%t\n",
		report.ThroughputBest, report.ThroughputMedian, report.MemoryHighWater,
		report.MemoryLimitBytes, report.Passed)
	if report.Error != "" {
		fmt.Fprintf(os.Stderr, "benchmark parse error: %s\n", report.Error)
		os.Exit(1)
	}

	if dir := filepath.Dir(*out); dir != "." {
		if err := os.MkdirAll(dir, 0o755); err != nil {
			fmt.Fprintf(os.Stderr, "create report directory: %v\n", err)
			os.Exit(1)
		}
	}
	data, err := json.MarshalIndent(report, "", "  ")
	if err != nil {
		fmt.Fprintf(os.Stderr, "marshal report: %v\n", err)
		os.Exit(1)
	}
	if err := os.WriteFile(*out, data, 0o644); err != nil {
		fmt.Fprintf(os.Stderr, "write report: %v\n", err)
		os.Exit(1)
	}
	fmt.Printf("wrote %s\n", *out)
	if !report.Passed {
		os.Exit(2)
	}
}

func verifyChunks(message []byte, schema *thriftcompact.Schema) error {
	baseCfg := thriftcompact.Config{Schema: schema}
	whole, err := thriftcompact.RunCanonicalChunked(message, thriftcompact.ChunkConfig{
		Mode: thriftcompact.ChunkWhole, Parser: baseCfg,
	})
	if err != nil {
		return fmt.Errorf("whole parse: %w", err)
	}
	modes := []thriftcompact.ChunkMode{
		thriftcompact.ChunkByte,
		thriftcompact.ChunkFixed,
		thriftcompact.ChunkRandom,
	}
	for i, mode := range modes {
		cfg := thriftcompact.ChunkConfig{Mode: mode, Parser: baseCfg, BlockSize: 7, MaxBlock: 13, Seed: int64(100 + i)}
		rec, err := thriftcompact.RunCanonicalChunked(message, cfg)
		if err != nil {
			return fmt.Errorf("mode %d: %w", mode, err)
		}
		if rec.Canonical() != whole.Canonical() {
			return fmt.Errorf("canonical trace mismatch for mode %d", mode)
		}
	}
	return nil
}
