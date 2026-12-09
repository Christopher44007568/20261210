package amqpframe_test

import (
	"bytes"
	"testing"

	"amqpframe"
)

func richValidStream(t *testing.T) []byte {
	t.Helper()
	var stream bytes.Buffer

	connectionStart := mustMethodArguments(t, 10, 10, map[string]amqpframe.Value{
		"version-major": {Type: amqpframe.ValueUint8, Uint8: 0},
		"version-minor": {Type: amqpframe.ValueUint8, Uint8: 9},
		"server-properties": {Type: amqpframe.ValueTable, Table: &amqpframe.Table{Entries: []amqpframe.Field{
			{Name: "product", Value: amqpframe.Value{Type: amqpframe.ValueShortString, String: "amqpframe-test"}},
		}}},
		"mechanisms": {Type: amqpframe.ValueLongString, String: "PLAIN"},
		"locales":    {Type: amqpframe.ValueLongString, String: "en_US"},
	})
	stream.Write(amqpframe.EncodeMethodFrame(0, 10, 10, connectionStart))
	stream.Write(amqpframe.EncodeHeartbeat(0))

	channelOpen := mustMethodArguments(t, 20, 10, map[string]amqpframe.Value{
		"out-of-band": {Type: amqpframe.ValueShortString, String: ""},
	})
	stream.Write(amqpframe.EncodeMethodFrame(1, 20, 10, channelOpen))

	bodyTwo := make([]byte, 100000)
	for i := range bodyTwo {
		bodyTwo[i] = byte(i*7 + (i >> 3))
	}
	writePublishMessage(&stream, 2, "events", "orders", bodyTwo, 4096, true)
	stream.Write(amqpframe.EncodeHeartbeat(0))

	queueDeclare := mustMethodArguments(t, 50, 10, map[string]amqpframe.Value{
		"ticket":      {Type: amqpframe.ValueUint16, Uint16: 0},
		"queue":       {Type: amqpframe.ValueShortString, String: "work"},
		"passive":     {Type: amqpframe.ValueBoolean, Bool: false},
		"durable":     {Type: amqpframe.ValueBoolean, Bool: true},
		"exclusive":   {Type: amqpframe.ValueBoolean, Bool: false},
		"auto-delete": {Type: amqpframe.ValueBoolean, Bool: false},
		"nowait":      {Type: amqpframe.ValueBoolean, Bool: false},
		"arguments": {Type: amqpframe.ValueTable, Table: &amqpframe.Table{Entries: []amqpframe.Field{
			{Name: "x-max-priority", Value: amqpframe.Value{Type: amqpframe.ValueUint32, Uint32: 10}},
		}}},
	})
	stream.Write(amqpframe.EncodeMethodFrame(3, 50, 10, queueDeclare))

	bodyThree := bytes.Repeat([]byte("segmented-job-payload-"), 578)
	bodyThree = bodyThree[:12345]
	writePublishMessage(&stream, 3, "jobs", "work", bodyThree, 1000, false)

	writePublishMessage(&stream, 4, "empty", "none", nil, 1024, true)
	stream.Write(amqpframe.EncodeHeartbeat(0))

	return stream.Bytes()
}

func TestRichStreamChunkingMatchesWholeParse(t *testing.T) {
	data := richValidStream(t)
	whole := canonicalWhole(t, data)

	chunkSizes := []int{1, 2, 3, 4, 7, 8, 15, 16, 31, 32, 63, 64, 127, 128, 255, 256, 1024, 4096, 65536}
	for _, chunkSize := range chunkSizes {
		t.Run("fixed-"+string(rune('0'+chunkSize%10)), func(t *testing.T) {
			got := canonicalChunked(t, data, chunkSize)
			assertCanonicalEqual(t, whole, got)
		})
	}

	for seed := int64(1); seed <= 50; seed++ {
		got := canonicalRandomChunks(t, data, seed, 257)
		assertCanonicalEqual(t, whole, got)
	}
}

func TestChunkedMessagesReassembleExactly(t *testing.T) {
	data := richValidStream(t)
	expectedBodies := map[uint16][]byte{
		2: func() []byte {
			body := make([]byte, 100000)
			for i := range body {
				body[i] = byte(i*7 + (i >> 3))
			}
			return body
		}(),
		3: func() []byte {
			body := bytes.Repeat([]byte("segmented-job-payload-"), 578)
			return body[:12345]
		}(),
		4: {},
	}

	for _, chunkSize := range []int{1, 3, 64, 4096} {
		t.Run("chunk", func(t *testing.T) {
			parser := amqpframe.NewParser()
			collector := amqpframe.NewMessageCollector()
			for offset := 0; offset < len(data); offset += chunkSize {
				end := min(offset+chunkSize, len(data))
				parser.FeedTo(data[offset:end], collector)
			}
			if err := parser.Finish(); err != nil {
				t.Fatalf("finish: %v", err)
			}
			if len(collector.Messages) != len(expectedBodies) {
				t.Fatalf("messages=%d, want %d", len(collector.Messages), len(expectedBodies))
			}
			for _, message := range collector.Messages {
				want, ok := expectedBodies[message.Channel]
				if !ok {
					t.Fatalf("unexpected channel %d", message.Channel)
				}
				if !bytes.Equal(message.Body, want) {
					t.Fatalf("channel %d body mismatch: got %d bytes, want %d", message.Channel, len(message.Body), len(want))
				}
				if message.BodySize != uint64(len(want)) {
					t.Fatalf("channel %d body size=%d want %d", message.Channel, message.BodySize, len(want))
				}
			}
			for channelID := uint16(1); channelID <= 4; channelID++ {
				stats, ok := parser.ChannelStats(channelID)
				if !ok {
					continue
				}
				if stats.Failed {
					t.Fatalf("channel %d unexpectedly failed: %v", channelID, stats.FirstError)
				}
			}
		})
	}
}

func TestPartialFrameWaitsForCompleteFrame(t *testing.T) {
	frame := amqpframe.EncodeHeartbeat(0)
	parser := amqpframe.NewParser()

	if events := parser.Feed(frame[:6]); len(events) != 0 {
		t.Fatalf("partial header produced %d events", len(events))
	}
	if events := parser.Feed(frame[6:]); len(events) != 1 || events[0].Type != amqpframe.EventHeartbeat {
		t.Fatalf("remaining bytes produced %+v", events)
	}
	if err := parser.Finish(); err != nil {
		t.Fatalf("finish: %v", err)
	}

	parser = amqpframe.NewParser()
	if events := parser.Feed(frame[:7]); len(events) != 0 {
		t.Fatalf("header without frame-end produced %d events", len(events))
	}
	if events := parser.Feed(frame[7:]); len(events) != 1 {
		t.Fatalf("frame-end byte produced %d events", len(events))
	}
}

func TestHeartbeatFramesAreAlwaysObserved(t *testing.T) {
	var stream bytes.Buffer
	channelOpen := mustMethodArguments(t, 20, 10, map[string]amqpframe.Value{
		"out-of-band": {Type: amqpframe.ValueShortString, String: "oob"},
	})
	for i := 0; i < 20; i++ {
		stream.Write(amqpframe.EncodeHeartbeat(0))
		if i == 10 {
			stream.Write(amqpframe.EncodeMethodFrame(1, 20, 10, channelOpen))
		}
	}
	data := stream.Bytes()
	parser := amqpframe.NewParser()
	handler := &countingHandler{}
	parser.FeedTo(data, handler)
	if err := parser.Finish(); err != nil {
		t.Fatalf("finish: %v", err)
	}
	if handler.heartbeats != 20 {
		t.Fatalf("heartbeats=%d want 20", handler.heartbeats)
	}
	if handler.methods != 1 {
		t.Fatalf("methods=%d want 1", handler.methods)
	}
	if len(parser.Errors()) != 0 {
		t.Fatalf("unexpected errors: %v", parser.Errors())
	}

	events := amqpframe.NewParser().Feed(data)
	var heartbeatOffsets []int64
	for _, event := range events {
		if event.Type == amqpframe.EventHeartbeat {
			heartbeatOffsets = append(heartbeatOffsets, event.Offset)
		}
	}
	if len(heartbeatOffsets) != 20 {
		t.Fatalf("event heartbeats=%d", len(heartbeatOffsets))
	}
	for i := 1; i < len(heartbeatOffsets); i++ {
		if heartbeatOffsets[i] <= heartbeatOffsets[i-1] {
			t.Fatalf("heartbeat offsets not increasing: %v", heartbeatOffsets)
		}
	}
}
