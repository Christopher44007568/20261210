package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"runtime"
	"sort"
	"syscall"
	"time"

	jclass "github.com/jclassstream/jclass"
)

type runResult struct {
	Run         int     `json:"run"`
	Bytes       int64   `json:"bytes"`
	Seconds     float64 `json:"seconds"`
	MBPerSecond float64 `json:"mb_per_second"`
}

type benchmarkReport struct {
	Path              string      `json:"path"`
	SizeBytes         int64       `json:"size_bytes"`
	Runs              []runResult `json:"runs"`
	BestMBPerSecond   float64     `json:"best_mb_per_second"`
	MedianMBPerSecond float64     `json:"median_mb_per_second"`
	GateMBPerSecond   float64     `json:"gate_mb_per_second"`
	ThroughputPass    bool        `json:"throughput_pass"`
	PeakRSSBytes      int64       `json:"peak_rss_bytes"`
	HeapAllocBytes    uint64      `json:"heap_alloc_bytes_after_gc"`
	MemoryRatio       float64     `json:"peak_rss_to_file_ratio"`
	MemoryGateRatio   float64     `json:"memory_gate_ratio"`
	MemoryPass        bool        `json:"memory_pass"`
	Pass              bool        `json:"pass"`
	GeneratedAt       string      `json:"generated_at"`
}

func main() {
	path := flag.String("path", "", "class file to benchmark")
	runs := flag.Int("runs", 5, "parse repetitions")
	out := flag.String("out", "", "optional JSON report path")
	gate := flag.Float64("gate-mbps", 100, "minimum throughput in decimal MB/s")
	memoryRatio := flag.Float64("memory-ratio", 1.2, "maximum peak RSS / file size")
	flag.Parse()
	if *path == "" || *runs <= 0 {
		fmt.Fprintln(os.Stderr, "usage: jclassbench -path FILE [-runs N] [-out REPORT.json]")
		os.Exit(2)
	}
	info, err := os.Stat(*path)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	size := info.Size()
	results := make([]runResult, 0, *runs)
	for i := 0; i < *runs; i++ {
		start := time.Now()
		report, err := jclass.ParseFile(*path)
		elapsed := time.Since(start)
		if err != nil || report == nil || report.Error != nil {
			fmt.Fprintf(os.Stderr, "run %d failed: %v report=%+v\n", i+1, err, report)
			os.Exit(1)
		}
		seconds := elapsed.Seconds()
		results = append(results, runResult{
			Run:         i + 1,
			Bytes:       size,
			Seconds:     seconds,
			MBPerSecond: float64(size) / seconds / 1_000_000,
		})
	}

	speeds := make([]float64, len(results))
	var best float64
	for i, result := range results {
		speeds[i] = result.MBPerSecond
		if result.MBPerSecond > best {
			best = result.MBPerSecond
		}
	}
	sorted := append([]float64(nil), speeds...)
	sort.Float64s(sorted)
	median := sorted[len(sorted)/2]

	runtime.GC()
	var memStats runtime.MemStats
	runtime.ReadMemStats(&memStats)
	var rusage syscall.Rusage
	peakRSS := int64(0)
	if err := syscall.Getrusage(syscall.RUSAGE_SELF, &rusage); err == nil {
		peakRSS = int64(rusage.Maxrss) * 1024 // Linux Maxrss is KiB.
	}
	ratio := float64(peakRSS) / float64(size)
	throughputPass := best >= *gate
	memoryPass := ratio <= *memoryRatio
	report := benchmarkReport{
		Path:              *path,
		SizeBytes:         size,
		Runs:              results,
		BestMBPerSecond:   best,
		MedianMBPerSecond: median,
		GateMBPerSecond:   *gate,
		ThroughputPass:    throughputPass,
		PeakRSSBytes:      peakRSS,
		HeapAllocBytes:    memStats.HeapAlloc,
		MemoryRatio:       ratio,
		MemoryGateRatio:   *memoryRatio,
		MemoryPass:        memoryPass,
		Pass:              throughputPass && memoryPass,
		GeneratedAt:       time.Now().UTC().Format(time.RFC3339),
	}
	encoder := json.NewEncoder(os.Stdout)
	encoder.SetIndent("", "  ")
	if err := encoder.Encode(report); err != nil {
		fmt.Fprintln(os.Stderr, "encode report:", err)
		os.Exit(1)
	}
	if *out != "" {
		data, _ := json.MarshalIndent(report, "", "  ")
		if err := os.WriteFile(*out, data, 0o644); err != nil {
			fmt.Fprintln(os.Stderr, "write report:", err)
			os.Exit(1)
		}
	}
	fmt.Fprintf(os.Stderr, "best=%.1f MB/s median=%.1f MB/s peakRSS=%.1f MiB ratio=%.2fx pass=%v\n",
		best, median, float64(peakRSS)/1024/1024, ratio, report.Pass)
	if !report.Pass {
		os.Exit(1)
	}
}
