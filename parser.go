package mysqlproto

import "unsafe"

// Phase is the session state of the semantic parser. It makes the pre/post
// EOF states explicit so callers can verify ordering.
type Phase int

const (
	// PhaseHandshake is the initial state, expecting HandshakeV10.
	PhaseHandshake Phase = iota
	// PhaseAuth is after the server handshake: the merged stream next carries
	// the client HandshakeResponse41, then the server auth result.
	PhaseAuth
	// PhaseReady is a command boundary: the next packet is a client command
	// whose sequence id resets to 0.
	PhaseReady
	// PhaseCommandResponse is after a command: waiting for column count,
	// OK or ERR.
	PhaseCommandResponse
	// PhaseColumns is inside a result set: reading column definitions and the
	// column terminator (classic EOF or DEPRECATE_EOF OK).
	PhaseColumns
	// PhaseRows is reading row packets until the row terminator.
	PhaseRows
	// PhaseClosed is after COM_QUIT.
	PhaseClosed
)

// String returns a stable symbolic phase name.
func (p Phase) String() string {
	switch p {
	case PhaseHandshake:
		return "handshake"
	case PhaseAuth:
		return "auth"
	case PhaseReady:
		return "ready"
	case PhaseCommandResponse:
		return "command_response"
	case PhaseColumns:
		return "columns"
	case PhaseRows:
		return "rows"
	case PhaseClosed:
		return "closed"
	default:
		return "unknown"
	}
}

// TermWhere identifies which EOF/OK terminator an event belongs to.
type TermWhere int

const (
	// TermColumns terminates the column-definition list.
	TermColumns TermWhere = iota
	// TermRows terminates the row stream.
	TermRows
	// TermResponse terminates a non-result-set command response.
	TermResponse
	// TermAuth is the handshake/auth result.
	TermAuth
)

// Handler receives decoded semantic events. Any handler implementation must
// not assume the byte slices remain valid after the callback returns; the
// parser copies decoded values into owned structures.
type Handler interface {
	OnStateChange(old, next Phase, meta PacketMeta)
	OnHandshake(h *HandshakeV10, meta PacketMeta)
	OnHandshakeResponse(h *HandshakeResponse41, meta PacketMeta)
	OnCommand(c *Command, meta PacketMeta)
	OnColumnCount(count int, meta PacketMeta)
	OnColumn(col *ColumnDef, index int, meta PacketMeta)
	OnEOF(e *EOF, where TermWhere, meta PacketMeta)
	OnOK(o *OK, where TermWhere, meta PacketMeta)
	OnError(e *ErrPacket, meta PacketMeta)
	OnRow(r *Row, meta PacketMeta)
}

// RowFieldHandler is an optional high-performance row sink. When the Handler
// implements it, the parser delivers fields directly from stream buffers
// (zero-copy in the common case) and does not materialize a []Row. The data
// slice passed to OnRowField is valid only for the duration of the call.
type RowFieldHandler interface {
	OnRowBegin(meta PacketMeta, ncol int)
	OnRowField(meta PacketMeta, col int, isNull bool, data []byte)
	OnRowEnd(meta PacketMeta)
}

// NopHandler discards all events; embed it to implement only some callbacks.
type NopHandler struct{}

func (NopHandler) OnStateChange(Phase, Phase, PacketMeta)               {}
func (NopHandler) OnHandshake(*HandshakeV10, PacketMeta)                {}
func (NopHandler) OnHandshakeResponse(*HandshakeResponse41, PacketMeta) {}
func (NopHandler) OnCommand(*Command, PacketMeta)                       {}
func (NopHandler) OnColumnCount(int, PacketMeta)                        {}
func (NopHandler) OnColumn(*ColumnDef, int, PacketMeta)                 {}
func (NopHandler) OnEOF(*EOF, TermWhere, PacketMeta)                    {}
func (NopHandler) OnOK(*OK, TermWhere, PacketMeta)                      {}
func (NopHandler) OnError(*ErrPacket, PacketMeta)                       {}
func (NopHandler) OnRow(*Row, PacketMeta)                               {}

// Config configures a Parser.
type Config struct {
	// Handler receives events; nil uses NopHandler.
	Handler Handler
	// InitialPhase selects where the stream starts. Default PhaseHandshake
	// (a full session beginning with HandshakeV10). Use PhaseCommandResponse
	// for a server-to-client result-set-only capture.
	InitialPhase Phase
	// DeprecateEOF forces the OK-terminator result-set style. When nil the
	// parser infers the style from capability flags and packet structure.
	DeprecateEOF *bool
	// MaxControlMessage caps accumulated control/terminator payload bytes.
	// It only bounds small control messages; row fields stream directly.
	MaxControlMessage int
	// OnWirePacket, if set, is invoked for every accepted wire packet after
	// sequence validation, with its header metadata. Used by tests to compare
	// packet boundaries across feeding strategies.
	OnWirePacket func(PacketMeta)
}

// Stats reports parser counters.
type Stats struct {
	Bytes       int64
	Packets     int64
	LogicalMsgs int64
	Columns     int64
	Rows        int64
	EOFs        int64
	OKs         int64
	Errors      int64
	Duplicates  int64
	SeqErrors   int64
}

type msgRoute int

const (
	routeControl    msgRoute = iota // accumulate payload into msgBuf, decode at end
	routeRowStream                  // incremental row decoder (bounded state)
	routeRowGuessOK                 // leading 0x00 row/OK ambiguity: accumulate
)

// framePhase is the low-level framing state within one Feed stream.
type framePhase int

const (
	frHeader  framePhase = iota // assembling a 4-byte packet header
	frPayload                   // consuming the current packet payload
)

// Parser is a push-style, chunk-incremental MySQL protocol stream parser.
//
// A Parser is not safe for concurrent use by multiple goroutines; one Parser
// per connection. It never caches historical rows: row values are delivered
// through Handler.OnRow and the decoder state for the current row is released
// immediately afterwards.
type Parser struct {
	cfg Config
	h   Handler

	phase    Phase
	authStep int // PhaseAuth: 0 = client response next, 1 = server auth result next

	// stream position: absolute offset of the next byte the state machine
	// will consume.
	pos int64

	// framing state
	hdr     [HeaderSize]byte
	hdrN    int
	fr      framePhase
	curSeq  byte
	curLen  uint32
	curOff  int64
	payLeft uint32
	full    bool // current wire packet payload length == MaxPacketPayload

	// sequence tracking (modulo 256, wrap-safe)
	seqExpect int
	seqSynced bool
	prevSeq   int

	// logical-message assembly across 0xFFFFFF continuation packets
	cont bool // previous wire packet was a full chunk; logical message open

	// message routing / assembly for the current logical message
	route        msgRoute
	msgBuf       []byte
	rowDec       *rowDecoder
	rowCompleted bool
	rowFields    []Field
	logMeta      PacketMeta
	fastRows     bool

	// active result-set schema (current result set only, never history)
	colCount int
	colSeen  int
	cols     []*ColumnDef

	deprecateEOF bool

	err   *Error
	stats Stats
}

// NewParser creates a parser with the given config (zero Config is usable).
func NewParser(cfg Config) *Parser {
	h := cfg.Handler
	if h == nil {
		h = NopHandler{}
	}
	maxCtrl := cfg.MaxControlMessage
	if maxCtrl <= 0 {
		maxCtrl = 1 << 20 // 1 MiB defensive cap for control packets
	}
	cfg.MaxControlMessage = maxCtrl
	p := &Parser{
		cfg:          cfg,
		h:            h,
		phase:        cfg.InitialPhase,
		deprecateEOF: cfg.DeprecateEOF != nil && *cfg.DeprecateEOF,
	}
	if _, ok := h.(RowFieldHandler); ok {
		p.fastRows = true
	}
	if cfg.DeprecateEOF == nil {
		// Content-based disambiguation still works without the flag.
		p.deprecateEOF = false
	}
	// Reusable incremental row decoder; its emitter is a Parser method value
	// allocated once.
	p.rowDec = newRowDecoder(0, p.emitRowField)
	return p
}

// Phase returns the current semantic phase.
func (p *Parser) Phase() Phase { return p.phase }

// Stats returns a copy of the counters.
func (p *Parser) Stats() Stats { return p.stats }

// Columns returns the ordered column definitions of the active result set.
// The returned slice must not be modified by callers.
func (p *Parser) Columns() []*ColumnDef { return p.cols }

// MemoryBytes reports the capacity of parser-retained reusable buffers. It is
// the parser's own per-connection working memory (excluding event objects
// retained by the Handler and the caller-supplied input slices).
func (p *Parser) MemoryBytes() int64 {
	var n int64
	n += int64(cap(p.msgBuf))
	ptr := int64(unsafe.Sizeof(uintptr(0)))
	n += int64(cap(p.cols)) * ptr
	if p.rowDec != nil {
		n += int64(cap(p.rowDec.cur))
		n += int64(cap(p.rowDec.prefix))
	}
	n += int64(cap(p.rowFields)) * ptr
	return n + int64(len(p.hdr))
}

// Feed injects the next chunk of the byte stream. Chunk boundaries are
// arbitrary: byte-at-a-time and large-block feeding produce identical events
// and error offsets.
func (p *Parser) Feed(data []byte) error {
	if p.err != nil {
		return p.err
	}
	p.stats.Bytes += int64(len(data))
	i := 0
	for i < len(data) {
		if p.fr == frHeader {
			need := HeaderSize - p.hdrN
			take := need
			if take > len(data)-i {
				take = len(data) - i
			}
			copy(p.hdr[p.hdrN:], data[i:i+take])
			p.hdrN += take
			i += take
			p.pos += int64(take)
			if p.hdrN < HeaderSize {
				return nil // wait for the rest of the header
			}
			// Header complete; p.pos now points just past the 4 header bytes.
			p.curOff = p.pos - HeaderSize
			p.curLen = uint32(p.hdr[0]) | uint32(p.hdr[1])<<8 | uint32(p.hdr[2])<<16
			p.curSeq = p.hdr[3]
			p.hdrN = 0
			p.payLeft = p.curLen
			p.full = p.curLen == MaxPacketPayload
			if e := p.checkSequence(); e != nil {
				return p.fail(e)
			}
			if p.cfg.OnWirePacket != nil {
				p.cfg.OnWirePacket(p.meta())
			}
			p.beginMessage()
			p.fr = frPayload
			if p.payLeft == 0 {
				p.endPacket()
				p.fr = frHeader
				if p.err != nil {
					return p.err
				}
			}
			continue
		}

		// Payload bytes of the current wire packet.
		n := int(p.payLeft)
		if n > len(data)-i {
			n = len(data) - i
		}
		if n > 0 {
			chunk := data[i : i+n]
			if e := p.handlePayloadChunk(chunk); e != nil {
				return p.fail(e)
			}
			i += n
			p.pos += int64(n)
			p.payLeft -= uint32(n)
		}
		if p.payLeft == 0 {
			p.endPacket()
			p.fr = frHeader
			if p.err != nil {
				return p.err
			}
		}
	}
	return nil
}

// Finish signals end of input and validates framing completeness. It returns
// the same deterministic *Error (with absolute offset) for a truncated stream
// regardless of the chunking used.
func (p *Parser) Finish() error {
	if p.err != nil {
		return p.err
	}
	if p.hdrN > 0 {
		off := p.pos - int64(p.hdrN)
		return p.fail(newError(CodeTruncated, off, -1, "stream ended after %d of 4 header bytes", p.hdrN))
	}
	if p.payLeft > 0 {
		return p.fail(newError(CodeTruncated, p.curOff, int(p.curSeq),
			"stream ended with %d payload byte(s) missing for packet length %d", p.payLeft, p.curLen))
	}
	if p.phase == PhaseColumns && p.colSeen < p.colCount {
		return p.fail(newError(CodeTruncated, p.curOff, int(p.curSeq),
			"result set declares %d columns but only %d column definition(s) arrived", p.colCount, p.colSeen))
	}
	if p.phase == PhaseCommandResponse || p.phase == PhaseRows {
		return p.fail(newError(CodeTruncated, p.curOff, int(p.curSeq),
			"stream ended before the result-set/command terminator in phase %s", p.phase))
	}
	return nil
}

func (p *Parser) fail(e *Error) error {
	if e.Code == CodeDuplicate {
		p.stats.Duplicates++
	}
	if e.Code == CodeSequence {
		p.stats.SeqErrors++
	}
	p.err = e
	return e
}

func (p *Parser) meta() PacketMeta {
	return PacketMeta{Seq: int(p.curSeq), Offset: p.curOff, Length: int(p.curLen)}
}

// checkSequence validates the header sequence id with modulo-256 arithmetic so
// the 255 -> 0 wraparound never desynchronizes message matching. Immediate
// repeats are reported as duplicate packets.
func (p *Parser) checkSequence() *Error {
	m := p.meta()
	p.stats.Packets++
	if !p.seqSynced {
		p.seqSynced = true
		p.prevSeq = m.Seq
		p.seqExpect = (m.Seq + 1) & 0xff
		return nil
	}
	if m.Seq == p.prevSeq {
		return newError(CodeDuplicate, m.Offset, m.Seq,
			"packet sequence %d repeated; duplicate packets are rejected", m.Seq)
	}
	if m.Seq != p.seqExpect {
		return newError(CodeSequence, m.Offset, m.Seq,
			"expected sequence %d (mod 256), got %d; sequence chain mismatch", p.seqExpect, m.Seq)
	}
	p.prevSeq = m.Seq
	p.seqExpect = (m.Seq + 1) & 0xff
	return nil
}

// resetSequenceAtBoundary arms the expected next sequence for a fresh exchange.
// A client command (and the handshake) starts its chain at sequence 0.
func (p *Parser) resetSequenceAtBoundary(expected int) {
	p.seqExpect = expected & 0xff
	p.prevSeq = -1 // a seq 0 packet after reset is not a duplicate
}

func (p *Parser) transition(next Phase, m PacketMeta) {
	if next == p.phase {
		return
	}
	old := p.phase
	p.phase = next
	p.h.OnStateChange(old, next, m)
}

// beginMessage prepares assembly state for a new logical message. When the
// previous wire packet was a 0xFFFFFF full chunk, the same logical message
// continues and its assembly state is reused.
func (p *Parser) beginMessage() {
	if p.cont {
		// Continuation of the same logical payload: keep route/msgBuf/row.
		return
	}
	p.logMeta = p.meta()
	p.route = routeControl
	p.msgBuf = p.msgBuf[:0]
	p.rowCompleted = false
	p.rowFields = nil
}

func (p *Parser) handlePayloadChunk(chunk []byte) *Error {
	// Lazy route classification for the row phase (first byte decides).
	if p.phase == PhaseRows && !p.cont && p.route == routeControl && len(p.msgBuf) == 0 {
		b := chunk[0]
		switch {
		case b == MarkerEOF && p.curLen <= 9:
			p.route = routeControl // tiny EOF terminator, accumulate and decode
		case b == MarkerErr:
			p.route = routeControl
		case b == MarkerOK:
			// Ambiguous with a row whose first field is an empty string;
			// accumulate and disambiguate by strict column-ordered decode.
			p.route = routeRowGuessOK
		default:
			p.route = routeRowStream
			p.beginRow()
			// Fast contiguous path: the whole row payload is present in this
			// chunk (the common case for small rows and realistic feed blocks).
			if len(chunk) == int(p.curLen) && p.curLen < MaxPacketPayload {
				if e := p.parseRowContiguous(chunk); e != nil {
					return e
				}
				p.rowCompleted = true
				return nil
			}
			if e := p.rowDec.feed(chunk); e != nil {
				return newError(CodeProtocol, p.curOff, int(p.curSeq), "%s", e.Msg)
			}
			if p.rowDec.done {
				p.rowCompleted = true
			}
			return nil
		}
	}

	switch p.route {
	case routeRowStream:
		if p.rowCompleted {
			return nil
		}
		if e := p.rowDec.feed(chunk); e != nil {
			return newError(CodeProtocol, p.curOff, int(p.curSeq), "%s", e.Msg)
		}
		if p.rowDec.done {
			p.rowCompleted = true
		}
	default:
		if len(p.msgBuf)+len(chunk) > p.cfg.MaxControlMessage {
			return newError(CodeLimit, p.curOff, int(p.curSeq),
				"control message exceeds %d byte cap", p.cfg.MaxControlMessage)
		}
		p.msgBuf = append(p.msgBuf, chunk...)
	}
	return nil
}

// beginRow prepares per-row emission state for the current logical row.
func (p *Parser) beginRow() {
	if p.fastRows {
		p.h.(RowFieldHandler).OnRowBegin(p.logMeta, p.colCount)
	} else {
		p.rowFields = make([]Field, 0, p.colCount)
	}
	p.rowDec.reset(p.colCount)
}

// emitRowField is the single field sink used by both the contiguous and
// incremental row decoders. For fast handlers data is a zero-copy view valid
// only during the call; for the materialized OnRow path it is copied.
func (p *Parser) emitRowField(col int, null bool, data []byte) {
	if p.fastRows {
		p.h.(RowFieldHandler).OnRowField(p.logMeta, col, null, data)
		return
	}
	if null {
		p.rowFields = append(p.rowFields, Field{Null: true})
		return
	}
	p.rowFields = append(p.rowFields, Field{Data: append([]byte(nil), data...)})
}

// parseRowContiguous decodes a complete row held in one contiguous payload,
// emitting fields in column order and requiring exact byte consumption.
func (p *Parser) parseRowContiguous(payload []byte) *Error {
	r := newReader(payload)
	for col := 0; col < p.colCount; col++ {
		v, isNull, err := r.lenEncBytes()
		if err != nil {
			return newError(CodeProtocol, p.curOff, int(p.curSeq), "bad row field %d: %v", col, err)
		}
		p.emitRowField(col, isNull, v)
	}
	if r.pos != len(payload) {
		return newError(CodeProtocol, p.curOff, int(p.curSeq), "row has %d trailing byte(s)", len(payload)-r.pos)
	}
	return nil
}

// endPacket is called once when a wire packet's payload has been consumed.
func (p *Parser) endPacket() {
	if p.full {
		// Full 0xFFFFFF chunk: the logical message continues in the next
		// header (which carries the next sequence id).
		p.cont = true
		return
	}
	p.cont = false
	p.finishLogical()
}

// finishLogical decodes a complete logical message (possibly reassembled from
// several 0xFFFFFF chunks) according to the current session phase.
func (p *Parser) finishLogical() {
	m := p.meta()
	p.stats.LogicalMsgs++

	// Streaming row route: the row was decoded by the contiguous fast path
	// or the incremental chunk decoder.
	if p.route == routeRowStream {
		if p.rowCompleted || p.rowDec.done {
			p.stats.Rows++
			if p.fastRows {
				if fh, ok := p.h.(RowFieldHandler); ok {
					fh.OnRowEnd(p.logMeta)
				}
			} else {
				p.h.OnRow(&Row{Values: p.rowFields}, p.logMeta)
			}
		} else {
			p.fail(newError(CodeProtocol, m.Offset, m.Seq,
				"row payload ended after %d/%d columns", p.rowDec.idx, p.rowDec.ncol))
		}
		p.rowCompleted = false
		p.rowFields = nil
		p.route = routeControl
		return
	}

	// Clone the assembled control payload: decoders return slices that alias
	// it, and p.msgBuf is reused for the next message. The clone is owned by
	// the decoded event objects delivered to the handler.
	payload := append([]byte(nil), p.msgBuf...)
	p.msgBuf = p.msgBuf[:0]
	p.route = routeControl

	switch p.phase {
	case PhaseHandshake:
		if len(payload) > 0 && payload[0] == 10 {
			h, e := decodeHandshakeV10(payload, m)
			if e != nil {
				p.fail(e)
				return
			}
			p.h.OnHandshake(h, m)
			p.authStep = 0
			p.transition(PhaseAuth, m)
			return
		}
		// The stream does not begin with HandshakeV10: accept a mid-session
		// server-to-client capture (column count / OK / ERR / EOF) using the
		// command-response state machine. Command-only streams should start
		// with Config.InitialPhase = PhaseReady.
		p.dispatchResponseFirst(payload, m)

	case PhaseAuth:
		if p.authStep == 0 {
			hr, e := decodeHandshakeResponse41(payload, m)
			if e != nil {
				p.fail(e)
				return
			}
			if hr.Capability&CapDeprecateEOF != 0 {
				p.deprecateEOF = true
			}
			p.h.OnHandshakeResponse(hr, m)
			p.authStep = 1
			// Next packet is the server auth result (OK/ERR/AuthSwitch).
			return
		}
		p.dispatchAuthResult(payload, m)

	case PhaseReady:
		c, e := decodeCommand(payload, m)
		if e != nil {
			p.fail(e)
			return
		}
		p.h.OnCommand(c, m)
		if c.ID == ComQuit {
			p.transition(PhaseClosed, m)
			return
		}
		p.transition(PhaseCommandResponse, m)

	case PhaseCommandResponse:
		p.dispatchResponseFirst(payload, m)

	case PhaseColumns:
		if p.colSeen < p.colCount {
			col, e := decodeColumnDef(payload, m)
			if e != nil {
				p.fail(e)
				return
			}
			p.cols = append(p.cols, col)
			p.colSeen++
			p.stats.Columns++
			p.h.OnColumn(col, p.colSeen-1, m)
			if p.colSeen == p.colCount {
				// Next logical message is the column terminator; stay in
				// PhaseColumns and route it via the colSeen==colCount branch.
			}
			return
		}
		// Column-list terminator.
		p.dispatchColumnTerminator(payload, m)

	case PhaseRows:
		p.dispatchRowOrTerminator(payload, m)

	case PhaseClosed:
		p.fail(newError(CodeState, m.Offset, m.Seq, "packet received after COM_QUIT"))
	}
}

func (p *Parser) dispatchAuthResult(payload []byte, m PacketMeta) {
	if len(payload) == 0 {
		p.fail(newError(CodeProtocol, m.Offset, m.Seq, "empty auth result"))
		return
	}
	switch payload[0] {
	case MarkerErr:
		e, derr := decodeErr(payload, m)
		if derr != nil {
			p.fail(derr)
			return
		}
		p.stats.Errors++
		p.h.OnError(e, m)
		p.transition(PhaseReady, m)
		p.resetSequenceAtBoundary(0)
	case MarkerOK:
		o, oerr := decodeOK(payload, m)
		if oerr != nil {
			p.fail(oerr)
			return
		}
		p.stats.OKs++
		p.h.OnOK(o, TermAuth, m)
		p.transition(PhaseReady, m)
		p.resetSequenceAtBoundary(0)
	case MarkerEOF:
		// AuthSwitchRequest (0xfe + plugin name) or old EOF-style auth.
		p.h.OnEOF(&EOF{}, TermAuth, m)
		p.transition(PhaseReady, m)
		p.resetSequenceAtBoundary(0)
	default:
		p.fail(newError(CodeProtocol, m.Offset, m.Seq, "unexpected auth result marker 0x%02x", payload[0]))
	}
}

// dispatchResponseFirst handles the first packet after a command.
func (p *Parser) dispatchResponseFirst(payload []byte, m PacketMeta) {
	if len(payload) == 0 {
		p.fail(newError(CodeProtocol, m.Offset, m.Seq, "empty command response"))
		return
	}
	switch payload[0] {
	case MarkerErr:
		e, err := decodeErr(payload, m)
		if err != nil {
			p.fail(err)
			return
		}
		p.stats.Errors++
		p.h.OnError(e, m)
		p.finishCommandExchange(m)
	case MarkerOK:
		o, err := decodeOK(payload, m)
		if err != nil {
			p.fail(err)
			return
		}
		p.stats.OKs++
		p.h.OnOK(o, TermResponse, m)
		p.finishCommandExchange(m)
	case MarkerEOF:
		e, err := decodeEOF(payload, m)
		if err != nil {
			p.fail(err)
			return
		}
		p.stats.EOFs++
		p.h.OnEOF(e, TermResponse, m)
		p.finishCommandExchange(m)
	default:
		// Column count as a length-encoded integer.
		r := newReader(payload)
		n, err := r.lenEncInt()
		if err != nil {
			p.fail(newError(CodeProtocol, m.Offset, m.Seq, "bad column count: %v", err))
			return
		}
		if n == 0 || n > 4096 {
			p.fail(newError(CodeProtocol, m.Offset, m.Seq, "implausible column count %d", n))
			return
		}
		p.colCount = int(n)
		p.colSeen = 0
		p.cols = make([]*ColumnDef, 0, p.colCount)
		p.h.OnColumnCount(p.colCount, m)
		p.transition(PhaseColumns, m)
	}
}

func (p *Parser) finishCommandExchange(m PacketMeta) {
	p.transition(PhaseReady, m)
	p.colCount = 0
	p.colSeen = 0
	p.cols = nil
	p.resetSequenceAtBoundary(0)
}

func (p *Parser) dispatchColumnTerminator(payload []byte, m PacketMeta) {
	if len(payload) > 0 && payload[0] == MarkerErr {
		e, err := decodeErr(payload, m)
		if err != nil {
			p.fail(err)
			return
		}
		p.stats.Errors++
		p.h.OnError(e, m)
		p.finishCommandExchange(m)
		return
	}
	if p.isEOFShaped(payload) {
		e, err := decodeEOF(payload, m)
		if err != nil {
			p.fail(err)
			return
		}
		p.stats.EOFs++
		p.h.OnEOF(e, TermColumns, m)
		p.transition(PhaseRows, m)
		return
	}
	// DEPRECATE_EOF: an OK packet terminates the column list.
	o, err := decodeOK(payload, m)
	if err != nil {
		p.fail(newError(CodeProtocol, m.Offset, m.Seq, "expected column EOF/OK terminator, got %d bytes", len(payload)))
		return
	}
	p.stats.OKs++
	p.h.OnOK(o, TermColumns, m)
	p.transition(PhaseRows, m)
}

func (p *Parser) dispatchRowOrTerminator(payload []byte, m PacketMeta) {
	if len(payload) == 0 {
		p.fail(newError(CodeProtocol, m.Offset, m.Seq, "empty row/terminator packet"))
		return
	}
	if payload[0] == MarkerErr {
		e, err := decodeErr(payload, m)
		if err != nil {
			p.fail(err)
			return
		}
		p.stats.Errors++
		p.h.OnError(e, m)
		p.finishCommandExchange(m)
		return
	}
	if p.isEOFShaped(payload) {
		e, err := decodeEOF(payload, m)
		if err != nil {
			p.fail(err)
			return
		}
		p.stats.EOFs++
		p.h.OnEOF(e, TermRows, m)
		p.finishCommandExchange(m)
		return
	}
	// Leading 0x00: either an OK row terminator (DEPRECATE_EOF) or a row whose
	// first column is an empty string. Disambiguate by strict ordered decode
	// against the column definitions.
	if payload[0] == MarkerOK {
		if row := decodeRowContiguous(payload, p.colCount); row != nil {
			p.stats.Rows++
			p.h.OnRow(row, m)
			return
		}
		o, err := decodeOK(payload, m)
		if err != nil {
			p.fail(newError(CodeProtocol, m.Offset, m.Seq, "cannot interpret 0x00 packet as row or OK terminator"))
			return
		}
		p.stats.OKs++
		p.h.OnOK(o, TermRows, m)
		p.finishCommandExchange(m)
		return
	}
	// Defensive: a row routed through accumulation (should not normally
	// happen because the streaming route handles all other first bytes).
	if row := decodeRowContiguous(payload, p.colCount); row != nil {
		p.stats.Rows++
		p.h.OnRow(row, m)
		return
	}
	p.fail(newError(CodeProtocol, m.Offset, m.Seq, "unrecognized row-phase packet (first byte 0x%02x, %d bytes)", payload[0], len(payload)))
}

// isEOFShaped reports whether payload is a classic EOF packet: marker 0xfe
// with the fixed 5-byte EOF structure (or the len<9 heuristic that makes a
// row encoding impossible because a 0xfe length prefix needs 9 bytes).
func (p *Parser) isEOFShaped(payload []byte) bool {
	if len(payload) == 5 && payload[0] == MarkerEOF {
		return true
	}
	return payload[0] == MarkerEOF && len(payload) < 9
}
