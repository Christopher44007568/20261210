package amqpframe

import "fmt"

type ErrorCode string

const (
	ErrTruncated          ErrorCode = "truncated"
	ErrBadFrameEnd        ErrorCode = "bad_frame_end"
	ErrUnknownFrameType   ErrorCode = "unknown_frame_type"
	ErrInvalidMethod      ErrorCode = "invalid_method"
	ErrInvalidContent     ErrorCode = "invalid_content_header"
	ErrMissingContent     ErrorCode = "missing_content_header"
	ErrBodyLengthMismatch ErrorCode = "body_length_mismatch"
	ErrInvalidHeartbeat   ErrorCode = "invalid_heartbeat"
	ErrProtocolSequence   ErrorCode = "protocol_sequence"
	ErrFrameLimit         ErrorCode = "frame_payload_limit"
)

// ParseError carries a stream-relative absolute offset. The same malformed
// byte has the same offset regardless of how the byte stream was chunked.
type ParseError struct {
	Code       ErrorCode
	Message    string
	Offset     int64
	FrameStart int64
	Channel    uint16
	Field      string
	Expected   string
	Actual     string
}

func (e *ParseError) Error() string {
	if e == nil {
		return "amqpframe: nil parse error"
	}
	if e.Field != "" {
		return fmt.Sprintf(
			"amqpframe: %s at offset %d (frame=%d, channel=%d, field=%s): %s",
			e.Code, e.Offset, e.FrameStart, e.Channel, e.Field, e.Message,
		)
	}
	return fmt.Sprintf(
		"amqpframe: %s at offset %d (frame=%d, channel=%d): %s",
		e.Code, e.Offset, e.FrameStart, e.Channel, e.Message,
	)
}
