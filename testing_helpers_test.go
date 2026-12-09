package amqpframe_test

import (
	"bytes"
	"math/rand"
	"reflect"
	"testing"

	"amqpframe"
)

func mustMethodArguments(t *testing.T, classID, methodID uint16, values map[string]amqpframe.Value) []byte {
	t.Helper()
	spec, ok := amqpframe.MethodSpecFor(classID, methodID)
	if !ok {
		t.Fatalf("missing method spec %d/%d", classID, methodID)
	}
	arguments, err := amqpframe.EncodeMethodArguments(spec, values)
	if err != nil {
		t.Fatalf("encode method %d/%d: %v", classID, methodID, err)
	}
	return arguments
}

func writePublishMessage(
	buffer *bytes.Buffer,
	channel uint16,
	exchange, routingKey string,
	body []byte,
	framePayload int,
	withHeaders bool,
) {
	arguments, err := amqpframe.EncodeMethodArguments(
		mustMethodSpec(60, 40),
		map[string]amqpframe.Value{
			"ticket":      {Type: amqpframe.ValueUint16, Uint16: 0},
			"exchange":    {Type: amqpframe.ValueShortString, String: exchange},
			"routing-key": {Type: amqpframe.ValueShortString, String: routingKey},
			"mandatory":   {Type: amqpframe.ValueBoolean, Bool: false},
			"immediate":   {Type: amqpframe.ValueBoolean, Bool: false},
		},
	)
	if err != nil {
		panic(err)
	}
	buffer.Write(amqpframe.EncodeMethodFrame(channel, 60, 40, arguments))

	properties := amqpframe.ContentProperties{
		Present:     amqpframe.PropContentType,
		ContentType: "application/octet-stream",
	}
	if withHeaders {
		properties.Present |= amqpframe.PropHeaders
		properties.Headers = &amqpframe.Table{Entries: []amqpframe.Field{
			{Name: "x-channel", Value: amqpframe.Value{Type: amqpframe.ValueUint16, Uint16: channel}},
			{Name: "x-routing", Value: amqpframe.Value{Type: amqpframe.ValueShortString, String: routingKey}},
		}}
	}
	header := amqpframe.ContentHeader{ClassID: 60, BodySize: uint64(len(body)), Properties: properties}
	buffer.Write(amqpframe.EncodeContentHeaderFrame(channel, header))

	for offset := 0; offset < len(body); offset += framePayload {
		end := offset + framePayload
		if end > len(body) {
			end = len(body)
		}
		buffer.Write(amqpframe.EncodeBodyFrame(channel, body[offset:end]))
	}
}

func mustMethodSpec(classID, methodID uint16) amqpframe.MethodSpec {
	spec, ok := amqpframe.MethodSpecFor(classID, methodID)
	if !ok {
		panic("missing method spec")
	}
	return spec
}

func canonicalWhole(t *testing.T, data []byte) []amqpframe.CanonicalEvent {
	t.Helper()
	parser := amqpframe.NewParser()
	events := parser.Feed(data)
	if err := parser.Finish(); err != nil {
		t.Fatalf("whole parse finish: %v", err)
	}
	return amqpframe.CanonicalEvents(events)
}

func canonicalChunked(t *testing.T, data []byte, chunkSize int) []amqpframe.CanonicalEvent {
	t.Helper()
	parser := amqpframe.NewParser()
	var events []amqpframe.Event
	for offset := 0; offset < len(data); offset += chunkSize {
		end := offset + chunkSize
		if end > len(data) {
			end = len(data)
		}
		events = append(events, parser.Feed(data[offset:end])...)
	}
	if err := parser.Finish(); err != nil {
		t.Fatalf("chunked parse finish: %v", err)
	}
	return amqpframe.CanonicalEvents(events)
}

func canonicalRandomChunks(t *testing.T, data []byte, seed int64, maxChunk int) []amqpframe.CanonicalEvent {
	t.Helper()
	random := rand.New(rand.NewSource(seed))
	parser := amqpframe.NewParser()
	var events []amqpframe.Event
	for offset := 0; offset < len(data); {
		chunkSize := 1 + random.Intn(maxChunk)
		end := offset + chunkSize
		if end > len(data) {
			end = len(data)
		}
		events = append(events, parser.Feed(data[offset:end])...)
		offset = end
	}
	if err := parser.Finish(); err != nil {
		t.Fatalf("random chunk parse finish: %v", err)
	}
	return amqpframe.CanonicalEvents(events)
}

func assertCanonicalEqual(t *testing.T, want, got []amqpframe.CanonicalEvent) {
	t.Helper()
	if !reflect.DeepEqual(want, got) {
		for i := 0; i < len(want) && i < len(got); i++ {
			if !reflect.DeepEqual(want[i], got[i]) {
				t.Fatalf("canonical event %d differs:\nwant=%#v\ngot =%#v", i, want[i], got[i])
			}
		}
		t.Fatalf("canonical trace length differs: want=%d got=%d", len(want), len(got))
	}
}

type countingHandler struct {
	methods        int
	contentHeaders int
	bodies         int
	heartbeats     int
	messages       int
	errors         int
	bodyBytes      int64
}

func (h *countingHandler) HandleEvent(event amqpframe.Event) {
	switch event.Type {
	case amqpframe.EventMethod:
		h.methods++
	case amqpframe.EventContentHeader:
		h.contentHeaders++
	case amqpframe.EventBody:
		h.bodies++
		h.bodyBytes += int64(len(event.Body))
	case amqpframe.EventHeartbeat:
		h.heartbeats++
	case amqpframe.EventMessageComplete:
		h.messages++
	case amqpframe.EventError:
		h.errors++
	}
}
