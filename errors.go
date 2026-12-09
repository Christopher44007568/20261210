package jclass

import (
	"errors"
	"fmt"
	"io"
)

// Error codes are stable, chunk-independent identifiers for the first
// structural violation encountered by the one-pass parser.
const (
	ErrBadMagic              = "bad_magic"
	ErrTruncated             = "truncated_class"
	ErrReadFailed            = "read_failed"
	ErrBadConstantTag        = "unknown_constant_tag"
	ErrBadConstantIndex      = "invalid_constant_index"
	ErrBadConstantKind       = "constant_kind_mismatch"
	ErrBadModifiedUTF8       = "invalid_modified_utf8"
	ErrBadDescriptor         = "invalid_descriptor"
	ErrBadAttributeLength    = "invalid_attribute_length"
	ErrBadArrayLength        = "invalid_array_length"
	ErrNestingLimit          = "nesting_depth_exceeded"
	ErrTrailingBytes         = "trailing_bytes_after_class"
	ErrInvalidClassStructure = "invalid_class_structure"
)

// ParseError describes the first error. Offset is an absolute byte offset in
// the complete class stream. For an unexpected EOF it is the number of bytes
// successfully consumed, which is also the length of a truncated input.
type ParseError struct {
	Code        string `json:"code"`
	Offset      int64  `json:"offset"`
	FieldOffset int64  `json:"field_offset,omitempty"`
	Message     string `json:"message"`
}

func (e *ParseError) Error() string {
	if e == nil {
		return "jclass: <nil>"
	}
	return fmt.Sprintf("jclass: %s at offset %d: %s", e.Code, e.Offset, e.Message)
}

// AsParseError returns the ParseError contained in err, if any.
func AsParseError(err error) (*ParseError, bool) {
	var pe *ParseError
	if errors.As(err, &pe) {
		return pe, true
	}
	return nil, false
}

func parseError(code string, offset int64, format string, args ...any) *ParseError {
	return &ParseError{Code: code, Offset: offset, Message: fmt.Sprintf(format, args...)}
}

func truncationError(offset int64, err error) *ParseError {
	if errors.Is(err, io.EOF) || errors.Is(err, io.ErrUnexpectedEOF) || errors.Is(err, ErrLimitReached) {
		return parseError(ErrTruncated, offset, "unexpected end of class file while reading structure")
	}
	if err != nil {
		return parseError(ErrReadFailed, offset, "read failed: %v", err)
	}
	return parseError(ErrTruncated, offset, "unexpected end of class file while reading structure")
}

// ErrLimitReached is used by bounded attribute sections when a declared field
// crosses the attribute's declared end.
var ErrLimitReached = errors.New("section limit reached")
