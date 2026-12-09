package thriftcompact

import (
	"testing"
)

func TestParserStateStaysUnder128KiB(t *testing.T) {
	stream, count := BuildBulkStream(4 << 20)
	if count == 0 {
		t.Fatal("empty workload")
	}
	blocks := []int{1, 7, 4096, 32768, 65536}
	for _, block := range blocks {
		t.Run(fmtBlock(block), func(t *testing.T) {
			parser := NewParser(Config{})
			counter := &CountHandler{}
			highWater := int64(0)
			for off := 0; off < len(stream); off += block {
				end := off + block
				if end > len(stream) {
					end = len(stream)
				}
				if err := parser.FeedTo(stream[off:end], counter); err != nil {
					t.Fatalf("block=%d offset=%d: %v", block, off, err)
				}
				if used := parser.MemoryBytes(); used > highWater {
					highWater = used
				}
			}
			if err := parser.Finish(); err != nil {
				t.Fatal(err)
			}
			if highWater >= MemoryLimit128KiB {
				t.Fatalf("parser state=%d bytes >= %d (block=%d)", highWater, MemoryLimit128KiB, block)
			}
			t.Logf("block=%d high_water=%d bytes events=%d", block, highWater, counter.Events)
		})
	}
}

func TestThroughputGate250MBps(t *testing.T) {
	if testing.Short() {
		t.Skip("skipping throughput gate in -short mode")
	}
	if raceDetectorEnabled {
		t.Skip("race-instrumented builds distort throughput; run normal go test for the gate")
	}
	stream, count := BuildBulkStream(16 << 20)
	report := RunBenchmark(stream, nil, 32<<10, 1, BuildBulkMessage(), count)
	t.Logf("bulk throughput best=%.2f MB/s median=%.2f memory=%d/%d passed=%t",
		report.ThroughputBest, report.ThroughputMedian, report.MemoryHighWater, report.MemoryLimitBytes, report.Passed)
	if report.Error != "" {
		t.Fatal(report.Error)
	}
	if report.ThroughputBest < ThroughputGate250MBps {
		t.Fatalf("throughput %.2f MB/s below %.0f", report.ThroughputBest, ThroughputGate250MBps)
	}
	if report.MemoryHighWater >= MemoryLimit128KiB {
		t.Fatalf("memory %d >= %d", report.MemoryHighWater, MemoryLimit128KiB)
	}
}

func fmtBlock(block int) string {
	switch block {
	case 1:
		return "byte"
	case 7:
		return "random-like-7"
	case 4096:
		return "4KiB"
	case 32768:
		return "32KiB"
	default:
		return "64KiB"
	}
}
