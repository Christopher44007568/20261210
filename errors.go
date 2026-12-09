package mimeflow

import "fmt"

// ErrorKind identifies the stable failure class returned by the stream engine.
type ErrorKind string

const (
	ErrInvalidHeader            ErrorKind = "invalid_header"
	ErrTruncatedHeaders         ErrorKind = "truncated_headers"
	ErrInvalidBase64            ErrorKind = "invalid_base64"
	ErrInvalidPadding           ErrorKind = "invalid_base64_padding"
	ErrTruncatedBase64          ErrorKind = "truncated_base64_unit"
	ErrInvalidQuotedPrintable   ErrorKind = "invalid_quoted_printable"
	ErrTruncatedQuotedPrintable ErrorKind = "truncated_quoted_printable_unit"
)

// Error is the single error type produced by both one-shot and chunked feeds.
//
// Offset is the absolute byte offset in the complete concatenated input. For
// an illegal byte it points at that byte. For an unfinished final encoding
// unit it points at the first byte of that unit; UnitOffset is kept for
// callers that want the missing boundary position as well.
type Error struct {
	Kind         ErrorKind
	MessageIndex int
	Offset       int64
	UnitOffset   int64
	Detail       string
}

func (e *Error) Error() string {
	message := string(e.Kind)
	if e.MessageIndex >= 0 {
		message += fmt.Sprintf(" in message %d", e.MessageIndex)
	}
	if e.Offset >= 0 {
		message += fmt.Sprintf(" at input byte %d", e.Offset)
	}
	if e.Detail != "" {
		message += ": " + e.Detail
	}
	return message
}

func newError(kind ErrorKind, messageIndex int, offset int64, detail string) *Error {
	return &Error{Kind: kind, MessageIndex: messageIndex, Offset: offset, UnitOffset: offset, Detail: detail}
}
