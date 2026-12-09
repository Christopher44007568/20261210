package thriftcompact

import (
	"fmt"
	"math/rand"
	"testing"
)

func runStableErrorModes(t *testing.T, name string, data []byte, cfg Config, wantCode ErrorCode, wantOffset int64, checkOffset bool) {
	t.Helper()
	modes := []ChunkConfig{
		{Mode: ChunkWhole, Parser: cfg},
		{Mode: ChunkByte, Parser: cfg},
		{Mode: ChunkRandom, Seed: 42, MaxBlock: 7, Parser: cfg},
	}
	var canonical string
	var expectedKey string
	for i, modeCfg := range modes {
		rec, err := RunCanonicalChunked(data, modeCfg)
		if err == nil {
			t.Fatalf("%s/mode%d: expected error, got canonical %d lines", name, i, len(rec.Lines))
		}
		pe, ok := AsParseError(err)
		if !ok {
			t.Fatalf("%s/mode%d: error is not *ParseError: %T %v", name, i, err, err)
		}
		if pe.Code != wantCode {
			t.Fatalf("%s/mode%d: code=%s want %s (err=%v)", name, i, pe.Code, wantCode, err)
		}
		if checkOffset && pe.Offset != wantOffset {
			t.Fatalf("%s/mode%d: offset=%d want %d", name, i, pe.Offset, wantOffset)
		}
		key := fmt.Sprintf("%s@%d", pe.Code, pe.Offset)
		if i == 0 {
			expectedKey = key
			canonical = rec.Canonical()
		} else {
			if key != expectedKey {
				t.Fatalf("%s/mode%d: error key=%s want %s", name, i, key, expectedKey)
			}
			if rec.Canonical() != canonical {
				t.Fatalf("%s/mode%d: event prefix/canonical trace changed", name, i)
			}
		}
	}
}

func TestMalformedProtocolAndOffsetsAreChunkIndependent(t *testing.T) {
	rich := BuildRichMessage()
	schema := RichSchema()

	badProtocol := append([]byte(nil), rich...)
	badProtocol[0] = 0x00
	runStableErrorModes(t, "bad-protocol-id", badProtocol, Config{Schema: schema}, ErrProtocolID, 0, true)

	badVersion := append([]byte(nil), rich...)
	badVersion[1] = byte(MessageCall)<<5 | 2
	runStableErrorModes(t, "bad-version", badVersion, Config{Schema: schema}, ErrVersion, 1, true)

	badType := append([]byte(nil), rich...)
	badType[1] = 0x01 // version=1, message type bits=0
	runStableErrorModes(t, "bad-message-type", badType, Config{Schema: schema}, ErrMessageType, 1, true)

	truncatedRich := rich[:len(rich)-1]
	runStableErrorModes(t, "truncated-rich", truncatedRich, Config{Schema: schema}, ErrTruncated, int64(len(truncatedRich)), true)

	envWriter := NewWireWriter()
	envWriter.MessageBegin("M", MessageCall, 0)
	envelope := append([]byte(nil), envWriter.Bytes()...)

	unknownType := append(append([]byte(nil), envelope...), 0x1e, 0x00)
	runStableErrorModes(t, "unknown-wire-type", unknownType, Config{}, ErrInvalidWireType, int64(len(envelope)), true)

	invalidBool := append(append([]byte(nil), envelope...),
		0x19, // field 1 delta, type list
		0x11, // list count=1, element type bool(1)
		0x00, // invalid standalone boolean encoding
	)
	runStableErrorModes(t, "invalid-bool", invalidBool, Config{}, ErrInvalidBoolean, int64(len(envelope)+2), true)

	hugeLengthWriter := NewWireWriter()
	hugeLengthWriter.UVarint(1_000_000_000)
	hugeLength := append(append([]byte(nil), envelope...), 0x18)
	hugeLength = append(hugeLength, hugeLengthWriter.Bytes()...)
	runStableErrorModes(t, "huge-binary-length-waits-for-eof", hugeLength, Config{}, ErrTruncated, int64(len(hugeLength)), true)

	overflowVarint := append(append([]byte(nil), envelope...),
		0x18,
		0xff, 0xff, 0xff, 0xff, 0xff, 0x00,
	)
	runStableErrorModes(t, "varint-overflow", overflowVarint, Config{}, ErrVarintOverflow, int64(len(envelope)+5), true)

	runStableErrorModes(t, "empty-input", nil, Config{}, ErrTruncated, 0, true)

	deepData := BuildRichMessage()
	runStableErrorModes(t, "depth-limit", deepData, Config{MaxDepth: 3}, ErrDepthLimit, -1, false)

	trailing := append(append([]byte(nil), rich...), 0x00)
	runStableErrorModes(t, "one-message-trailing", trailing, Config{OneMessage: true, Schema: schema}, ErrTrailingBytes, int64(len(rich)), true)
}

func TestMalformedRandomMutationsNeverPanicOrEscapeBounds(t *testing.T) {
	rng := rand.New(rand.NewSource(20261210))
	base := BuildRichMessage()
	for iteration := 0; iteration < 250; iteration++ {
		data := append([]byte(nil), base...)
		switch iteration % 5 {
		case 0:
			for j := 0; j < 1+rng.Intn(24); j++ {
				data[rng.Intn(len(data))] = byte(rng.Intn(256))
			}
		case 1:
			data = data[:rng.Intn(len(data)+1)]
		case 2:
			data = append(data, make([]byte, rng.Intn(64))...)
		case 3:
			at := rng.Intn(len(data) + 1)
			inserted := make([]byte, 1+rng.Intn(16))
			for i := range inserted {
				inserted[i] = byte(rng.Intn(256))
			}
			data = append(data[:at], append(inserted, data[at:]...)...)
		case 4:
			for j := 0; j < 8; j++ {
				pos := rng.Intn(len(data))
				data[pos] ^= byte(rng.Intn(256))
			}
		}

		for _, mode := range []ChunkMode{ChunkWhole, ChunkByte, ChunkRandom} {
			cfg := ChunkConfig{
				Mode:     mode,
				Seed:     int64(iteration + 1),
				MaxBlock: 1 + rng.Intn(17),
				Parser:   Config{Schema: RichSchema()},
			}
			_, _ = RunCanonicalChunked(data, cfg)
		}
	}
}

func TestConcatenatedMessagesCountAndChunkEquivalence(t *testing.T) {
	data, count := BuildRepeatedStream(2000)
	if count < 2 {
		t.Fatalf("expected multiple messages, count=%d", count)
	}
	handler := &CountHandler{}
	parser := NewParser(Config{Schema: RichSchema()})
	if err := parser.FeedTo(data, handler); err != nil {
		t.Fatal(err)
	}
	if err := parser.Finish(); err != nil {
		t.Fatal(err)
	}
	if handler.Messages != int64(count) {
		t.Fatalf("messages=%d want %d", handler.Messages, count)
	}

	whole, err := RunCanonicalChunked(data, ChunkConfig{Mode: ChunkWhole, Parser: Config{Schema: RichSchema()}})
	if err != nil {
		t.Fatal(err)
	}
	random, err := RunCanonicalChunked(data, ChunkConfig{Mode: ChunkRandom, Seed: 77, MaxBlock: 11, Parser: Config{Schema: RichSchema()}})
	if err != nil {
		t.Fatal(err)
	}
	if random.Canonical() != whole.Canonical() {
		t.Fatalf("concatenated stream chunk trace mismatch:\n%s", firstCanonicalDiff(whole.Canonical(), random.Canonical()))
	}
}
