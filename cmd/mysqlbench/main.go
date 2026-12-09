// Command mysqlbench runs the MySQL protocol parser throughput, memory and
// chunking-equivalence acceptance gates and writes JSON reports under
// artifacts/. It uses only the Go standard library plus the mysqlproto module.
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"math/rand"
	"os"
	"runtime"
	"time"

	mysqlproto "mysqlproto"
)

const (
	throughputGateMBps = 500.0
	memoryGateBytes    = int64(64 * 1024)
)

type gate struct {
	Name      string  `json:"name"`
	Pass      bool    `json:"pass"`
	Value     float64 `json:"value"`
	Threshold float64 `json:"threshold"`
	Unit      string  `json:"unit"`
	Detail    string  `json:"detail,omitempty"`
}

type report struct {
	GeneratedAt        string          `json:"generated_at"`
	Hostname           string          `json:"hostname"`
	GoVersion          string          `json:"go_version"`
	CPUs               int             `json:"cpus"`
	StreamBytes        int64           `json:"stream_bytes"`
	Rows               int             `json:"rows"`
	BlockSize          int             `json:"block_size"`
	ThroughputRuns     []float64       `json:"throughput_mbps_runs"`
	ThroughputBest     float64         `json:"throughput_mbps_best"`
	ThroughputWorst    float64         `json:"throughput_mbps_worst"`
	CRCTroughputWhole  float64         `json:"crc_digest_throughput_whole_mbps"`
	CRCTroughputRandom float64         `json:"crc_digest_throughput_random_mbps"`
	CRCDigestWhole     uint32          `json:"crc_digest_whole"`
	CRCDigestRandom    uint32          `json:"crc_digest_random"`
	DigestEquivalent   bool            `json:"digest_chunk_equivalent"`
	MemoryMaxBytes     int64           `json:"parser_memory_high_water_bytes"`
	MemoryLimitBytes   int64           `json:"parser_memory_limit_bytes"`
	Correctness        map[string]bool `json:"correctness"`
	Gates              []gate          `json:"gates"`
	Passed             bool            `json:"passed"`
}

func main() {
	rows := flag.Int("rows", 2_000_000, "number of rows in the throughput stream")
	block := flag.Int("block", 64*1024, "feed chunk size in bytes")
	runs := flag.Int("runs", 3, "timed throughput runs (best is reported)")
	reportDir := flag.String("report-dir", "artifacts", "directory for JSON reports")
	accept := flag.Bool("accept", false, "exit non-zero if any acceptance gate fails")
	flag.Parse()

	if err := run(*rows, *block, *runs, *reportDir, *accept); err != nil {
		fmt.Fprintln(os.Stderr, "mysqlbench failed:", err)
		os.Exit(2)
	}
}

func run(rows, block, runs int, reportDir string, accept bool) error {
	hostname, _ := os.Hostname()
	rep := &report{
		GeneratedAt:      time.Now().Format(time.RFC3339),
		Hostname:         hostname,
		GoVersion:        runtime.Version(),
		CPUs:             runtime.NumCPU(),
		Rows:             rows,
		BlockSize:        block,
		MemoryLimitBytes: memoryGateBytes,
		Correctness:      map[string]bool{},
	}

	fmt.Printf("building %d-row deterministic stream...\n", rows)
	data := mysqlproto.BuildThroughputStream(rows)
	rep.StreamBytes = int64(len(data))
	fmt.Printf("stream size = %.2f MiB (%d bytes)\n", float64(len(data))/1024/1024, len(data))

	// ---- Throughput gate with the zero-row-retention CountHandler ----
	var memMax int64
	best, worst := 0.0, 1e9
	for r := 0; r < runs; r++ {
		sink := mysqlproto.NewCountHandler()
		p := mysqlproto.NewParser(mysqlproto.Config{
			Handler:      sink,
			InitialPhase: mysqlproto.PhaseCommandResponse,
		})
		start := time.Now()
		off := 0
		for off < len(data) {
			n := block
			if n > len(data)-off {
				n = len(data) - off
			}
			if err := p.Feed(data[off : off+n]); err != nil {
				return fmt.Errorf("throughput run %d feed: %w", r, err)
			}
			if m := p.MemoryBytes(); m > memMax {
				memMax = m
			}
			off += n
		}
		if err := p.Finish(); err != nil {
			return fmt.Errorf("throughput run %d feed: %w", r, err)
		}
		if m := p.MemoryBytes(); m > memMax {
			memMax = m
		}
		elapsed := time.Since(start).Seconds()
		mbps := float64(len(data)) / elapsed / 1e6
		rep.ThroughputRuns = append(rep.ThroughputRuns, round2(mbps))
		if mbps > best {
			best = mbps
		}
		if mbps < worst {
			worst = mbps
		}
		if sink.Rows != int64(rows) {
			return fmt.Errorf("row count mismatch: sink saw %d want %d", sink.Rows, rows)
		}
		fmt.Printf("throughput run %d: %6.1f MB/s (rows=%d fields=%d)\n", r+1, mbps, sink.Rows, sink.Fields)
	}
	rep.ThroughputBest = round2(best)
	rep.ThroughputWorst = round2(worst)
	rep.MemoryMaxBytes = memMax

	// ---- CRC digest throughput + large-scale chunk equivalence ----
	crcWhole := mysqlproto.NewDigestHandler()
	pWhole := mysqlproto.NewParser(mysqlproto.Config{Handler: crcWhole, InitialPhase: mysqlproto.PhaseCommandResponse})
	start := time.Now()
	if err := pWhole.Feed(data); err != nil {
		return err
	}
	if err := pWhole.Finish(); err != nil {
		return err
	}
	rep.CRCTroughputWhole = round2(float64(len(data)) / time.Since(start).Seconds() / 1e6)
	rep.CRCDigestWhole = crcWhole.Sum()

	crcRand := mysqlproto.NewDigestHandler()
	pRand := mysqlproto.NewParser(mysqlproto.Config{Handler: crcRand, InitialPhase: mysqlproto.PhaseCommandResponse})
	rng := rand.New(rand.NewSource(20261210))
	start = time.Now()
	if err := feedChunks(pRand, data, 4096, rng); err != nil {
		return err
	}
	if err := pRand.Finish(); err != nil {
		return err
	}
	rep.CRCTroughputRandom = round2(float64(len(data)) / time.Since(start).Seconds() / 1e6)
	rep.CRCDigestRandom = crcRand.Sum()
	rep.DigestEquivalent = rep.CRCDigestWhole == rep.CRCDigestRandom && crcWhole.Rows == crcRand.Rows && crcWhole.Rows == int64(rows)
	fmt.Printf("CRC pipeline: whole=%08x random=%08x equivalent=%v (whole %.1f MB/s, random %.1f MB/s)\n",
		rep.CRCDigestWhole, rep.CRCDigestRandom, rep.DigestEquivalent,
		rep.CRCTroughputWhole, rep.CRCTroughputRandom)

	// ---- In-process correctness spot gates (full suite lives in go test) ----
	rep.Correctness["sequence_wrap_300_rows"] = checkWrap()
	rep.Correctness["duplicate_packet_rejected"] = checkDuplicate()
	rep.Correctness["multipacket_reassembly"] = checkMultiPacket()

	// ---- Assemble gates ----
	rep.Gates = []gate{
		{Name: "throughput_500MBps", Pass: best >= throughputGateMBps, Value: rep.ThroughputBest, Threshold: throughputGateMBps, Unit: "MB/s",
			Detail: fmt.Sprintf("best of %d chunked runs (block=%d)", runs, block)},
		{Name: "per_connection_memory_64KiB", Pass: memMax <= memoryGateBytes, Value: float64(memMax), Threshold: float64(memoryGateBytes), Unit: "bytes",
			Detail: "parser-retained reusable buffer high-water sampled per chunk; rows are streamed, never cached"},
		{Name: "large_stream_chunk_digest_equivalence", Pass: rep.DigestEquivalent, Value: 0, Threshold: 1, Unit: "bool",
			Detail: fmt.Sprintf("crc32 whole=%08x random=%08x", rep.CRCDigestWhole, rep.CRCDigestRandom)},
		{Name: "sequence_wrap_correct", Pass: rep.Correctness["sequence_wrap_300_rows"], Unit: "bool"},
		{Name: "duplicate_rejected_with_offset", Pass: rep.Correctness["duplicate_packet_rejected"], Unit: "bool"},
		{Name: "cross_packet_payload_not_truncated", Pass: rep.Correctness["multipacket_reassembly"], Unit: "bool"},
	}
	rep.Passed = true
	for _, g := range rep.Gates {
		if !g.Pass {
			rep.Passed = false
		}
	}

	if err := os.MkdirAll(reportDir, 0o755); err != nil {
		return err
	}
	full, _ := json.MarshalIndent(rep, "", "  ")
	if err := os.WriteFile(reportDir+"/acceptance-report.json", full, 0o644); err != nil {
		return err
	}
	perf := map[string]any{
		"stream_bytes": rep.StreamBytes, "rows": rep.Rows, "block_size": rep.BlockSize,
		"throughput_mbps_runs": rep.ThroughputRuns, "throughput_mbps_best": rep.ThroughputBest,
		"crc_digest_throughput_whole_mbps":  rep.CRCTroughputWhole,
		"crc_digest_throughput_random_mbps": rep.CRCTroughputRandom,
		"memory_high_water_bytes":           rep.MemoryMaxBytes,
		"digest_equivalent":                 rep.DigestEquivalent, "passed": rep.Passed,
	}
	pb, _ := json.MarshalIndent(perf, "", "  ")
	if err := os.WriteFile(reportDir+"/benchmark-report.json", pb, 0o644); err != nil {
		return err
	}

	fmt.Println("\nAcceptance gates:")
	for _, g := range rep.Gates {
		status := "PASS"
		if !g.Pass {
			status = "FAIL"
		}
		fmt.Printf("  [%s] %-42s %s\n", status, g.Name, g.Detail)
	}
	fmt.Printf("\nreport: %s/acceptance-report.json\n", reportDir)
	if accept && !rep.Passed {
		return fmt.Errorf("acceptance gates failed")
	}
	return nil
}

// feedChunks feeds data in fixed block-sized chunks (or random blocks when rng
// is non-nil), mirroring the supported input modes.
func feedChunks(p *mysqlproto.Parser, data []byte, block int, rng *rand.Rand) error {
	off := 0
	for off < len(data) {
		n := block
		if rng != nil {
			n = 1 + rng.Intn(block)
		}
		if n > len(data)-off {
			n = len(data) - off
		}
		if err := p.Feed(data[off : off+n]); err != nil {
			return err
		}
		off += n
	}
	return nil
}

func round2(v float64) float64 { return float64(int64(v*100+0.5)) / 100 }

func checkWrap() bool {
	cols := []mysqlproto.ColSpec{mysqlproto.DefaultCol("id", mysqlproto.TypeLongLong), mysqlproto.DefaultCol("v", mysqlproto.TypeVarString)}
	rows := make([]mysqlproto.Row, 0, 300)
	for i := 0; i < 300; i++ {
		rows = append(rows, mysqlproto.Row{Values: []mysqlproto.Field{{Data: []byte(fmt.Sprintf("%d", i))}, {Data: []byte("v")}}})
	}
	data := mysqlproto.BuildResultSetBytes(cols, rows, 1, false, 0)
	rec, err := mysqlproto.RunChunkedResultSet(data, mysqlproto.ChunkWhole, 0, 0)
	if err != nil || len(rec.Rows) != 300 {
		return false
	}
	sawWrap := false
	prev := -1
	for _, pb := range rec.Bounds {
		if pb.Seq == 0 && prev == 255 {
			sawWrap = true
		}
		prev = pb.Seq
	}
	return sawWrap
}

func checkDuplicate() bool {
	b := mysqlproto.NewWireBuilder()
	g := mysqlproto.NewSeqGen(1)
	b.WritePacket(g.Next(), mysqlproto.LenEncIntBytes(1))
	colPB := b.WritePacket(g.Next(), mysqlproto.BuildColumnDefPayload("a", mysqlproto.TypeLong, 33, 20, 0, 0))
	b.WritePacket(g.Next(), mysqlproto.BuildEOFPayload(0, 2))
	b.WritePacket(g.Next(), mysqlproto.BuildRowPayload([]mysqlproto.Field{{Data: []byte("1")}}))
	b.WritePacket(g.Next(), mysqlproto.BuildEOFPayload(0, 2))
	faulty := mysqlproto.DuplicatePacketAfter(b.Bytes(), colPB)
	_, err := mysqlproto.RunChunkedResultSet(faulty, mysqlproto.ChunkWhole, 0, 0)
	pe, ok := mysqlproto.AsError(err)
	return ok && pe.Code == mysqlproto.CodeDuplicate
}

func checkMultiPacket() bool {
	const blobSize = mysqlproto.MaxPacketPayload + 1234
	blob := make([]byte, blobSize)
	for i := range blob {
		blob[i] = byte(i * 31)
	}
	b := mysqlproto.NewWireBuilder()
	g := mysqlproto.NewSeqGen(1)
	b.WritePacket(g.Next(), mysqlproto.LenEncIntBytes(2))
	b.WritePacket(g.Next(), mysqlproto.BuildColumnDefPayload("id", mysqlproto.TypeLong, 33, 20, 0, 0))
	b.WritePacket(g.Next(), mysqlproto.BuildColumnDefPayload("data", mysqlproto.TypeLongBlob, 33, 1<<24, 0, 0))
	b.WritePacket(g.Next(), mysqlproto.BuildEOFPayload(0, 2))
	rowPayload := mysqlproto.BuildRowPayload([]mysqlproto.Field{{Data: []byte("7")}, {Data: blob}})
	b.WriteLogical(g, rowPayload)
	b.WritePacket(g.Next(), mysqlproto.BuildEOFPayload(0, 2))
	rec, err := mysqlproto.RunChunkedResultSet(b.Bytes(), mysqlproto.ChunkRandom, 4242, 65536)
	if err != nil || len(rec.Rows) != 1 {
		return false
	}
	got := rec.Rows[0].Values[1].Data
	if len(got) != blobSize {
		return false
	}
	for i := range blob {
		if got[i] != blob[i] {
			return false
		}
	}
	return true
}
