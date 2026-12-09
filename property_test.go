package mimeflow

import (
	"bytes"
	"encoding/base64"
	"math/rand"
	"mime/quotedprintable"
	"reflect"
	"testing"
)

func TestRandomBase64MatchesStandardEncoding(t *testing.T) {
	rng := rand.New(rand.NewSource(0x4D314D45))
	for caseIndex := 0; caseIndex < 80; caseIndex++ {
		raw := make([]byte, rng.Intn(5000))
		if _, err := rng.Read(raw); err != nil {
			t.Fatal(err)
		}
		encoded := base64.StdEncoding.EncodeToString(raw)
		var wrapped bytes.Buffer
		for start := 0; start < len(encoded); start += 76 {
			end := minInt(start+76, len(encoded))
			wrapped.WriteString(encoded[start:end])
			wrapped.WriteString("\r\n")
		}
		data := testMessage("base64", wrapped.Bytes())
		report, err := DecodeBytes(data)
		if err != nil {
			t.Fatalf("case %d: %v", caseIndex, err)
		}
		if !bytes.Equal(report.Messages[0].Body, raw) {
			t.Fatalf("case %d: decoded %d bytes, want %d", caseIndex, len(report.Messages[0].Body), len(raw))
		}
		for _, size := range []int{1, 3, 7, 64, 4096} {
			chunkReport, chunkErr := collectWithChunks(t, data, size)
			if chunkErr != nil {
				t.Fatalf("case %d size %d: %v", caseIndex, size, chunkErr)
			}
			if !bytes.Equal(chunkReport.Messages[0].Body, raw) {
				t.Fatalf("case %d size %d mismatch", caseIndex, size)
			}
		}
	}
}

func TestRandomQuotedPrintableMatchesStandardWriter(t *testing.T) {
	rng := rand.New(rand.NewSource(0x5150303031))
	for caseIndex := 0; caseIndex < 80; caseIndex++ {
		raw := make([]byte, rng.Intn(5000))
		if _, err := rng.Read(raw); err != nil {
			t.Fatal(err)
		}
		var encoded bytes.Buffer
		writer := quotedprintable.NewWriter(&encoded)
		writer.Binary = true
		if _, err := writer.Write(raw); err != nil {
			t.Fatal(err)
		}
		if err := writer.Close(); err != nil {
			t.Fatal(err)
		}
		data := testMessage("quoted-printable", encoded.Bytes())
		report, err := DecodeBytes(data)
		if err != nil {
			t.Fatalf("case %d encoded=%q: %v", caseIndex, encoded.String(), err)
		}
		if !bytes.Equal(report.Messages[0].Body, raw) {
			t.Fatalf("case %d: got % x, want % x", caseIndex, report.Messages[0].Body[:minInt(32, len(report.Messages[0].Body))], raw[:minInt(32, len(raw))])
		}
		for seed := int64(1); seed <= 5; seed++ {
			chunkReport, chunkErr := collectRandomChunks(t, data, seed*100+int64(caseIndex), 11)
			if chunkErr != nil {
				t.Fatalf("case %d seed %d: %v", caseIndex, seed, chunkErr)
			}
			if !bytes.Equal(chunkReport.Messages[0].Body, raw) {
				t.Fatalf("case %d seed %d chunk mismatch", caseIndex, seed)
			}
		}
	}
}

type eventRecord struct {
	Kind     EventKind
	Message  int
	Offset   int64
	Header   Header
	Headers  []Header
	Encoding string
	Data     []byte
}

func collectEventRecords(t *testing.T, data []byte, chunkSize int, opts ...Option) []eventRecord {
	t.Helper()
	engine := NewEngine(opts...)
	var records []eventRecord
	emit := func(event Event) {
		record := eventRecord{
			Kind:     event.Kind,
			Message:  event.Message,
			Offset:   event.Offset,
			Header:   event.Header,
			Encoding: event.Encoding,
			Data:     append([]byte(nil), event.Data...),
			Headers:  append([]Header(nil), event.Headers...),
		}
		records = append(records, record)
	}
	for start := 0; start < len(data); start += chunkSize {
		end := minInt(start+chunkSize, len(data))
		if err := engine.Feed(data[start:end], emit); err != nil {
			t.Fatalf("Feed chunk %d: %v", start, err)
		}
	}
	if err := engine.Finish(emit); err != nil {
		t.Fatalf("Finish: %v", err)
	}
	return records
}

func TestEventSequenceInvariantUnderChunking(t *testing.T) {
	first := testMessage("base64", []byte("VGhpcyBpcyBldmVudCBvbmU=\r\n"))
	second := testMessage("quoted-printable", []byte("Event=20two=\r\nline\r\n"))
	stream := append(append([]byte("From envelope\r\n"), first...), []byte("From envelope-two\r\n")...)
	stream = append(stream, second...)

	oneShot := collectEventRecords(t, stream, len(stream), WithBoundary(BoundaryMBox))
	for _, size := range []int{1, 2, 3, 7, 31, 1024} {
		chunked := collectEventRecords(t, stream, size, WithBoundary(BoundaryMBox))
		if !reflect.DeepEqual(chunked, oneShot) {
			t.Fatalf("event sequence differs for chunk size %d", size)
		}
	}
}
