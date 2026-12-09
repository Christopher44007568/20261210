package mimeflow

import "bytes"

type phase int

const (
	phaseHeaders phase = iota
	phaseBody
	phaseCandidate
)

// Engine is the incremental single-state-machine engine. The same code path
// processes one-byte feeds, arbitrary chunks, and one complete byte slice.
type Engine struct {
	cfg Config

	offset int64

	// lineBuf contains the current unterminated line. It is at most the
	// largest line encountered; MIME lines are normally bounded by the
	// folding limits. Decoder state itself is only a few bytes.
	lineBuf   []byte
	lineStart int64
	eolBuf    []byte

	phase         phase
	msgIndex      int
	current       *Message
	headerEmitted bool
	body          bodyDecoder
	bodyOut       []byte

	// candidateLines holds a small possible next header block while Auto
	// mode confirms a header-shaped QP/identity body line.
	candidates []candidateLine

	emit     EventFunc
	err      error
	finished bool
}

type candidateLine struct {
	line   []byte
	offset int64
	eof    bool
}

// NewEngine creates a streaming MIME transport decoder.
func NewEngine(opts ...Option) *Engine {
	cfg := Config{Boundary: BoundaryAuto}
	for _, option := range opts {
		option(&cfg)
	}
	return &Engine{cfg: cfg, msgIndex: -1, phase: phaseHeaders}
}

// Feed consumes one arbitrarily sized chunk and emits events through emit.
// The returned error is terminal for this Engine.
func (e *Engine) Feed(p []byte, emit EventFunc) error {
	if e.err != nil {
		return e.err
	}
	if e.finished {
		return newError(ErrInvalidHeader, e.msgIndex, e.offset, "Feed called after Finish")
	}
	if len(p) == 0 {
		return nil
	}
	if emit == nil {
		emit = func(Event) {}
	}
	e.emit = emit
	if e.current == nil {
		e.startMessage(0)
	}

	base := e.offset
	e.offset += int64(len(p))
	q := p
	qBase := base

	for len(q) > 0 {
		newline := bytes.IndexByte(q, '\n')
		if newline < 0 {
			if len(e.lineBuf) == 0 {
				e.lineStart = qBase
			}
			e.lineBuf = append(e.lineBuf, q...)
			break
		}

		var line []byte
		lineOffset := qBase
		if len(e.lineBuf) > 0 {
			e.lineBuf = append(e.lineBuf, q[:newline]...)
			line = e.lineBuf
			lineOffset = e.lineStart
		} else {
			line = q[:newline]
		}

		if err := e.processLine(line, lineOffset, false); err != nil {
			return e.fail(err)
		}

		e.lineBuf = e.lineBuf[:0]
		q = q[newline+1:]
		qBase += int64(newline + 1)
	}
	return nil
}

// Finish flushes a final unterminated line and validates all pending encoding
// units. It emits MessageEnd for the final mail.
func (e *Engine) Finish(emit EventFunc) error {
	if e.err != nil {
		return e.err
	}
	if e.finished {
		return nil
	}
	if e.current == nil {
		e.finished = true
		return nil
	}
	if emit == nil {
		emit = func(Event) {}
	}
	e.emit = emit

	if len(e.lineBuf) > 0 {
		line := e.lineBuf
		offset := e.lineStart
		e.lineBuf = e.lineBuf[:0]
		if err := e.processLine(line, offset, true); err != nil {
			return e.fail(err)
		}
	}

	if e.phase == phaseCandidate {
		if err := e.rollbackCandidates(); err != nil {
			return e.fail(err)
		}
		e.phase = phaseBody
	}

	switch e.phase {
	case phaseHeaders:
		return e.fail(newError(ErrTruncatedHeaders, e.msgIndex, e.offset, "message ended before the empty line separating headers and body"))
	case phaseBody:
		if e.body != nil {
			if err := e.body.finish(e.offset); err != nil {
				return e.fail(err)
			}
		}
		e.current.EndOffset = e.offset
		e.emit(Event{Kind: EventMessageEnd, Message: e.msgIndex, Offset: e.offset})
	}
	e.finished = true
	return nil
}

func (e *Engine) fail(err error) error {
	if decodeError, ok := err.(*Error); ok && decodeError.MessageIndex < 0 {
		decodeError.MessageIndex = e.msgIndex
	}
	e.err = err
	return err
}

func (e *Engine) startMessage(offset int64) {
	e.msgIndex++
	e.current = &Message{Index: e.msgIndex, StartOffset: offset}
	e.phase = phaseHeaders
	e.headerEmitted = false
	e.body = nil
	e.bodyOut = e.bodyOut[:0]
	e.emit(Event{Kind: EventMessageStart, Message: e.msgIndex, Offset: offset})
}

func (e *Engine) processLine(line []byte, offset int64, eof bool) error {
	if e.phase == phaseHeaders {
		return e.processHeaderLine(line, offset)
	}
	if e.phase == phaseCandidate {
		return e.processCandidateLine(line, offset, eof)
	}
	return e.processBodyLine(line, offset, eof)
}

func (e *Engine) processHeaderLine(line []byte, offset int64) error {
	content := line
	eolLength := int64(1)
	if len(content) > 0 && content[len(content)-1] == '\r' {
		content = content[:len(content)-1]
		eolLength = 2
	}

	if len(content) == 0 {
		e.emitPendingHeader()
		encoding := transferEncoding(e.current.Headers)
		e.current.Encoding = encoding
		e.current.HeadersEndOffset = offset + eolLength
		e.body = newBodyDecoder(encoding)
		e.phase = phaseBody
		e.headerEmitted = false
		e.emit(Event{
			Kind:     EventHeadersEnd,
			Message:  e.msgIndex,
			Offset:   e.current.HeadersEndOffset,
			Encoding: encoding,
			Headers:  append([]Header(nil), e.current.Headers...),
		})
		return nil
	}

	if content[0] == ' ' || content[0] == '\t' {
		if len(e.current.Headers) == 0 {
			return newError(ErrInvalidHeader, e.msgIndex, offset, "header continuation without a preceding header field")
		}
		last := &e.current.Headers[len(e.current.Headers)-1]
		continuation := trimASCIIWhitespace(string(content))
		if last.Value != "" && continuation != "" {
			last.Value += " " + continuation
		} else {
			last.Value += continuation
		}
		return nil
	}

	if len(e.current.Headers) == 0 && isMBoxFromLine(content) {
		// mbox envelope line, not an RFC 5322 header.
		return nil
	}

	colon := bytes.IndexByte(content, ':')
	if colon <= 0 || !validHeaderName(content[:colon]) {
		return newError(ErrInvalidHeader, e.msgIndex, offset, "malformed header field line")
	}

	e.emitPendingHeader()
	name := string(content[:colon])
	value := trimASCIIWhitespace(string(content[colon+1:]))
	e.current.Headers = append(e.current.Headers, Header{
		Name:   name,
		Value:  value,
		Offset: offset,
	})
	e.headerEmitted = false
	return nil
}

func (e *Engine) emitPendingHeader() {
	if e.headerEmitted || len(e.current.Headers) == 0 {
		return
	}
	header := e.current.Headers[len(e.current.Headers)-1]
	e.emit(Event{Kind: EventHeader, Message: e.msgIndex, Offset: header.Offset, Header: header})
	e.headerEmitted = true
}

func (e *Engine) processBodyLine(line []byte, offset int64, eof bool) error {
	content := line
	if len(content) > 0 && content[len(content)-1] == '\r' {
		content = content[:len(content)-1]
	}

	if e.isImmediateBoundary(content) {
		if e.body != nil {
			if err := e.body.finish(e.offset); err != nil {
				return err
			}
		}
		e.current.EndOffset = offset
		e.emit(Event{Kind: EventMessageEnd, Message: e.msgIndex, Offset: offset})
		e.startMessage(offset)
		return e.processHeaderLine(line, offset)
	}

	if e.cfg.Boundary == BoundaryAuto && isHeaderLine(content) &&
		e.body != nil && !e.body.headerResyncAllowed() {
		e.addCandidate(line, offset, eof)
		return nil
	}

	return e.decodeBodyLine(line, offset, eof)
}

func (e *Engine) decodeBodyLine(line []byte, offset int64, eof bool) error {
	payload := line
	if !eof {
		e.eolBuf = append(e.eolBuf[:0], line...)
		e.eolBuf = append(e.eolBuf, '\n')
		payload = e.eolBuf
	}

	e.bodyOut = e.bodyOut[:0]
	decoded, err := e.body.feed(payload, offset, e.bodyOut)
	if err != nil {
		return err
	}
	e.bodyOut = decoded
	if len(e.bodyOut) > 0 {
		e.emit(Event{
			Kind:    EventBody,
			Message: e.msgIndex,
			Offset:  offset,
			Data:    e.bodyOut,
		})
	}
	return nil
}

func (e *Engine) processCandidateLine(line []byte, offset int64, eof bool) error {
	content := line
	if len(content) > 0 && content[len(content)-1] == '\r' {
		content = content[:len(content)-1]
	}

	if len(content) == 0 {
		start := e.candidates[0].offset
		if e.body != nil {
			if err := e.body.finish(e.offset); err != nil {
				return err
			}
		}
		e.current.EndOffset = start
		e.emit(Event{Kind: EventMessageEnd, Message: e.msgIndex, Offset: start})
		candidates := e.candidates
		e.candidates = nil
		e.startMessage(start)
		for _, candidate := range candidates {
			if err := e.processHeaderLine(candidate.line, candidate.offset); err != nil {
				return err
			}
		}
		return e.processHeaderLine(line, offset)
	}

	if content[0] == ' ' || content[0] == '\t' || isHeaderLine(content) {
		e.addCandidate(line, offset, eof)
		if eof {
			return e.rollbackCandidates()
		}
		return nil
	}

	e.addCandidate(line, offset, eof)
	return e.rollbackCandidates()
}

func (e *Engine) addCandidate(line []byte, offset int64, eof bool) {
	e.candidates = append(e.candidates, candidateLine{
		line:   append([]byte(nil), line...),
		offset: offset,
		eof:    eof,
	})
	e.phase = phaseCandidate
}

func (e *Engine) rollbackCandidates() error {
	e.phase = phaseBody
	candidates := e.candidates
	e.candidates = nil
	for _, candidate := range candidates {
		if err := e.decodeBodyLine(candidate.line, candidate.offset, candidate.eof); err != nil {
			return err
		}
	}
	return nil
}

func (e *Engine) isImmediateBoundary(content []byte) bool {
	mbox := isMBoxFromLine(content)
	header := isHeaderLine(content)
	switch e.cfg.Boundary {
	case BoundaryMBox:
		return mbox
	case BoundaryHeader:
		return mbox || header
	case BoundaryAuto:
		if mbox {
			return true
		}
		return header && e.body != nil && e.body.headerResyncAllowed() && e.body.boundarySafe()
	default:
		return mbox
	}
}

func isMBoxFromLine(line []byte) bool {
	return len(line) >= 5 && line[0] == 'F' && line[1] == 'r' && line[2] == 'o' && line[3] == 'm' && line[4] == ' '
}

func isHeaderLine(line []byte) bool {
	colon := bytes.IndexByte(line, ':')
	if colon <= 0 {
		return false
	}
	return validHeaderName(line[:colon])
}

func validHeaderName(name []byte) bool {
	if len(name) == 0 {
		return false
	}
	for _, b := range name {
		if isTokenByte(b) {
			continue
		}
		return false
	}
	return true
}

func isTokenByte(b byte) bool {
	switch {
	case b >= 'a' && b <= 'z':
		return true
	case b >= 'A' && b <= 'Z':
		return true
	case b >= '0' && b <= '9':
		return true
	case bytes.IndexByte([]byte("!#$%&'*+-.^_`|~"), b) >= 0:
		return true
	default:
		return false
	}
}
