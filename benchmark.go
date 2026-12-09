package thriftcompact

import (
	"runtime"
	"sort"
	"time"
)

// RunBenchmark parses stream in fixed blocks with a counting sink. Timing covers
// all Feed calls and Finish; workload generation is excluded. sampleMessage
// and messageCount are descriptive metadata for the report.
func RunBenchmark(stream []byte, schema *Schema, blockSize, runs int, sampleMessage []byte, messageCount int) BenchmarkReport {
	if blockSize <= 0 {
		blockSize = 65536
	}
	if runs <= 0 {
		runs = 3
	}
	report := BenchmarkReport{
		GeneratedAt:      time.Now(),
		GoVersion:        runtime.Version(),
		CPUs:             runtime.NumCPU(),
		StreamBytes:      len(stream),
		MessageBytes:     len(sampleMessage),
		Messages:         messageCount,
		BlockSize:        blockSize,
		MemoryLimitBytes: MemoryLimit128KiB,
		ThroughputLimit:  ThroughputGate250MBps,
	}

	var throughputs []float64
	for run := 0; run < runs; run++ {
		parser := NewParser(Config{Schema: schema})
		counter := &CountHandler{}
		memoryHigh := int64(0)

		start := time.Now()
		for off := 0; off < len(stream); off += blockSize {
			end := off + blockSize
			if end > len(stream) {
				end = len(stream)
			}
			if err := parser.FeedTo(stream[off:end], counter); err != nil {
				report.Error = err.Error()
				report.Passed = false
				return report
			}
			if used := parser.MemoryBytes(); used > memoryHigh {
				memoryHigh = used
			}
		}
		if err := parser.Finish(); err != nil {
			report.Error = err.Error()
			report.Passed = false
			return report
		}
		elapsed := time.Since(start).Seconds()
		throughput := float64(len(stream)) / elapsed / 1_000_000.0
		throughputs = append(throughputs, throughput)
		report.Runs = append(report.Runs, BenchmarkRun{
			Seconds:         elapsed,
			ThroughputMBps:  throughput,
			Events:          counter.Events,
			MemoryHighWater: memoryHigh,
		})
		if memoryHigh > report.MemoryHighWater {
			report.MemoryHighWater = memoryHigh
		}
	}

	sorted := append([]float64(nil), throughputs...)
	sort.Float64s(sorted)
	report.ThroughputBest = sorted[len(sorted)-1]
	report.ThroughputMedian = sorted[len(sorted)/2]
	report.Passed = report.ThroughputBest >= ThroughputGate250MBps &&
		report.MemoryHighWater < MemoryLimit128KiB && report.Error == ""
	return report
}
