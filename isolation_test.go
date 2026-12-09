package amqpframe_test

import (
	"bytes"
	"testing"

	"amqpframe"
)

func TestBadFrameEndOnMethodIsChannelLocalAndChunkStable(t *testing.T) {
	var before bytes.Buffer
	writePublishMessage(&before, 1, "exchange-one", "route-one", []byte("healthy-channel-one"), 8, false)

	badArguments := mustMethodArguments(t, 20, 10, map[string]amqpframe.Value{
		"out-of-band": {Type: amqpframe.ValueShortString, String: "bad-channel"},
	})
	badFrame := amqpframe.EncodeMethodFrame(2, 20, 10, badArguments)
	badOffset := before.Len()

	data := append(before.Bytes(), badFrame...)
	corruptOffset := badOffset + len(badFrame) - 1
	data[corruptOffset] = 0x00

	afterArguments := mustMethodArguments(t, 20, 10, map[string]amqpframe.Value{
		"out-of-band": {Type: amqpframe.ValueShortString, String: "healthy-channel-three"},
	})
	data = append(data, amqpframe.EncodeMethodFrame(3, 20, 10, afterArguments)...)

	parser := amqpframe.NewParser()
	collector := amqpframe.NewMessageCollector()
	parser.FeedTo(data, collector)
	if err := parser.Finish(); err != nil {
		t.Fatalf("unexpected truncation: %v", err)
	}
	errors := parser.Errors()
	if len(errors) != 1 {
		t.Fatalf("errors=%d: %v", len(errors), errors)
	}
	bad := errors[0]
	if bad.Code != amqpframe.ErrBadFrameEnd || bad.Offset != int64(corruptOffset) || bad.Channel != 2 {
		t.Fatalf("bad error=%+v corruptOffset=%d", bad, corruptOffset)
	}
	if stats, _ := parser.ChannelStats(1); stats.Failed {
		t.Fatal("channel 1 should remain healthy")
	}
	if stats, _ := parser.ChannelStats(2); !stats.Failed || stats.FirstError != bad {
		t.Fatalf("channel 2 stats=%+v", stats)
	}
	if stats, _ := parser.ChannelStats(3); stats.Failed {
		t.Fatal("channel 3 should remain healthy")
	}
	if len(collector.Messages) != 1 || collector.Messages[0].Channel != 1 {
		t.Fatalf("messages=%+v", collector.Messages)
	}
	if string(collector.Messages[0].Body) != "healthy-channel-one" {
		t.Fatalf("body=%q", collector.Messages[0].Body)
	}

	whole := canonicalWhole(t, data)
	for _, chunkSize := range []int{1, 2, 3, 5, 7, 13, 64, 4096} {
		got := canonicalChunked(t, data, chunkSize)
		assertCanonicalEqual(t, whole, got)
	}
	for seed := int64(1); seed <= 20; seed++ {
		got := canonicalRandomChunks(t, data, seed, 97)
		assertCanonicalEqual(t, whole, got)
	}
}

func TestBadFrameEndOnBodyLeavesOtherChannelsComplete(t *testing.T) {
	var before bytes.Buffer
	writePublishMessage(&before, 1, "ex", "one", []byte("CHANNEL-1-BODY"), 16, false)

	var badChannel bytes.Buffer
	writePublishMessage(&badChannel, 2, "ex", "two", []byte("CHANNEL-2-BAD!!"), 16, false)
	badStart := before.Len()
	data := append(before.Bytes(), badChannel.Bytes()...)
	corruptOffset := badStart + badChannel.Len() - 1
	data[corruptOffset] = 0x00

	var after bytes.Buffer
	writePublishMessage(&after, 3, "ex", "three", []byte("CHANNEL-3-BODY"), 16, false)
	data = append(data, after.Bytes()...)

	parser := amqpframe.NewParser()
	collector := amqpframe.NewMessageCollector()
	parser.FeedTo(data, collector)
	if err := parser.Finish(); err != nil {
		t.Fatalf("Finish: %v", err)
	}
	if len(parser.Errors()) != 1 || parser.Errors()[0].Code != amqpframe.ErrBadFrameEnd {
		t.Fatalf("errors=%v", parser.Errors())
	}
	if parser.Errors()[0].Offset != int64(corruptOffset) || parser.Errors()[0].Channel != 2 {
		t.Fatalf("error=%+v offset=%d", parser.Errors()[0], corruptOffset)
	}

	byChannel := make(map[uint16]*amqpframe.Message)
	for _, message := range collector.Messages {
		byChannel[message.Channel] = message
	}
	if _, ok := byChannel[2]; ok {
		t.Fatal("corrupt channel 2 must not emit a complete message")
	}
	if got := byChannel[1]; got == nil || string(got.Body) != "CHANNEL-1-BODY" {
		t.Fatalf("channel 1 message=%+v", byChannel[1])
	}
	if got := byChannel[3]; got == nil || string(got.Body) != "CHANNEL-3-BODY" {
		t.Fatalf("channel 3 message=%+v", byChannel[3])
	}
	if stats, _ := parser.ChannelStats(2); !stats.Failed {
		t.Fatal("channel 2 exchange must be marked failed")
	}
	for _, channelID := range []uint16{1, 3} {
		if stats, _ := parser.ChannelStats(channelID); stats.Failed {
			t.Fatalf("channel %d contaminated by channel 2", channelID)
		}
	}

	whole := canonicalWhole(t, data)
	for _, chunkSize := range []int{1, 4, 17, 100} {
		assertCanonicalEqual(t, whole, canonicalChunked(t, data, chunkSize))
	}
}

func TestTruncatedFrameErrorOffsetIsChunkIndependent(t *testing.T) {
	data := richValidStream(t)
	cuts := []int{1, 7, 8, 50, 51, 52, 100, 1000, 5000, len(data) - 1}
	for _, cut := range cuts {
		if cut <= 0 || cut >= len(data) {
			continue
		}
		prefix := data[:cut]

		wholeParser := amqpframe.NewParser()
		wholeEvents := wholeParser.Feed(prefix)
		wholeErr := wholeParser.Finish()
		if wholeErr == nil {
			t.Fatalf("cut %d expected truncation", cut)
		}
		wholeCanonical := amqpframe.CanonicalEvents(wholeEvents)

		for _, chunkSize := range []int{1, 3, 64} {
			chunkParser := amqpframe.NewParser()
			var events []amqpframe.Event
			for offset := 0; offset < len(prefix); offset += chunkSize {
				end := min(offset+chunkSize, len(prefix))
				events = append(events, chunkParser.Feed(prefix[offset:end])...)
			}
			chunkErr := chunkParser.Finish()
			if chunkErr == nil {
				t.Fatalf("chunk %d cut %d expected truncation", chunkSize, cut)
			}
			wholeParseError := wholeErr.(*amqpframe.ParseError)
			chunkParseError := chunkErr.(*amqpframe.ParseError)
			if wholeParseError.Code != chunkParseError.Code ||
				wholeParseError.Offset != chunkParseError.Offset ||
				wholeParseError.FrameStart != chunkParseError.FrameStart ||
				wholeParseError.Channel != chunkParseError.Channel {
				t.Fatalf("cut=%d chunk=%d error mismatch whole=%+v chunk=%+v", cut, chunkSize, wholeParseError, chunkParseError)
			}
			assertCanonicalEqual(t, wholeCanonical, amqpframe.CanonicalEvents(events))
		}
	}
}

func TestUnknownFrameTypeErrorPosition(t *testing.T) {
	frame := amqpframe.EncodeFrame(9, 5, nil)
	parser := amqpframe.NewParser()
	events := parser.Feed(frame)
	if len(events) != 1 || events[0].Error == nil {
		t.Fatalf("expected error event, got %+v", events)
	}
	err := events[0].Error
	if err.Code != amqpframe.ErrUnknownFrameType || err.Offset != 0 || err.Channel != 5 {
		t.Fatalf("unexpected error: %+v", err)
	}
}

func TestLaterMessageOnFailedChannelIsCompleteButExchangeStaysFailed(t *testing.T) {
	var stream bytes.Buffer
	writePublishMessage(&stream, 1, "ex", "one", []byte("healthy-channel-one"), 8, false)

	badArguments := mustMethodArguments(t, 20, 10, map[string]amqpframe.Value{
		"out-of-band": {Type: amqpframe.ValueShortString, String: "bad-before-message"},
	})
	badFrame := amqpframe.EncodeMethodFrame(2, 20, 10, badArguments)
	badStart := stream.Len()
	stream.Write(badFrame)
	corruptOffset := badStart + len(badFrame) - 1

	data := stream.Bytes()
	data[corruptOffset] = 0x00

	laterBody := []byte("later-complete-on-channel-two")
	var laterMessage bytes.Buffer
	writePublishMessage(&laterMessage, 2, "ex", "two-later", laterBody, 7, true)
	data = append(data, laterMessage.Bytes()...)

	var channelThree bytes.Buffer
	writePublishMessage(&channelThree, 3, "ex", "three", []byte("healthy-channel-three"), 8, false)
	data = append(data, channelThree.Bytes()...)

	parser := amqpframe.NewParser()
	collector := amqpframe.NewMessageCollector()
	parser.FeedTo(data, collector)
	if err := parser.Finish(); err != nil {
		t.Fatalf("Finish: %v", err)
	}
	if len(parser.Errors()) != 1 {
		t.Fatalf("errors=%v", parser.Errors())
	}
	if parser.Errors()[0].Code != amqpframe.ErrBadFrameEnd || parser.Errors()[0].Channel != 2 {
		t.Fatalf("unexpected first error: %+v", parser.Errors()[0])
	}

	byChannel := make(map[uint16]*amqpframe.Message)
	for _, message := range collector.Messages {
		byChannel[message.Channel] = message
	}
	lateMessage := byChannel[2]
	if lateMessage == nil || !bytes.Equal(lateMessage.Body, laterBody) {
		t.Fatalf("channel 2 later message=%+v want %q", lateMessage, laterBody)
	}
	if byChannel[1] == nil || string(byChannel[1].Body) != "healthy-channel-one" {
		t.Fatalf("channel 1 message=%+v", byChannel[1])
	}
	if byChannel[3] == nil || string(byChannel[3].Body) != "healthy-channel-three" {
		t.Fatalf("channel 3 message=%+v", byChannel[3])
	}

	stats, ok := parser.ChannelStats(2)
	if !ok {
		t.Fatal("channel 2 stats missing")
	}
	if !stats.Failed {
		t.Fatal("channel 2 exchange must remain failed after an earlier bad frame")
	}
	if stats.Messages != 1 || stats.BodyBytes != uint64(len(laterBody)) {
		t.Fatalf("channel 2 stats=%+v", stats)
	}

	whole := canonicalWhole(t, data)
	for _, chunkSize := range []int{1, 3, 8, 64} {
		assertCanonicalEqual(t, whole, canonicalChunked(t, data, chunkSize))
	}
	for seed := int64(1); seed <= 10; seed++ {
		assertCanonicalEqual(t, whole, canonicalRandomChunks(t, data, seed, 128))
	}
}
