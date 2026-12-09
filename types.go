package thriftcompact

import "encoding/binary"

// WireType is the Compact Protocol type nibble. The two boolean encodings are
// normalized to WireBool after decoding.
type WireType byte

const (
	WireStop   WireType = 0
	WireBool   WireType = 1 // normalized boolean; on the wire 1=true, 2=false
	WireByte   WireType = 3
	WireI16    WireType = 4
	WireI32    WireType = 5
	WireI64    WireType = 6
	WireDouble WireType = 7
	WireBinary WireType = 8
	WireList   WireType = 9
	WireSet    WireType = 10
	WireMap    WireType = 11
	WireStruct WireType = 12
	WireUUID   WireType = 13
)

const (
	rawBoolTrue  WireType = 1
	rawBoolFalse WireType = 2
)

// MessageType is the high-three-bit message type in the Compact message header.
type MessageType byte

const (
	MessageCall      MessageType = 1
	MessageReply     MessageType = 2
	MessageException MessageType = 3
	MessageOneway    MessageType = 4
)

func (m MessageType) String() string {
	switch m {
	case MessageCall:
		return "call"
	case MessageReply:
		return "reply"
	case MessageException:
		return "exception"
	case MessageOneway:
		return "oneway"
	default:
		return "unknown"
	}
}

func (t WireType) String() string {
	switch t {
	case WireStop:
		return "stop"
	case WireBool:
		return "bool"
	case WireByte:
		return "byte"
	case WireI16:
		return "i16"
	case WireI32:
		return "i32"
	case WireI64:
		return "i64"
	case WireDouble:
		return "double"
	case WireBinary:
		return "binary"
	case WireList:
		return "list"
	case WireSet:
		return "set"
	case WireMap:
		return "map"
	case WireStruct:
		return "struct"
	case WireUUID:
		return "uuid"
	default:
		return "unknown"
	}
}

func normalizeWireType(raw WireType) (WireType, bool) {
	switch raw {
	case rawBoolTrue, rawBoolFalse:
		return WireBool, true
	case WireByte, WireI16, WireI32, WireI64, WireDouble, WireBinary,
		WireList, WireSet, WireMap, WireStruct, WireUUID:
		return raw, true
	default:
		return raw, false
	}
}

func isScalarWireType(t WireType) bool {
	switch t {
	case WireBool, WireByte, WireI16, WireI32, WireI64, WireDouble, WireBinary, WireUUID:
		return true
	default:
		return false
	}
}

// EventType identifies the semantic SAX event.
type EventType int

const (
	EventMessageBegin EventType = iota
	EventMessageEnd
	EventFieldStart
	EventFieldEnd
	EventStructStart
	EventStructEnd
	EventListStart
	EventListEnd
	EventSetStart
	EventSetEnd
	EventMapStart
	EventMapEnd
	EventValue
	EventError
)

func (e EventType) String() string {
	switch e {
	case EventMessageBegin:
		return "message_begin"
	case EventMessageEnd:
		return "message_end"
	case EventFieldStart:
		return "field_start"
	case EventFieldEnd:
		return "field_end"
	case EventStructStart:
		return "struct_start"
	case EventStructEnd:
		return "struct_end"
	case EventListStart:
		return "list_start"
	case EventListEnd:
		return "list_end"
	case EventSetStart:
		return "set_start"
	case EventSetEnd:
		return "set_end"
	case EventMapStart:
		return "map_start"
	case EventMapEnd:
		return "map_end"
	case EventValue:
		return "value"
	case EventError:
		return "error"
	default:
		return "unknown_event"
	}
}

// ValueRole says where a scalar Value event occurs.
type ValueRole int

const (
	RoleNone ValueRole = iota
	RoleField
	RoleListElement
	RoleSetElement
	RoleMapKey
	RoleMapValue
)

func (r ValueRole) String() string {
	switch r {
	case RoleField:
		return "field"
	case RoleListElement:
		return "list_element"
	case RoleSetElement:
		return "set_element"
	case RoleMapKey:
		return "map_key"
	case RoleMapValue:
		return "map_value"
	default:
		return "none"
	}
}

// MessageInfo describes a Compact message envelope.
type MessageInfo struct {
	Name      string
	Type      MessageType
	SeqID     int32
	SchemaRef string
}

// FieldInfo describes one struct field header. Unknown schema fields are still
// fully represented with Known=false; they are never skipped.
type FieldInfo struct {
	ID       int
	WireType WireType
	Name     string
	TypeName string
	Known    bool
	Bool     bool
}

// ContainerInfo describes a list/set/map/struct boundary.
type ContainerInfo struct {
	WireType      WireType
	Count         int
	ElementType   WireType
	KeyType       WireType
	ValueType     WireType
	TypeName      string
	KeyTypeName   string
	ValueTypeName string
}

// Value carries a decoded scalar. Bytes references parser-owned memory during
// FeedTo callbacks; Feed returns copied bytes in returned Events.
type Value struct {
	Type  WireType
	Bool  bool
	Int   int64
	Uint  uint64
	Float float64
	Bytes []byte
}

// Event is one ordered parser notification. All offsets are absolute.
type Event struct {
	Type      EventType
	Seq       uint64
	Offset    int64
	EndOffset int64
	Depth     int
	Role      ValueRole
	Index     int
	FieldID   int
	Message   MessageInfo
	Field     FieldInfo
	Container ContainerInfo
	Value     Value
	Err       *ParseError
}

// Handler receives events synchronously through a reusable Event pointer. The
// pointer and its byte slices are valid only for the duration of the callback;
// copy any data that must outlive the call.
type Handler interface {
	OnEvent(*Event)
}

// HandlerFunc adapts a function to Handler.
type HandlerFunc func(*Event)

// OnEvent implements Handler.
func (f HandlerFunc) OnEvent(e *Event) { f(e) }

// NopHandler discards events.
type NopHandler struct{}

// OnEvent implements Handler.
func (NopHandler) OnEvent(*Event) {}

// Config configures a Parser. Zero values use safe defaults.
type Config struct {
	// Handler receives events when FeedTo is not used.
	Handler Handler
	// Schema optionally supplies package-qualified names for fields and
	// struct reference types. Parsing remains fully generic without it.
	Schema *Schema
	// MaxDepth bounds nested struct/container frames. Default 256.
	MaxDepth int
	// OneMessage stops and rejects trailing bytes after the first message.
	// The default stream parser accepts concatenated Compact messages.
	OneMessage bool
}

func (c Config) defaults() Config {
	if c.MaxDepth <= 0 {
		c.MaxDepth = 256
	}
	if c.Handler == nil {
		c.Handler = NopHandler{}
	}
	return c
}

func le64(b []byte) uint64 { return binary.LittleEndian.Uint64(b) }
