package mysqlproto

import (
	"bytes"
	"encoding/binary"
	"fmt"
)

// ColSpec is a minimal column description for stream generators.
type ColSpec struct {
	Name         string
	Type         byte
	Charset      uint16
	ColumnLength uint32
	Flags        uint16
	Decimals     byte
}

// DefaultCol returns a sensible VARCHAR-ish column spec.
func DefaultCol(name string, typ byte) ColSpec {
	return ColSpec{Name: name, Type: typ, Charset: 33, ColumnLength: 255, Flags: 0, Decimals: 0}
}

// LenEncIntBytes encodes a length-encoded integer.
func LenEncIntBytes(v uint64) []byte {
	var b []byte
	switch {
	case v < 251:
		b = append(b, byte(v))
	case v <= 0xffff:
		b = append(b, 0xfc, byte(v), byte(v>>8))
	case v <= 0xffffff:
		b = append(b, 0xfd, byte(v), byte(v>>8), byte(v>>16))
	default:
		b = append(b, 0xfe)
		var u [8]byte
		binary.LittleEndian.PutUint64(u[:], v)
		b = append(b, u[:]...)
	}
	return b
}

type streamWriter struct {
	b   bytes.Buffer
	seq int
}

func (w *streamWriter) packet(payload []byte) {
	var hdr [4]byte
	hdr[0] = byte(len(payload))
	hdr[1] = byte(len(payload) >> 8)
	hdr[2] = byte(len(payload) >> 16)
	hdr[3] = byte(w.seq & 0xff)
	w.b.Write(hdr[:])
	w.b.Write(payload)
	w.seq = (w.seq + 1) & 0xff
}

// BuildResultSetBytes builds a complete result-set byte stream: column count,
// ordered column definitions, column terminator (EOF or OK), rows and row
// terminator. Sequence ids start at seqStart (normally 1 for a response to
// a seq-0 command) and wrap modulo 256 naturally.
func BuildResultSetBytes(columns []ColSpec, rows []Row, seqStart int, deprecateEOF bool, status uint16) []byte {
	w := &streamWriter{seq: seqStart & 0xff}
	w.packet(LenEncIntBytes(uint64(len(columns))))
	for _, c := range columns {
		w.packet(BuildColumnDefPayload(c.Name, c.Type, c.Charset, c.ColumnLength, c.Flags, c.Decimals))
	}
	if deprecateEOF {
		w.packet(BuildOKPayload(0, 0, status, 0))
	} else {
		w.packet(BuildEOFPayload(0, status))
	}
	for _, row := range rows {
		w.packet(BuildRowPayload(row.Values))
	}
	if deprecateEOF {
		w.packet(BuildOKPayload(0, 0, status, 0))
	} else {
		w.packet(BuildEOFPayload(0, status))
	}
	return w.b.Bytes()
}

// BuildThroughputStream builds a large deterministic result set with 8
// columns and the given number of rows. It is the throughput/memory workload:
// rows are small packets so parser working buffers stay bounded.
func BuildThroughputStream(rows int) []byte {
	cols := []ColSpec{
		DefaultCol("id", TypeLongLong),
		DefaultCol("name", TypeVarString),
		DefaultCol("code", TypeString),
		DefaultCol("note", TypeVarString),
		DefaultCol("qty", TypeLong),
		DefaultCol("price", TypeNewDecimal),
		DefaultCol("tag", TypeVarString),
		DefaultCol("extra", TypeBlob),
	}
	w := &streamWriter{seq: 1}
	w.packet(LenEncIntBytes(uint64(len(cols))))
	for _, c := range cols {
		w.packet(BuildColumnDefPayload(c.Name, c.Type, c.Charset, c.ColumnLength, c.Flags, c.Decimals))
	}
	w.packet(BuildEOFPayload(0, StatusAutocommit|StatusInTrans))

	var rowBuf bytes.Buffer
	for r := 0; r < rows; r++ {
		rowBuf.Reset()
		appendField := func(data []byte) {
			rowBuf.Write(LenEncIntBytes(uint64(len(data))))
			rowBuf.Write(data)
		}
		appendNull := func() { rowBuf.WriteByte(0xfb) }
		appendField([]byte(fmt.Sprintf("%d", r)))
		appendField([]byte(fmt.Sprintf("name-%08d", r)))
		appendField([]byte(fmt.Sprintf("CODE_%04d", r%10000)))
		if r%7 == 0 {
			appendNull()
		} else {
			appendField([]byte("note text payload"))
		}
		appendField([]byte(fmt.Sprintf("%d", r%100000)))
		appendField([]byte(fmt.Sprintf("%.2f", float64(r%100000)/100)))
		if r%3 == 0 {
			appendField(nil) // empty string: first... not first column, safe
		} else {
			appendField([]byte(fmt.Sprintf("tag-%d", r%97)))
		}
		if r%11 == 0 {
			appendNull()
		} else {
			appendField([]byte("x"))
		}
		w.packet(append([]byte(nil), rowBuf.Bytes()...))
	}
	w.packet(BuildEOFPayload(0, StatusAutocommit|StatusInTrans))
	return w.b.Bytes()
}

// BuildFullSessionBytes builds a canonical merged session trace:
// HandshakeV10(seq0), HandshakeResponse41(seq1), auth OK(seq2), then two
// command/result-set cycles whose command packets reset sequence to 0.
func BuildFullSessionBytes(rowsPerSet int) []byte {
	b := NewWireBuilder()
	g := NewSeqGen(0)
	caps := CapProtocol41 | CapSecureConnection | CapPluginAuth | CapConnectWithDB | CapMultiResults
	b.WritePacket(g.Next(), BuildHandshakePayload("8.0.36", 42, caps, 33, StatusAutocommit, "mysql_native_password"))
	auth := make([]byte, 20)
	for i := range auth {
		auth[i] = byte(i*7 + 1)
	}
	b.WritePacket(g.Next(), BuildHandshakeResponsePayload("app", auth, caps, 33, "shop"))
	b.WritePacket(g.Next(), BuildOKPayload(0, 0, StatusAutocommit, 0))
	g.Reset(0)

	cols := []ColSpec{DefaultCol("id", TypeLong), DefaultCol("label", TypeVarString)}
	for cycle := 0; cycle < 2; cycle++ {
		arg := []byte(fmt.Sprintf("SELECT id, label FROM t%d", cycle))
		b.WritePacket(g.Next(), BuildCommandPayload(ComQuery, arg)) // seq 0
		// Result set response chain starts at seq 1.
		rs := BuildResultSetBytes(cols, buildSampleRows(rowsPerSet, cycle), 1, false, StatusAutocommit)
		b.buf.Write(rs) // rs already contains its own headers/seq starting at 1
		// After the result set the next command resets again.
		g.Reset(0)
	}
	return b.Bytes()
}

func buildSampleRows(n, cycle int) []Row {
	rows := make([]Row, 0, n)
	for i := 0; i < n; i++ {
		rows = append(rows, Row{Values: []Field{
			{Data: []byte(fmt.Sprintf("%d", cycle*1000+i))},
			{Data: []byte(fmt.Sprintf("c%d-r%d", cycle, i))},
		}})
	}
	return rows
}
