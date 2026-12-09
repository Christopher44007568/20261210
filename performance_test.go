package jclass_test

import (
	"os"
	"path/filepath"
	"runtime"
	"testing"
	"time"

	jclass "github.com/jclassstream/jclass"
	"github.com/jclassstream/jclass/classgen"
)

func TestLargeUnknownAttributeAndThroughputGate(t *testing.T) {
	const payloadSize = 32 << 20
	data := classgen.LargeUnknownClass(payloadSize)
	if len(data) <= payloadSize {
		t.Fatalf("large fixture size=%d payload=%d", len(data), payloadSize)
	}

	start := time.Now()
	report, err := jclass.ParseBytes(data)
	elapsed := time.Since(start)
	requireParseOK(t, report, err)
	if len(report.Attributes) != 1 || !report.Attributes[0].Unknown {
		t.Fatalf("large fixture attributes=%+v", report.Attributes)
	}
	if report.Attributes[0].Length != payloadSize {
		t.Fatalf("unknown length=%d want %d", report.Attributes[0].Length, payloadSize)
	}

	megabytesPerSecond := float64(len(data)) / elapsed.Seconds() / 1_000_000
	t.Logf("large streaming parse: %d bytes in %s = %.1f MB/s", len(data), elapsed, megabytesPerSecond)
	if megabytesPerSecond < 100 {
		t.Fatalf("throughput %.1f MB/s below 100 MB/s gate", megabytesPerSecond)
	}
	checkReferenceOffsets(t, data, report)
}

func TestParserWorkingSetBelowFileRatio(t *testing.T) {
	const payloadSize = 16 << 20
	data := classgen.LargeUnknownClass(payloadSize)
	path := filepath.Join(t.TempDir(), "large.class")
	if err := os.WriteFile(path, data, 0o644); err != nil {
		t.Fatal(err)
	}
	data = nil
	runtime.GC()

	var before runtime.MemStats
	runtime.ReadMemStats(&before)
	report, err := jclass.ParseFile(path)
	requireParseOK(t, report, err)
	runtime.GC()
	var after runtime.MemStats
	runtime.ReadMemStats(&after)

	fileSize := report.Stats.BytesConsumed
	limit := uint64(float64(fileSize) * 1.2)
	t.Logf("file=%d bytes liveHeapAfterGC=%d limit=%d (1.2x)", fileSize, after.HeapAlloc, limit)
	if after.HeapAlloc > limit {
		t.Fatalf("parser live heap %d exceeds 1.2x file limit %d", after.HeapAlloc, limit)
	}
}

func BenchmarkParseRichClass(b *testing.B) {
	data := classgen.Rich()
	b.SetBytes(int64(len(data)))
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		report, err := jclass.ParseBytes(data)
		if err != nil || report.Error != nil {
			b.Fatalf("parse failed: %v %+v", err, report.Error)
		}
	}
}

func BenchmarkParseLargeUnknown64MiB(b *testing.B) {
	data := classgen.LargeUnknownClass(64 << 20)
	b.SetBytes(int64(len(data)))
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		report, err := jclass.ParseBytes(data)
		if err != nil || report.Error != nil {
			b.Fatalf("parse failed: %v %+v", err, report.Error)
		}
	}
}
