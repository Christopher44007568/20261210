package thriftcompact

import "fmt"

// ErrorCode is the stable, chunk-independent machine-readable error class.
type ErrorCode string

const (
	ErrProtocolID      ErrorCode = "protocol_id_mismatch"
	ErrVersion         ErrorCode = "unsupported_compact_version"
	ErrMessageType     ErrorCode = "invalid_message_type"
	ErrTruncated       ErrorCode = "truncated_message"
	ErrVarintOverflow  ErrorCode = "varint_overflow"
	ErrInvalidWireType ErrorCode = "unknown_wire_type"
	ErrInvalidBoolean  ErrorCode = "invalid_boolean_encoding"
	ErrInvalidFieldID  ErrorCode = "invalid_field_id"
	ErrInvalidLength   ErrorCode = "invalid_length"
	ErrDepthLimit      ErrorCode = "nesting_depth_exceeded"
	ErrTrailingBytes   ErrorCode = "trailing_bytes_after_message"
	ErrParserTerminal  ErrorCode = "parser_terminal_error"
	ErrSchemaConflict  ErrorCode = "schema_registration_conflict"
)

// ParseError describes the first protocol violation. Offset is always an
// absolute offset in the concatenated input byte stream, so splitting the
// same bytes into different Feed calls does not move it.
type ParseError struct {
	Code      ErrorCode
	Offset    int64
	EndOffset int64
	Depth     int
	FieldID   int
	WireType  WireType
	Expected  string
	Actual    string
	Message   string
}

func (e *ParseError) Error() string {
	if e == nil {
		return "thriftcompact: <nil>"
	}
	msg := e.Message
	if msg == "" {
		msg = string(e.Code)
	}
	return fmt.Sprintf("thriftcompact: %s at offset %d: %s", e.Code, e.Offset, msg)
}

// AsParseError returns the ParseError contained in err, if any.
func AsParseError(err error) (*ParseError, bool) {
	if err == nil {
		return nil, false
	}
	if pe, ok := err.(*ParseError); ok {
		return pe, true
	}
	return nil, false
}

func (p *Parser) fail(code ErrorCode, offset int64, msg string) *ParseError {
	pe := &ParseError{
		Code:      code,
		Offset:    offset,
		EndOffset: p.abs(p.pos),
		Depth:     len(p.stack),
		Message:   msg,
	}
	if len(p.stack) > 0 {
		if f := p.topFrame(); f != nil && f.kind == frameStruct && f.hasActive {
			pe.FieldID = f.active.info.ID
			pe.WireType = f.active.info.WireType
		} else if f != nil {
			pe.WireType = f.currentWireType()
		}
	}
	p.err = pe
	return pe
}

func (p *Parser) failAt(code ErrorCode, offset int64, wireType WireType, fieldID int, msg string) *ParseError {
	pe := &ParseError{
		Code:      code,
		Offset:    offset,
		EndOffset: p.abs(p.pos),
		Depth:     len(p.stack),
		FieldID:   fieldID,
		WireType:  wireType,
		Message:   msg,
	}
	p.err = pe
	return pe
}
