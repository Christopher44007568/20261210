package mysqlproto

import (
	"bytes"
	"fmt"
	"math/rand"
	"strings"
	"testing"
)

func mustCanonicalPhase(t *testing.T, data []byte, mode ChunkMode, seed int64, block int, phase Phase) string {
	t.Helper()
	rec, err := RunChunkedPhase(data, mode, seed, block, phase)
	if err != nil {
		t.Fatalf("unexpected parse error (%s, seed=%d block=%d phase=%s): %v\ncanonical:\n%s", modeName(mode), seed, block, phase, err, rec.Canonical())
	}
	return rec.Canonical()
}

func mustCanonical(t *testing.T, data []byte, mode ChunkMode, seed int64, block int) string {
	return mustCanonicalPhase(t, data, mode, seed, block, PhaseHandshake)
}

func mustCanonicalRS(t *testing.T, data []byte, mode ChunkMode, seed int64, block int) string {
	return mustCanonicalPhase(t, data, mode, seed, block, PhaseCommandResponse)
}

func mustCanonicalErrPhase(t *testing.T, data []byte, mode ChunkMode, seed int64, block int, phase Phase) (string, *Error) {
	t.Helper()
	rec, err := RunChunkedPhase(data, mode, seed, block, phase)
	if err == nil {
		t.Fatalf("expected error for mode %s seed %d phase %s", modeName(mode), seed, phase)
	}
	pe, ok := AsError(err)
	if !ok {
		t.Fatalf("error is not *Error: %T %v", err, err)
	}
	return rec.Canonical(), pe
}

func mustCanonicalErr(t *testing.T, data []byte, mode ChunkMode, seed int64, block int) (string, *Error) {
	return mustCanonicalErrPhase(t, data, mode, seed, block, PhaseHandshake)
}

func mustCanonicalErrRS(t *testing.T, data []byte, mode ChunkMode, seed int64, block int) (string, *Error) {
	return mustCanonicalErrPhase(t, data, mode, seed, block, PhaseCommandResponse)
}

func modeName(m ChunkMode) string {
	switch m {
	case ChunkWhole:
		return "whole"
	case ChunkByte:
		return "byte"
	case ChunkRandom:
		return "random"
	default:
		return "?"
	}
}

func newRand(seed int64) *rand.Rand { return rand.New(rand.NewSource(seed)) }

func assertChunkInvariancePhase(t *testing.T, data []byte, seeds []int64, maxBlock int, phase Phase) {
	t.Helper()
	base := mustCanonicalPhase(t, data, ChunkWhole, 0, 0, phase)
	byteCanon := mustCanonicalPhase(t, data, ChunkByte, 0, 0, phase)
	if byteCanon != base {
		t.Fatalf("byte-wise feeding differs from whole feeding:\n--- whole ---\n%s\n--- byte ---\n%s", base, byteCanon)
	}
	for _, seed := range seeds {
		got := mustCanonicalPhase(t, data, ChunkRandom, seed, maxBlock, phase)
		if got != base {
			t.Fatalf("random chunking seed=%d block=%d differs from whole:\n--- whole ---\n%s\n--- random ---\n%s", seed, maxBlock, base, got)
		}
	}
}

func assertChunkInvariance(t *testing.T, data []byte, seeds []int64, maxBlock int) {
	assertChunkInvariancePhase(t, data, seeds, maxBlock, PhaseHandshake)
}

func assertChunkInvarianceRS(t *testing.T, data []byte, seeds []int64, maxBlock int) {
	assertChunkInvariancePhase(t, data, seeds, maxBlock, PhaseCommandResponse)
}

func TestFullSessionRoundTripAndChunkInvariance(t *testing.T) {
	data := BuildFullSessionBytes(12)
	rec, err := RunChunked(data, ChunkWhole, 0, 0)
	if err != nil {
		t.Fatalf("session parse failed: %v\n%s", err, rec.Canonical())
	}
	if len(rec.Handshakes) != 1 || rec.Handshakes[0].ServerVersionText() != "8.0.36" {
		t.Fatalf("bad handshake: %+v", rec.Handshakes)
	}
	if len(rec.Responses) != 1 || string(rec.Responses[0].Username) != "app" {
		t.Fatalf("bad handshake response: %+v", rec.Responses)
	}
	if len(rec.Commands) != 2 || rec.Commands[0].ID != ComQuery || !strings.Contains(string(rec.Commands[0].Argument), "t0") {
		t.Fatalf("bad commands: %+v", rec.Commands)
	}
	if len(rec.ColumnCounts) != 2 {
		t.Fatalf("expected 2 result sets, got counts %v", rec.ColumnCounts)
	}
	if len(rec.Rows) != 24 {
		t.Fatalf("expected 24 rows, got %d", len(rec.Rows))
	}
	if len(rec.EOFs) != 4 {
		t.Fatalf("expected 4 EOF events, got %d", len(rec.EOFs))
	}
	for _, rs := range []int{0, 1} {
		var names []string
		for _, c := range rec.Columns {
			if c.ResultSet == rs {
				names = append(names, c.Column.NameText())
			}
		}
		if got := strings.Join(names, ","); got != "id,label" {
			t.Fatalf("result set %d column order = %q, want id,label", rs, got)
		}
	}
	assertChunkInvariance(t, data, []int64{1, 2, 3, 42, 20261210}, 37)
}

func TestResultSetEOFStateTransitions(t *testing.T) {
	cols := []ColSpec{DefaultCol("a", TypeLong), DefaultCol("b", TypeVarString)}
	rows := []Row{{Values: []Field{{Data: []byte("1")}, {Data: []byte("x")}}}}
	data := BuildResultSetBytes(cols, rows, 1, false, StatusAutocommit)
	rec, err := RunChunkedResultSet(data, ChunkWhole, 0, 0)
	if err != nil {
		t.Fatalf("parse: %v", err)
	}
	if len(rec.EOFs) != 2 {
		t.Fatalf("want column+row EOF, got %d", len(rec.EOFs))
	}
	if rec.EOFs[0].Where != TermColumns || rec.EOFs[1].Where != TermRows {
		t.Fatalf("EOF locations wrong: %+v %+v", rec.EOFs[0].Where, rec.EOFs[1].Where)
	}
	var sawColToRows, sawRowsToReady bool
	for _, s := range rec.States {
		if s.Old == PhaseColumns && s.New == PhaseRows && s.Offset == rec.EOFs[0].Offset {
			sawColToRows = true
		}
		if s.Old == PhaseRows && s.New == PhaseReady && s.Offset == rec.EOFs[1].Offset {
			sawRowsToReady = true
		}
	}
	if !sawColToRows || !sawRowsToReady {
		t.Fatalf("missing EOF phase transitions: colToRows=%v rowsToReady=%v states=%+v", sawColToRows, sawRowsToReady, rec.States)
	}
}

func TestResultSetDeprecateEOFOKTerminators(t *testing.T) {
	cols := []ColSpec{DefaultCol("a", TypeLong)}
	rows := []Row{{Values: []Field{{Data: []byte("9")}}}, {Values: []Field{{Null: true}}}}
	data := BuildResultSetBytes(cols, rows, 1, true, StatusAutocommit)
	rec, err := RunChunkedResultSet(data, ChunkRandom, 7, 13)
	if err != nil {
		t.Fatalf("parse deprecate-eof stream: %v\n%s", err, rec.Canonical())
	}
	if len(rec.EOFs) != 0 {
		t.Fatalf("deprecate EOF stream should have no EOF events, got %d", len(rec.EOFs))
	}
	var where []TermWhere
	for _, o := range rec.OKs {
		where = append(where, o.Where)
	}
	if len(where) != 2 || where[0] != TermColumns || where[1] != TermRows {
		t.Fatalf("want OK TermColumns+TermRows, got %v", where)
	}
	if len(rec.Rows) != 2 || !rec.Rows[1].Values[0].Null {
		t.Fatalf("rows wrong: %+v", rec.Rows)
	}
	assertChunkInvarianceRS(t, data, []int64{11, 22}, 16)
}

func TestColumnOrderIsPreservedAndDetectable(t *testing.T) {
	colsA := []ColSpec{DefaultCol("zebra", TypeVarString), DefaultCol("alpha", TypeLong), DefaultCol("mid", TypeVarString)}
	rowsA := []Row{{Values: []Field{{Data: []byte("z")}, {Data: []byte("1")}, {Data: []byte("m")}}}}
	streamA := BuildResultSetBytes(colsA, rowsA, 1, false, 0)
	recA, err := RunChunkedResultSet(streamA, ChunkByte, 0, 0)
	if err != nil {
		t.Fatalf("A parse: %v", err)
	}
	var gotOrder []string
	for _, c := range recA.Columns {
		gotOrder = append(gotOrder, c.Column.NameText())
	}
	if strings.Join(gotOrder, ",") != "zebra,alpha,mid" {
		t.Fatalf("parser reordered columns: %v", gotOrder)
	}
	colsB := []ColSpec{DefaultCol("alpha", TypeLong), DefaultCol("zebra", TypeVarString), DefaultCol("mid", TypeVarString)}
	rowsB := []Row{{Values: []Field{{Data: []byte("1")}, {Data: []byte("z")}, {Data: []byte("m")}}}}
	streamB := BuildResultSetBytes(colsB, rowsB, 1, false, 0)
	recB, err := RunChunkedResultSet(streamB, ChunkByte, 0, 0)
	if err != nil {
		t.Fatalf("B parse: %v", err)
	}
	if len(recA.Rows) != len(recB.Rows) {
		t.Fatalf("row counts differ")
	}
	if recA.Canonical() == recB.Canonical() {
		t.Fatalf("column order swap produced identical canonical traces")
	}
}

func TestSequenceWraparoundNoMismatch(t *testing.T) {
	const nrows = 300
	cols := []ColSpec{DefaultCol("id", TypeLongLong), DefaultCol("v", TypeVarString)}
	rows := make([]Row, 0, nrows)
	for i := 0; i < nrows; i++ {
		rows = append(rows, Row{Values: []Field{{Data: []byte(fmt.Sprintf("%d", i))}, {Data: []byte("v")}}})
	}
	data := BuildResultSetBytes(cols, rows, 1, false, 0)
	rec, err := RunChunkedResultSet(data, ChunkWhole, 0, 0)
	if err != nil {
		t.Fatalf("wrap stream parse failed: %v\n%s", err, rec.Canonical())
	}
	if len(rec.Rows) != nrows {
		t.Fatalf("want %d rows after wrap, got %d", nrows, len(rec.Rows))
	}
	var saw255, saw0After bool
	prev := -1
	for _, pb := range rec.Bounds {
		if pb.Seq == 255 {
			saw255 = true
		}
		if saw255 && pb.Seq == 0 && prev == 255 {
			saw0After = true
		}
		prev = pb.Seq
	}
	if !saw255 || !saw0After {
		t.Fatalf("wrap sequence pattern not observed (saw255=%v saw0After=%v)", saw255, saw0After)
	}
	assertChunkInvarianceRS(t, data, []int64{5, 99}, 64)
}

func TestDuplicatePacketRejectedWithStableOffset(t *testing.T) {
	rows := []Row{{Values: []Field{{Data: []byte("1")}}}, {Values: []Field{{Data: []byte("2")}}}}
	b := NewWireBuilder()
	g := NewSeqGen(1)
	b.WritePacket(g.Next(), LenEncIntBytes(1))
	colPB := b.WritePacket(g.Next(), BuildColumnDefPayload("a", TypeLong, 33, 20, 0, 0))
	b.WritePacket(g.Next(), BuildEOFPayload(0, 2))
	for _, r := range rows {
		b.WritePacket(g.Next(), BuildRowPayload(r.Values))
	}
	b.WritePacket(g.Next(), BuildEOFPayload(0, 2))
	data := b.Bytes()
	faulty := DuplicatePacketAfter(data, colPB)

	canonWhole, peWhole := mustCanonicalErrRS(t, faulty, ChunkWhole, 0, 0)
	if peWhole.Code != CodeDuplicate {
		t.Fatalf("want duplicate error, got %s: %v", peWhole.Code, peWhole)
	}
	wantDupOff := colPB.Offset + int64(HeaderSize) + int64(colPB.Length)
	if peWhole.Offset != wantDupOff {
		t.Fatalf("duplicate offset = %d, want %d", peWhole.Offset, wantDupOff)
	}
	canonByte, peByte := mustCanonicalErrRS(t, faulty, ChunkByte, 0, 0)
	canonRand, peRand := mustCanonicalErrRS(t, faulty, ChunkRandom, 123, 8)
	if canonByte != canonWhole || canonRand != canonWhole {
		t.Fatalf("duplicate fault trace differs by chunking:\nwhole:\n%s\nbyte:\n%s\nrand:\n%s", canonWhole, canonByte, canonRand)
	}
	if peByte.Offset != wantDupOff || peRand.Offset != wantDupOff {
		t.Fatalf("error offsets differ: byte=%d rand=%d want=%d", peByte.Offset, peRand.Offset, wantDupOff)
	}
}

func TestSequenceMismatchRejected(t *testing.T) {
	cols := []ColSpec{DefaultCol("a", TypeLong)}
	data := BuildResultSetBytes(cols, []Row{{Values: []Field{{Data: []byte("1")}}}}, 1, false, 0)
	rec0, _ := RunChunkedResultSet(data, ChunkWhole, 0, 0)
	var target *PacketBound
	for i := range rec0.Bounds {
		if rec0.Bounds[i].Seq == 2 {
			target = &rec0.Bounds[i]
			break
		}
	}
	if target == nil {
		t.Fatalf("column def bound not found: %+v", rec0.Bounds)
	}
	faulty := FlipSequenceByte(data, *target)
	_, pe := mustCanonicalErrRS(t, faulty, ChunkWhole, 0, 0)
	if pe.Code != CodeSequence {
		t.Fatalf("want sequence mismatch, got %v", pe)
	}
	if pe.Offset != target.Offset {
		t.Fatalf("error offset %d != packet offset %d", pe.Offset, target.Offset)
	}
	_, peByte := mustCanonicalErrRS(t, faulty, ChunkByte, 0, 0)
	if peByte.Code != CodeSequence || peByte.Offset != target.Offset {
		t.Fatalf("byte mode error %+v", peByte)
	}
}

func TestTruncationErrorPositionsStable(t *testing.T) {
	data := BuildFullSessionBytes(20)
	cuts := []int{1, 2, 3, HeaderSize, HeaderSize + 1, 100, 500, len(data) / 2, len(data) - 7}
	for _, cut := range cuts {
		if cut > len(data) {
			continue
		}
		faulty := TruncateTo(data, cut)
		_, peW := mustCanonicalErr(t, faulty, ChunkWhole, 0, 0)
		_, peB := mustCanonicalErr(t, faulty, ChunkByte, 0, 0)
		_, peR := mustCanonicalErr(t, faulty, ChunkRandom, int64(cut), 16)
		if peB.Code != peW.Code || peR.Code != peW.Code {
			t.Fatalf("cut=%d codes differ whole=%s byte=%s rand=%s", cut, peW.Code, peB.Code, peR.Code)
		}
		if peB.Offset != peW.Offset || peR.Offset != peW.Offset {
			t.Fatalf("cut=%d offsets differ whole=%d byte=%d rand=%d", cut, peW.Offset, peB.Offset, peR.Offset)
		}
		if peW.Code != CodeTruncated {
			t.Fatalf("cut=%d expected truncation, got %s (%s)", cut, peW.Code, peW.Msg)
		}
	}
}

func TestMultiPacketLargePayloadReassembly(t *testing.T) {
	const blobSize = MaxPacketPayload + 5000
	blob := bytes.Repeat([]byte{0xAB}, blobSize)
	b := NewWireBuilder()
	g := NewSeqGen(1)
	b.WritePacket(g.Next(), LenEncIntBytes(2))
	b.WritePacket(g.Next(), BuildColumnDefPayload("id", TypeLong, 33, 20, 0, 0))
	b.WritePacket(g.Next(), BuildColumnDefPayload("data", TypeLongBlob, 33, 1<<24, 0, 0))
	b.WritePacket(g.Next(), BuildEOFPayload(0, 2))
	rowPayload := BuildRowPayload([]Field{{Data: []byte("7")}, {Data: blob}})
	splitBounds := b.WriteLogical(g, rowPayload)
	if splitBounds[0].Length != MaxPacketPayload {
		t.Fatalf("expected first split chunk %d, got %d", MaxPacketPayload, splitBounds[0].Length)
	}
	b.WritePacket(g.Next(), BuildEOFPayload(0, 2))
	data := b.Bytes()

	for _, mode := range []ChunkMode{ChunkWhole, ChunkRandom} {
		rec, err := RunChunkedResultSet(data, mode, 777, 65536)
		if err != nil {
			t.Fatalf("mode %s large split parse failed: %v\n%s", modeName(mode), err, rec.Canonical())
		}
		if len(rec.Rows) != 1 {
			t.Fatalf("mode %s: want 1 row, got %d", modeName(mode), len(rec.Rows))
		}
		row := rec.Rows[0]
		if len(row.Values) != 2 || string(row.Values[0].Data) != "7" {
			t.Fatalf("mode %s: id field wrong: %+v", modeName(mode), row.Values)
		}
		got := row.Values[1].Data
		if len(got) != blobSize || !bytes.Equal(got, blob) {
			t.Fatalf("mode %s: cross-packet blob truncated/corrupt: got %d want %d equal=%v",
				modeName(mode), len(got), blobSize, bytes.Equal(got, blob))
		}
	}
}

func TestMultiPacketExactBoundaryEmptyTerminator(t *testing.T) {
	blobLen := MaxPacketPayload - 5
	blob := bytes.Repeat([]byte{0x5C}, blobLen)
	rowPayload := BuildRowPayload([]Field{{Null: true}, {Data: blob}})
	if len(rowPayload) != MaxPacketPayload {
		t.Fatalf("engineered row length = %d, want %d", len(rowPayload), MaxPacketPayload)
	}
	b := NewWireBuilder()
	g := NewSeqGen(1)
	b.WritePacket(g.Next(), LenEncIntBytes(2))
	b.WritePacket(g.Next(), BuildColumnDefPayload("n", TypeTiny, 33, 1, 0, 0))
	b.WritePacket(g.Next(), BuildColumnDefPayload("d", TypeLongBlob, 33, 1<<24, 0, 0))
	b.WritePacket(g.Next(), BuildEOFPayload(0, 2))
	split := b.WriteLogical(g, rowPayload)
	if len(split) != 2 || split[0].Length != MaxPacketPayload || split[1].Length != 0 {
		t.Fatalf("expected full chunk + empty terminator, got %+v", split)
	}
	b.WritePacket(g.Next(), BuildEOFPayload(0, 2))
	data := b.Bytes()
	rec, err := RunChunkedResultSet(data, ChunkRandom, 31337, 4096)
	if err != nil {
		t.Fatalf("exact-boundary parse failed: %v\n%s", err, rec.Canonical())
	}
	if len(rec.Rows) != 1 || !rec.Rows[0].Values[0].Null {
		t.Fatalf("expected one row with NULL first field: %+v", rec.Rows)
	}
	if got := rec.Rows[0].Values[1].Data; len(got) != blobLen || !bytes.Equal(got, blob) {
		t.Fatalf("exact-boundary blob mismatch: len=%d want %d", len(got), blobLen)
	}
}

func TestParserRetainsNoRowsAndBoundedState(t *testing.T) {
	data := BuildThroughputStream(5000)
	rec := NewRecorder()
	p := NewParser(Config{Handler: rec, OnWirePacket: rec.recordBound, InitialPhase: PhaseCommandResponse})
	const block = 64 * 1024
	var maxMem int64
	for off := 0; off < len(data); off += block {
		end := off + block
		if end > len(data) {
			end = len(data)
		}
		if err := p.Feed(data[off:end]); err != nil {
			t.Fatalf("feed: %v", err)
		}
		if m := p.MemoryBytes(); m > maxMem {
			maxMem = m
		}
	}
	if err := p.Finish(); err != nil {
		t.Fatalf("finish: %v", err)
	}
	if len(rec.Rows) != 5000 {
		t.Fatalf("recorder rows = %d", len(rec.Rows))
	}
	if maxMem > 64*1024 {
		t.Fatalf("parser working memory high-water = %d bytes, exceeds 64KiB", maxMem)
	}
	if p.MemoryBytes() > 64*1024 {
		t.Fatalf("parser retained memory after finish = %d", p.MemoryBytes())
	}
}

func TestDigestStableAcrossChunking(t *testing.T) {
	data := BuildThroughputStream(20000)
	run := func(mode ChunkMode, seed int64) uint32 {
		d := NewDigestHandler()
		p := NewParser(Config{Handler: d, InitialPhase: PhaseCommandResponse})
		switch mode {
		case ChunkWhole:
			if err := p.Feed(data); err != nil {
				t.Fatal(err)
			}
		case ChunkRandom:
			rng := newRand(seed)
			off := 0
			for off < len(data) {
				n := 1 + rng.Intn(4096)
				if n > len(data)-off {
					n = len(data) - off
				}
				if err := p.Feed(data[off : off+n]); err != nil {
					t.Fatal(err)
				}
				off += n
			}
		case ChunkByte:
			one := make([]byte, 1)
			for _, b := range data {
				one[0] = b
				if err := p.Feed(one); err != nil {
					t.Fatal(err)
				}
			}
		}
		if err := p.Finish(); err != nil {
			t.Fatal(err)
		}
		if d.Rows != 20000 {
			t.Fatalf("digest rows=%d", d.Rows)
		}
		return d.Sum()
	}
	base := run(ChunkWhole, 0)
	for _, seed := range []int64{1, 2, 3} {
		if got := run(ChunkRandom, seed); got != base {
			t.Fatalf("digest mismatch seed=%d: %d != %d", seed, got, base)
		}
	}
	if got := run(ChunkByte, 0); got != base {
		t.Fatalf("byte-wise digest mismatch: %d != %d", got, base)
	}
}
