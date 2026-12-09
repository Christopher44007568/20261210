package mysqlproto

import (
	"errors"
	"fmt"
)

// Code identifies the class of a protocol/parse failure. Codes are stable so
// that callers and equivalence harnesses can compare error positions across
// different feeding strategies.
type Code string

const (
	// CodeSequence means a packet sequence id does not match the expected
	// modulo-256 value for the current message chain.
	CodeSequence Code = "sequence_mismatch"
	// CodeDuplicate means a packet repeats a sequence id already consumed in
	// the same chain (a retransmitted/replayed packet).
	CodeDuplicate Code = "duplicate_packet"
	// CodeTruncated means the stream ended before a complete packet or
	// message could be decoded.
	CodeTruncated Code = "truncated_stream"
	// CodeProtocol means a structurally valid packet carries bytes that do not
	// conform to the MySQL wire protocol for the current session state.
	CodeProtocol Code = "protocol_violation"
	// CodeState means a packet arrived in a session phase where it cannot
	// occur (for example a column definition after the row terminator).
	CodeState Code = "invalid_phase"
	// CodeLimit means a bounded resource limit (buffer/message cap) was hit.
	CodeLimit Code = "resource_limit"
)

// Error is the deterministic parse error returned by Parser.Feed / Finish.
//
// Offset is the absolute byte offset in the input stream of the packet
// header (or the exact structural point) where the failure was detected. It
// is independent of how the byte stream was chunked into Feed calls.
type Error struct {
	Code   Code
	Offset int64
	Seq    int
	Msg    string
}

func (e *Error) Error() string {
	return fmt.Sprintf("mysqlproto: %s at offset %d (seq %d): %s", e.Code, e.Offset, e.Seq, e.Msg)
}

func newError(code Code, off int64, seq int, format string, args ...any) *Error {
	return &Error{Code: code, Offset: off, Seq: seq, Msg: fmt.Sprintf(format, args...)}
}

// AsError extracts *Error from an error chain.
func AsError(err error) (*Error, bool) {
	var pe *Error
	if err != nil && errors.As(err, &pe) {
		return pe, true
	}
	return nil, false
}
