package mimeflow

// EventKind describes the ordered events emitted by Engine.Feed and Finish.
type EventKind int

const (
	EventMessageStart EventKind = iota + 1
	EventHeader
	EventHeadersEnd
	EventBody
	EventMessageEnd
)

// Header is one unfolded MIME/RFC 5322 header field in original order.
type Header struct {
	Name   string `json:"name"`
	Value  string `json:"value"`
	Offset int64  `json:"offset"`
}

// Event is one streaming notification.
//
// For EventBody, Data is valid only for the duration of the callback. Copy it
// if the event must outlive the callback. CollectReport does that.
type Event struct {
	Kind     EventKind
	Message  int
	Offset   int64
	Header   Header
	Headers  []Header
	Encoding string
	Data     []byte
}

// Message is the accumulated result for one boundary-delimited mail.
type Message struct {
	Index            int      `json:"index"`
	StartOffset      int64    `json:"start_offset"`
	HeadersEndOffset int64    `json:"headers_end_offset"`
	EndOffset        int64    `json:"end_offset"`
	Encoding         string   `json:"content_transfer_encoding"`
	Headers          []Header `json:"headers"`
	Body             []byte   `json:"-"`
}

// Report is the convenience fully collected result. The engine itself does not
// retain message bodies; this type is for one-shot and differential tests.
type Report struct {
	Messages []Message `json:"messages"`
}

// EventFunc receives ordered streaming events.
type EventFunc func(Event)

// BoundaryMode controls how consecutive mails are resynchronized.
type BoundaryMode int

const (
	// BoundaryAuto recognizes mbox "From " separators and, for Base64 bodies,
	// resynchronizes at a syntactically valid header line because ':' is not a
	// Base64 symbol.
	BoundaryAuto BoundaryMode = iota
	// BoundaryMBox splits only on mbox-style "From " envelope lines.
	BoundaryMBox
	// BoundaryHeader treats a line with a valid header name and colon as the
	// start of the next mail. Use this only when body content cannot contain
	// header-shaped lines.
	BoundaryHeader
)

// Config configures an Engine.
type Config struct {
	Boundary BoundaryMode
}

// Option changes Config.
type Option func(*Config)

// WithBoundary selects message-boundary detection.
func WithBoundary(mode BoundaryMode) Option {
	return func(c *Config) { c.Boundary = mode }
}
