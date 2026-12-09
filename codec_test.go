package amqpframe_test

import (
	"bytes"
	"testing"

	"amqpframe"
)

func TestKnownMethodArgumentsAreDecoded(t *testing.T) {
	arguments := mustMethodArguments(t, 60, 20, map[string]amqpframe.Value{
		"ticket":       {Type: amqpframe.ValueUint16, Uint16: 0},
		"queue":        {Type: amqpframe.ValueShortString, String: "orders"},
		"consumer-tag": {Type: amqpframe.ValueShortString, String: "ctag-42"},
		"no-local":     {Type: amqpframe.ValueBoolean, Bool: false},
		"no-ack":       {Type: amqpframe.ValueBoolean, Bool: true},
		"exclusive":    {Type: amqpframe.ValueBoolean, Bool: false},
		"nowait":       {Type: amqpframe.ValueBoolean, Bool: false},
		"arguments": {
			Type: amqpframe.ValueTable,
			Table: &amqpframe.Table{Entries: []amqpframe.Field{
				{Name: "x-int", Value: amqpframe.Value{Type: amqpframe.ValueInt32, Int32: -42}},
				{Name: "x-uint", Value: amqpframe.Value{Type: amqpframe.ValueUint64, Uint64: 18446744073709551615}},
				{Name: "x-bool", Value: amqpframe.Value{Type: amqpframe.ValueBoolean, Bool: true}},
				{Name: "x-string", Value: amqpframe.Value{Type: amqpframe.ValueLongString, String: "héllo"}},
				{Name: "x-decimal", Value: amqpframe.Value{
					Type:    amqpframe.ValueDecimal,
					Decimal: amqpframe.Decimal{Scale: 2, Value: 1234},
				}},
				{Name: "x-array", Value: amqpframe.Value{
					Type: amqpframe.ValueArray,
					Array: []amqpframe.Value{
						{Type: amqpframe.ValueInt32, Int32: 1},
						{Type: amqpframe.ValueShortString, String: "two"},
						{Type: amqpframe.ValueBoolean, Bool: false},
					},
				}},
				{Name: "x-table", Value: amqpframe.Value{
					Type: amqpframe.ValueTable,
					Table: &amqpframe.Table{Entries: []amqpframe.Field{
						{Name: "nested", Value: amqpframe.Value{Type: amqpframe.ValueUint16, Uint16: 7}},
					}},
				}},
			}},
		},
	})
	frame := amqpframe.EncodeMethodFrame(9, 60, 20, arguments)
	events := amqpframe.NewParser().Feed(frame)
	if len(events) != 1 || events[0].Type != amqpframe.EventMethod {
		t.Fatalf("expected one method event, got %+v", events)
	}
	method := events[0].Method
	if method.Name != "basic.consume" || method.ClassID != 60 || method.MethodID != 20 {
		t.Fatalf("unexpected method identity: %s %d/%d", method.Name, method.ClassID, method.MethodID)
	}
	if !bytes.Equal(method.Arguments, arguments) {
		t.Fatal("raw method arguments do not round-trip exactly")
	}
	if got := method.Values["queue"].String; got != "orders" {
		t.Fatalf("queue=%q", got)
	}
	if got := method.Values["consumer-tag"].String; got != "ctag-42" {
		t.Fatalf("consumer-tag=%q", got)
	}
	if !method.Values["no-ack"].Bool {
		t.Fatal("no-ack should decode as true")
	}
	table := method.Values["arguments"].Table
	if value, ok := table.Get("x-int"); !ok || value.Int32 != -42 {
		t.Fatalf("x-int=%+v ok=%v", value, ok)
	}
	if value, ok := table.Get("x-uint"); !ok || value.Uint64 != ^uint64(0) {
		t.Fatalf("x-uint=%+v ok=%v", value, ok)
	}
	if value, ok := table.Get("x-string"); !ok || value.String != "héllo" {
		t.Fatalf("x-string=%+v ok=%v", value, ok)
	}
	if value, ok := table.Get("x-decimal"); !ok || value.Decimal.Scale != 2 || value.Decimal.Value != 1234 {
		t.Fatalf("x-decimal=%+v ok=%v", value, ok)
	}
	arrayValue, ok := table.Get("x-array")
	if !ok || len(arrayValue.Array) != 3 || arrayValue.Array[1].String != "two" {
		t.Fatalf("x-array=%+v ok=%v", arrayValue, ok)
	}
	nested, ok := table.Get("x-table")
	if !ok || nested.Table == nil {
		t.Fatalf("x-table=%+v ok=%v", nested, ok)
	}
	if inner, ok := nested.Table.Get("nested"); !ok || inner.Uint16 != 7 {
		t.Fatalf("nested table value=%+v ok=%v", inner, ok)
	}
}

func TestContentHeaderAllPropertiesRoundTrip(t *testing.T) {
	properties := amqpframe.ContentProperties{
		Present: amqpframe.PropContentType |
			amqpframe.PropContentEncoding |
			amqpframe.PropHeaders |
			amqpframe.PropDeliveryMode |
			amqpframe.PropPriority |
			amqpframe.PropCorrelationID |
			amqpframe.PropReplyTo |
			amqpframe.PropExpiration |
			amqpframe.PropMessageID |
			amqpframe.PropTimestamp |
			amqpframe.PropType |
			amqpframe.PropUserID |
			amqpframe.PropAppID |
			amqpframe.PropClusterID,
		ContentType:     "application/json",
		ContentEncoding: "utf-8",
		Headers: &amqpframe.Table{Entries: []amqpframe.Field{
			{Name: "trace", Value: amqpframe.Value{Type: amqpframe.ValueLongString, String: "abc"}},
		}},
		DeliveryMode:  2,
		Priority:      9,
		CorrelationID: "corr-1",
		ReplyTo:       "reply-queue",
		Expiration:    "60000",
		MessageID:     "msg-1",
		Timestamp:     1796835177,
		Type:          "order.created",
		UserID:        "user-1",
		AppID:         "checkout",
		ClusterID:     "cluster-a",
	}
	header := amqpframe.ContentHeader{ClassID: 60, Weight: 0, BodySize: 123456, Properties: properties}
	frame := amqpframe.EncodeContentHeaderFrame(12, header)
	events := amqpframe.NewParser().Feed(frame)
	if len(events) != 1 || events[0].Type != amqpframe.EventContentHeader {
		t.Fatalf("events=%+v", events)
	}
	got := events[0].ContentHeader
	if got.ClassID != 60 || got.BodySize != 123456 || got.Flags != properties.Present {
		t.Fatalf("header identity/length wrong: %+v", got)
	}
	gotProperties := got.Properties
	if gotProperties.ContentType != properties.ContentType ||
		gotProperties.ContentEncoding != properties.ContentEncoding ||
		gotProperties.DeliveryMode != properties.DeliveryMode ||
		gotProperties.Priority != properties.Priority ||
		gotProperties.CorrelationID != properties.CorrelationID ||
		gotProperties.ReplyTo != properties.ReplyTo ||
		gotProperties.Expiration != properties.Expiration ||
		gotProperties.MessageID != properties.MessageID ||
		gotProperties.Timestamp != properties.Timestamp ||
		gotProperties.Type != properties.Type ||
		gotProperties.UserID != properties.UserID ||
		gotProperties.AppID != properties.AppID ||
		gotProperties.ClusterID != properties.ClusterID {
		t.Fatalf("properties mismatch: %+v", gotProperties)
	}
	if value, ok := gotProperties.Headers.Get("trace"); !ok || value.String != "abc" {
		t.Fatalf("headers=%+v ok=%v", gotProperties.Headers, ok)
	}
}

func TestUnknownMethodKeepsRawArguments(t *testing.T) {
	payload := []byte{0x03, 0xe8, 0x01, 0x02, 0xde, 0xad, 0xbe, 0xef}
	frame := amqpframe.EncodeFrame(amqpframe.FrameMethod, 2, payload)
	events := amqpframe.NewParser().Feed(frame)
	if len(events) != 1 || events[0].Type != amqpframe.EventMethod {
		t.Fatalf("events=%+v", events)
	}
	method := events[0].Method
	if method.ClassID != 1000 || method.MethodID != 258 || method.Name != "class-1000.method-258" {
		t.Fatalf("unexpected method: %+v", method)
	}
	if !bytes.Equal(method.Arguments, payload[4:]) {
		t.Fatalf("raw args=%x want %x", method.Arguments, payload[4:])
	}
}
