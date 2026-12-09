package mysqlproto

import (
	"encoding/hex"
	"fmt"
	"math/rand"
	"strings"
)

// StateEvent records a phase transition.
type StateEvent struct {
	Old    Phase
	New    Phase
	Offset int64
	Seq    int
}

// PacketBound records one wire packet boundary (header offset, seq, length).
type PacketBound struct {
	Offset int64
	Seq    int
	Length int
}

// EOFEvent pairs an EOF decode with its terminator position and location.
type EOFEvent struct {
	EOF    *EOF
	Where  TermWhere
	Offset int64
	Seq    int
}

// OKEvent pairs an OK decode with its location.
type OKEvent struct {
	OK     *OK
	Where  TermWhere
	Offset int64
	Seq    int
}

// ErrEvent pairs an ERR decode with its position.
type ErrEvent struct {
	Err    *ErrPacket
	Offset int64
	Seq    int
}

// ColumnEvent records one ordered column definition within a result set.
type ColumnEvent struct {
	Column    *ColumnDef
	Index     int
	ResultSet int
	Offset    int64
	Seq       int
}

// Recorder is a Handler that stores the full decoded event stream. It is used
// by tests and examples; the parser itself never stores rows.
type Recorder struct {
	States       []StateEvent
	Bounds       []PacketBound
	Handshakes   []*HandshakeV10
	Responses    []*HandshakeResponse41
	Commands     []*Command
	ColumnCounts []int
	Columns      []ColumnEvent
	EOFs         []EOFEvent
	OKs          []OKEvent
	Errors       []ErrEvent
	Rows         []*Row

	parseErr *Error
	rsIndex  int
}

// NewRecorder returns an empty Recorder ready to attach to Config.Handler.
func NewRecorder() *Recorder { return &Recorder{} }

func (r *Recorder) recordBound(m PacketMeta) {
	r.Bounds = append(r.Bounds, PacketBound{Offset: m.Offset, Seq: m.Seq, Length: m.Length})
}

// ParseErr returns the terminal parse error, if any.
func (r *Recorder) ParseErr() *Error { return r.parseErr }

func (r *Recorder) OnStateChange(old, next Phase, m PacketMeta) {
	r.States = append(r.States, StateEvent{Old: old, New: next, Offset: m.Offset, Seq: m.Seq})
}

func (r *Recorder) OnHandshake(h *HandshakeV10, m PacketMeta) {
	r.Handshakes = append(r.Handshakes, h)
}

func (r *Recorder) OnHandshakeResponse(h *HandshakeResponse41, m PacketMeta) {
	r.Responses = append(r.Responses, h)
}

func (r *Recorder) OnCommand(c *Command, m PacketMeta) {
	r.Commands = append(r.Commands, c)
}

func (r *Recorder) OnColumnCount(count int, m PacketMeta) {
	r.ColumnCounts = append(r.ColumnCounts, count)
	r.rsIndex = len(r.ColumnCounts) - 1
}

func (r *Recorder) OnColumn(c *ColumnDef, index int, m PacketMeta) {
	r.Columns = append(r.Columns, ColumnEvent{
		Column: c, Index: index, ResultSet: r.rsIndex, Offset: m.Offset, Seq: m.Seq,
	})
}

func (r *Recorder) OnEOF(e *EOF, where TermWhere, m PacketMeta) {
	r.EOFs = append(r.EOFs, EOFEvent{EOF: e, Where: where, Offset: m.Offset, Seq: m.Seq})
}

func (r *Recorder) OnOK(o *OK, where TermWhere, m PacketMeta) {
	r.OKs = append(r.OKs, OKEvent{OK: o, Where: where, Offset: m.Offset, Seq: m.Seq})
}

func (r *Recorder) OnError(e *ErrPacket, m PacketMeta) {
	r.Errors = append(r.Errors, ErrEvent{Err: e, Offset: m.Offset, Seq: m.Seq})
}

func (r *Recorder) OnRow(row *Row, m PacketMeta) {
	r.Rows = append(r.Rows, row)
}

// SetParseErr records the terminal error returned by Feed/Finish.
func (r *Recorder) SetParseErr(e *Error) { r.parseErr = e }

// ChunkMode selects how a byte stream is sliced into Feed calls.
type ChunkMode int

const (
	// ChunkWhole feeds the entire stream in one call.
	ChunkWhole ChunkMode = iota
	// ChunkByte feeds exactly one byte per call.
	ChunkByte
	// ChunkRandom feeds pseudo-random blocks whose sizes are in [1, maxBlock].
	ChunkRandom
)

// RunChunked parses a full-session stream (starting with HandshakeV10) with a
// fresh parser using the given feeding strategy and returns the recorder plus
// the terminal error. The same bytes produce identical Canonical traces for
// every mode.
func RunChunked(data []byte, mode ChunkMode, seed int64, maxBlock int) (*Recorder, error) {
	return RunChunkedPhase(data, mode, seed, maxBlock, PhaseHandshake)
}

// RunChunkedResultSet parses a server-to-client result-set stream whose first
// packet is the column count (response chain starting at the given sequence).
func RunChunkedResultSet(data []byte, mode ChunkMode, seed int64, maxBlock int) (*Recorder, error) {
	return RunChunkedPhase(data, mode, seed, maxBlock, PhaseCommandResponse)
}

// RunChunkedPhase is the phase-selectable chunked runner.
func RunChunkedPhase(data []byte, mode ChunkMode, seed int64, maxBlock int, initial Phase) (*Recorder, error) {
	rec := NewRecorder()
	p := NewParser(Config{
		Handler:      rec,
		OnWirePacket: rec.recordBound,
		InitialPhase: initial,
	})
	var err error
	switch mode {
	case ChunkWhole:
		err = p.Feed(data)
		if err == nil {
			err = p.Finish()
		}
	case ChunkByte:
		for _, b := range data {
			if ferr := p.Feed([]byte{b}); ferr != nil {
				err = ferr
				break
			}
		}
		if err == nil {
			err = p.Finish()
		}
	case ChunkRandom:
		if maxBlock < 1 {
			maxBlock = 32
		}
		rng := rand.New(rand.NewSource(seed))
		off := 0
		for off < len(data) {
			n := 1 + rng.Intn(maxBlock)
			if n > len(data)-off {
				n = len(data) - off
			}
			if ferr := p.Feed(data[off : off+n]); ferr != nil {
				err = ferr
				break
			}
			off += n
		}
		if err == nil {
			err = p.Finish()
		}
	}
	if pe, ok := AsError(err); ok {
		rec.SetParseErr(pe)
	}
	return rec, err
}

// Canonical renders the complete observable parse outcome as a deterministic
// string. It is the equivalence oracle for chunking invariance: packet
// boundaries, ordered columns, ordered rows, state transitions and error
// positions all appear here.
func (r *Recorder) Canonical() string {
	var b strings.Builder
	b.WriteString("BOUNDS\n")
	for _, pb := range r.Bounds {
		fmt.Fprintf(&b, "P off=%d seq=%d len=%d\n", pb.Offset, pb.Seq, pb.Length)
	}
	b.WriteString("STATES\n")
	for _, s := range r.States {
		fmt.Fprintf(&b, "S %s>%s off=%d seq=%d\n", s.Old, s.New, s.Offset, s.Seq)
	}
	b.WriteString("HANDSHAKES\n")
	for _, h := range r.Handshakes {
		fmt.Fprintf(&b, "H ver=%d srv=%q cid=%d cap=0x%08x charset=%d status=0x%04x auth1=%s auth2=%s plugin=%q\n",
			h.ProtocolVersion, string(h.ServerVersion), h.ConnectionID, h.Capability, h.Charset,
			h.StatusFlags, hex.EncodeToString(h.AuthDataPart1), hex.EncodeToString(h.AuthDataPart2), string(h.AuthPluginName))
	}
	b.WriteString("RESPONSES\n")
	for _, h := range r.Responses {
		fmt.Fprintf(&b, "R cap=0x%08x max=%d charset=%d user=%q auth=%s db=%q plugin=%q\n",
			h.Capability, h.MaxPacket, h.Charset, string(h.Username),
			hex.EncodeToString(h.AuthResponse), string(h.Database), string(h.PluginName))
	}
	b.WriteString("COMMANDS\n")
	for _, c := range r.Commands {
		fmt.Fprintf(&b, "C id=0x%02x name=%s arg=%s\n", c.ID, c.Name, hex.EncodeToString(c.Argument))
	}
	b.WriteString("COLUMN_COUNTS\n")
	for i, n := range r.ColumnCounts {
		fmt.Fprintf(&b, "CC rs=%d n=%d\n", i, n)
	}
	b.WriteString("COLUMNS\n")
	for _, c := range r.Columns {
		col := c.Column
		fmt.Fprintf(&b, "COL rs=%d idx=%d off=%d seq=%d name=%q org=%q table=%q schema=%q cat=%q type=%s(0x%02x) charset=%d len=%d flags=0x%04x dec=%d\n",
			c.ResultSet, c.Index, c.Offset, c.Seq,
			string(col.Name), string(col.OrgName), string(col.Table), string(col.Schema), string(col.Catalog),
			col.TypeNameText(), col.Type, col.Charset, col.ColumnLength, col.Flags, col.Decimals)
	}
	b.WriteString("EOFS\n")
	for _, e := range r.EOFs {
		fmt.Fprintf(&b, "EOF where=%d off=%d seq=%d warn=%d status=0x%04x\n",
			e.Where, e.Offset, e.Seq, e.EOF.Warnings, e.EOF.StatusFlags)
	}
	b.WriteString("OKS\n")
	for _, o := range r.OKs {
		fmt.Fprintf(&b, "OK where=%d off=%d seq=%d aff=%d lid=%d status=0x%04x warn=%d info=%s\n",
			o.Where, o.Offset, o.Seq, o.OK.AffectedRows, o.OK.LastInsertID, o.OK.StatusFlags,
			o.OK.Warnings, hex.EncodeToString(o.OK.Info))
	}
	b.WriteString("ERRORS\n")
	for _, e := range r.Errors {
		fmt.Fprintf(&b, "E off=%d seq=%d code=%d state=%q msg=%q\n",
			e.Offset, e.Seq, e.Err.Code, e.Err.SQLState, string(e.Err.Message))
	}
	b.WriteString("ROWS\n")
	for ri, row := range r.Rows {
		fmt.Fprintf(&b, "ROW i=%d n=%d", ri, len(row.Values))
		for _, f := range row.Values {
			if f.Null {
				b.WriteString(" NULL")
			} else {
				b.WriteString(" ")
				b.WriteString(hex.EncodeToString(f.Data))
			}
		}
		b.WriteByte('\n')
	}
	b.WriteString("PARSE_ERR\n")
	if r.parseErr != nil {
		fmt.Fprintf(&b, "PE code=%s off=%d seq=%d msg=%s\n", r.parseErr.Code, r.parseErr.Offset, r.parseErr.Seq, r.parseErr.Msg)
	}
	return b.String()
}

// RowSignature returns the ordered column names and row values as a compact
// human-readable summary used by acceptance reports. Column order is preserved.
func (r *Recorder) RowSignature() (columns []string, rows [][]string) {
	if len(r.Columns) > 0 {
		lastRS := r.Columns[len(r.Columns)-1].ResultSet
		for _, c := range r.Columns {
			if c.ResultSet == lastRS {
				columns = append(columns, c.Column.NameText())
			}
		}
	}
	for _, row := range r.Rows {
		vals := make([]string, len(row.Values))
		for i, f := range row.Values {
			if f.Null {
				vals[i] = "<NULL>"
			} else {
				vals[i] = f.String()
			}
		}
		rows = append(rows, vals)
	}
	return columns, rows
}
