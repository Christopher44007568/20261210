package mysqlproto

import (
	"strings"
	"testing"
)

func TestErrMidResultSetTerminatesWithPosition(t *testing.T) {
	b := NewWireBuilder()
	g := NewSeqGen(1)
	b.WritePacket(g.Next(), LenEncIntBytes(1))                                     // column count seq1
	b.WritePacket(g.Next(), BuildColumnDefPayload("a", TypeLong, 33, 20, 0, 0))    // seq2
	b.WritePacket(g.Next(), BuildEOFPayload(0, 2))                                 // column EOF seq3
	b.WritePacket(g.Next(), BuildRowPayload([]Field{{Data: []byte("1")}}))         // row seq4
	b.WritePacket(g.Next(), BuildErrPayload(1064, "42000", "syntax error near x")) // ERR seq5
	data := b.Bytes()

	// ERR packets are protocol-level server errors delivered through OnError;
	// the parser itself only returns an error for framing/sequence problems.
	rec2, ferr := RunChunkedResultSet(data, ChunkWhole, 0, 0)
	if ferr != nil {
		t.Fatalf("server ERR should be a delivered event, not a parser error: %v", ferr)
	}
	if len(rec2.Errors) != 1 || rec2.Errors[0].Err.Code != 1064 || rec2.Errors[0].Err.SQLState != "42000" {
		t.Fatalf("bad ERR event: %+v", rec2.Errors)
	}
	if !strings.Contains(rec2.Errors[0].Err.MessageText(), "syntax error") {
		t.Fatalf("ERR message lost: %q", rec2.Errors[0].Err.MessageText())
	}
	last := rec2.States[len(rec2.States)-1]
	if last.New != PhaseReady {
		t.Fatalf("after ERR exchange phase = %s, want ready", last.New)
	}
	assertChunkInvarianceRS(t, data, []int64{3, 99}, 11)
}

func TestCommandOKCyclesResetSequence(t *testing.T) {
	b := NewWireBuilder()
	g := NewSeqGen(0)
	// Two COM_PING -> OK cycles; each command chain restarts at seq 0.
	for cycle := 0; cycle < 2; cycle++ {
		b.WritePacket(g.Next(), BuildCommandPayload(ComPing, nil)) // seq 0
		g.Reset(1)
		b.WritePacket(g.Next(), BuildOKPayload(0, 0, StatusAutocommit, 0)) // seq 1
		g.Reset(0)
	}
	data := b.Bytes()
	rec := NewRecorder()
	p := NewParser(Config{Handler: rec, OnWirePacket: rec.recordBound, InitialPhase: PhaseReady})
	if err := p.Feed(data); err != nil {
		t.Fatalf("feed: %v", err)
	}
	if err := p.Finish(); err != nil {
		t.Fatalf("finish: %v", err)
	}
	if len(rec.Commands) != 2 || rec.Commands[0].ID != ComPing || rec.Commands[1].ID != ComPing {
		t.Fatalf("commands: %+v", rec.Commands)
	}
	if len(rec.OKs) != 2 || rec.OKs[0].Where != TermResponse || rec.OKs[1].Where != TermResponse {
		t.Fatalf("OK events: %+v", rec.OKs)
	}
	// Boundary sequence pattern must contain two seq=0 command headers.
	zeros := 0
	for _, pb := range rec.Bounds {
		if pb.Seq == 0 {
			zeros++
		}
	}
	if zeros != 2 {
		t.Fatalf("expected 2 reset seq-0 command packets, got %d bounds=%+v", zeros, rec.Bounds)
	}
}

func TestSemanticErrorPositionStableAcrossChunking(t *testing.T) {
	cols := []ColSpec{DefaultCol("a", TypeLong)}
	data := BuildResultSetBytes(cols, []Row{{Values: []Field{{Data: []byte("1")}}}}, 1, false, 0)
	rec0, _ := RunChunkedResultSet(data, ChunkWhole, 0, 0)
	var colPB *PacketBound
	for i := range rec0.Bounds {
		if rec0.Bounds[i].Seq == 2 {
			colPB = &rec0.Bounds[i]
			break
		}
	}
	if colPB == nil {
		t.Fatalf("column bound missing")
	}
	// ColumnDef41 fixed-fields length marker (0x0c) sits after the six
	// length-encoded strings; for this builder its payload offset is 19.
	markerOff := int(colPB.Offset) + HeaderSize + 19
	if data[markerOff] != 0x0c {
		t.Fatalf("expected 0x0c marker at %d, got 0x%02x (layout drifted)", markerOff, data[markerOff])
	}
	faulty := append([]byte(nil), data...)
	faulty[markerOff] = 0x0d

	canonW, peW := mustCanonicalErrRS(t, faulty, ChunkWhole, 0, 0)
	if peW.Code != CodeProtocol || peW.Offset != colPB.Offset {
		t.Fatalf("want protocol error at column packet offset %d, got %+v", colPB.Offset, peW)
	}
	canonB, peB := mustCanonicalErrRS(t, faulty, ChunkByte, 0, 0)
	canonR, peR := mustCanonicalErrRS(t, faulty, ChunkRandom, 555, 7)
	if canonB != canonW || canonR != canonW {
		t.Fatalf("semantic error trace differs by chunking")
	}
	if peB.Offset != colPB.Offset || peR.Offset != colPB.Offset {
		t.Fatalf("error offsets unstable: byte=%d rand=%d want=%d", peB.Offset, peR.Offset, colPB.Offset)
	}
}

func TestEmptyStreamFinishIsClean(t *testing.T) {
	p := NewParser(Config{InitialPhase: PhaseHandshake})
	if err := p.Finish(); err != nil {
		t.Fatalf("empty stream should finish cleanly: %v", err)
	}
}

func TestDefaultParserAutoRoutesResultSetCapture(t *testing.T) {
	cols := []ColSpec{DefaultCol("a", TypeLong)}
	data := BuildResultSetBytes(cols, []Row{{Values: []Field{{Data: []byte("42")}}}}, 1, false, 0)
	rec := NewRecorder()
	p := NewParser(Config{Handler: rec, OnWirePacket: rec.recordBound}) // default PhaseHandshake
	if err := p.Feed(data); err != nil {
		t.Fatalf("default parser should auto-route result-set capture: %v", err)
	}
	if err := p.Finish(); err != nil {
		t.Fatalf("finish: %v", err)
	}
	if len(rec.ColumnCounts) != 1 || len(rec.Rows) != 1 || rec.Rows[0].Values[0].String() != "42" {
		t.Fatalf("auto-route result wrong: counts=%v rows=%+v", rec.ColumnCounts, rec.Rows)
	}
	if p.Phase() != PhaseReady {
		t.Fatalf("phase after result set = %s, want ready", p.Phase())
	}
}
