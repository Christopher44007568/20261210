package amqpframe

import "fmt"

const (
	FrameMethod        FrameType = 1
	FrameContentHeader FrameType = 2
	FrameBody          FrameType = 3
	FrameHeartbeat     FrameType = 4
)

type FrameType uint8

func (t FrameType) String() string {
	switch t {
	case FrameMethod:
		return "method"
	case FrameContentHeader:
		return "content-header"
	case FrameBody:
		return "body"
	case FrameHeartbeat:
		return "heartbeat"
	default:
		return fmt.Sprintf("unknown(%d)", uint8(t))
	}
}

type EventType int

const (
	EventMethod EventType = iota + 1
	EventContentHeader
	EventBody
	EventHeartbeat
	EventMessageComplete
	EventError
)

func (t EventType) String() string {
	switch t {
	case EventMethod:
		return "method"
	case EventContentHeader:
		return "content-header"
	case EventBody:
		return "body"
	case EventHeartbeat:
		return "heartbeat"
	case EventMessageComplete:
		return "message-complete"
	case EventError:
		return "error"
	default:
		return "unknown"
	}
}

type ValueType byte

const (
	ValueBoolean     ValueType = 't'
	ValueInt8        ValueType = 'b'
	ValueUint8       ValueType = 'B'
	ValueInt16       ValueType = 'U'
	ValueUint16      ValueType = 'u'
	ValueInt32       ValueType = 'I'
	ValueUint32      ValueType = 'i'
	ValueInt64       ValueType = 'L'
	ValueUint64      ValueType = 'l'
	ValueFloat32     ValueType = 'f'
	ValueFloat64     ValueType = 'd'
	ValueDecimal     ValueType = 'D'
	ValueShortString ValueType = 's'
	ValueLongString  ValueType = 'S'
	ValueArray       ValueType = 'A'
	ValueTimestamp   ValueType = 'T'
	ValueTable       ValueType = 'F'
	ValueVoid        ValueType = 'V'
)

type Decimal struct {
	Scale uint8
	Value int32
}

type Value struct {
	Type    ValueType
	Bool    bool
	Int8    int8
	Uint8   uint8
	Int16   int16
	Uint16  uint16
	Int32   int32
	Uint32  uint32
	Int64   int64
	Uint64  uint64
	Float32 float32
	Float64 float64
	Decimal Decimal
	String  string
	Table   *Table
	Array   []Value
}

func (v Value) Describe() string {
	switch v.Type {
	case ValueBoolean:
		return fmt.Sprintf("bool(%t)", v.Bool)
	case ValueInt8:
		return fmt.Sprintf("int8(%d)", v.Int8)
	case ValueUint8:
		return fmt.Sprintf("uint8(%d)", v.Uint8)
	case ValueInt16:
		return fmt.Sprintf("int16(%d)", v.Int16)
	case ValueUint16:
		return fmt.Sprintf("uint16(%d)", v.Uint16)
	case ValueInt32:
		return fmt.Sprintf("int32(%d)", v.Int32)
	case ValueUint32:
		return fmt.Sprintf("uint32(%d)", v.Uint32)
	case ValueInt64:
		return fmt.Sprintf("int64(%d)", v.Int64)
	case ValueUint64:
		return fmt.Sprintf("uint64(%d)", v.Uint64)
	case ValueFloat32:
		return fmt.Sprintf("float32(%v)", v.Float32)
	case ValueFloat64:
		return fmt.Sprintf("float64(%v)", v.Float64)
	case ValueDecimal:
		return fmt.Sprintf("decimal(scale=%d,value=%d)", v.Decimal.Scale, v.Decimal.Value)
	case ValueShortString, ValueLongString:
		return fmt.Sprintf("string(%q)", v.String)
	case ValueTimestamp:
		return fmt.Sprintf("timestamp(%d)", v.Uint64)
	case ValueTable:
		if v.Table == nil {
			return "table(0)"
		}
		return fmt.Sprintf("table(%d)", len(v.Table.Entries))
	case ValueArray:
		return fmt.Sprintf("array(%d)", len(v.Array))
	case ValueVoid:
		return "void"
	default:
		return fmt.Sprintf("value(type=0x%02x)", uint8(v.Type))
	}
}

type Field struct {
	Name  string
	Value Value
}

type Table struct {
	Entries []Field
}

func (t *Table) Get(name string) (Value, bool) {
	if t == nil {
		return Value{}, false
	}
	for _, field := range t.Entries {
		if field.Name == name {
			return field.Value, true
		}
	}
	return Value{}, false
}

type MethodField struct {
	Name  string
	Type  ValueType
	Value Value
}

type MethodFrame struct {
	ClassID   uint16
	MethodID  uint16
	Name      string
	Arguments []byte
	Fields    []MethodField
	Values    map[string]Value
}

const (
	PropContentType     uint16 = 1 << 0
	PropContentEncoding uint16 = 1 << 1
	PropHeaders         uint16 = 1 << 2
	PropDeliveryMode    uint16 = 1 << 3
	PropPriority        uint16 = 1 << 4
	PropCorrelationID   uint16 = 1 << 5
	PropReplyTo         uint16 = 1 << 6
	PropExpiration      uint16 = 1 << 7
	PropMessageID       uint16 = 1 << 8
	PropTimestamp       uint16 = 1 << 9
	PropType            uint16 = 1 << 10
	PropUserID          uint16 = 1 << 11
	PropAppID           uint16 = 1 << 12
	PropClusterID       uint16 = 1 << 13
)

type ContentProperties struct {
	Present         uint16
	ContentType     string
	ContentEncoding string
	Headers         *Table
	DeliveryMode    uint8
	Priority        uint8
	CorrelationID   string
	ReplyTo         string
	Expiration      string
	MessageID       string
	Timestamp       uint64
	Type            string
	UserID          string
	AppID           string
	ClusterID       string
}

type ContentHeader struct {
	ClassID    uint16
	Weight     uint16
	BodySize   uint64
	Flags      uint16
	Properties ContentProperties
}

type Heartbeat struct {
	Channel uint16
	Offset  int64
}

type MessageCompletion struct {
	Channel      uint16
	ClassID      uint16
	BodySize     uint64
	BodyFrames   int
	HeaderOffset int64
	Offset       int64
	EndOffset    int64
}

type Event struct {
	Type          EventType
	Offset        int64
	EndOffset     int64
	Channel       uint16
	FrameType     FrameType
	Method        *MethodFrame
	ContentHeader *ContentHeader
	Body          []byte
	Heartbeat     *Heartbeat
	Message       *MessageCompletion
	Error         *ParseError
}

type Handler interface {
	HandleEvent(Event)
}

type HandlerFunc func(Event)

func (f HandlerFunc) HandleEvent(event Event) {
	f(event)
}
