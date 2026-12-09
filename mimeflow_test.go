package mimeflow

import (
	"bytes"
	"encoding/base64"
	"errors"
	"fmt"
	"math/rand"
	"reflect"
	"testing"
)

func testMessage(encoding string, body []byte) []byte {
	var builder bytes.Buffer
	builder.WriteString("From: tester@example.com\r\n")
	builder.WriteString("Subject: differential test\r\n")
	if encoding != "" {
		fmt.Fprintf(&builder, "Content-Transfer-Encoding: %s\r\n", encoding)
	}
	builder.WriteString("X-Test: yes\r\n")
	builder.WriteString("\r\n")
	builder.Write(body)
	return builder.Bytes()
}

func collectWithChunks(t *testing.T, data []byte, chunkSize int, opts ...Option) (*Report, error) {
	t.Helper()
	var chunks [][]byte
	for start := 0; start < len(data); start += chunkSize {
		end := start + chunkSize
		if end > len(data) {
			end = len(data)
		}
		chunks = append(chunks, data[start:end])
	}
	return CollectReport(chunks, opts...)
}

func collectRandomChunks(t *testing.T, data []byte, seed int64, maxSize int, opts ...Option) (*Report, error) {
	t.Helper()
	rng := rand.New(rand.NewSource(seed))
	var chunks [][]byte
	for start := 0; start < len(data); {
		size := 1 + rng.Intn(maxSize)
		end := minInt(start+size, len(data))
		chunks = append(chunks, data[start:end])
		start = end
	}
	return CollectReport(chunks, opts...)
}

func firstBody(t *testing.T, data []byte, opts ...Option) ([]byte, error) {
	t.Helper()
	report, err := DecodeBytes(data, opts...)
	if err != nil {
		return nil, err
	}
	if len(report.Messages) != 1 {
		t.Fatalf("expected one message, got %d", len(report.Messages))
	}
	return report.Messages[0].Body, nil
}

func TestBase64KnownVectorsAndWrapping(t *testing.T) {
	vectors := []struct {
		name string
		body string
		want []byte
	}{
		{"empty", "", nil},
		{"one byte padded", "Zg==", []byte("f")},
		{"two bytes padded", "Zm8=", []byte("fo")},
		{"three bytes unpadded", "Zm9v", []byte("foo")},
		{"six bytes", "Zm9vYmFy", []byte("foobar")},
		{"lowercase alphabet", "Zm9vYmF6", []byte("foobaz")},
	}
	for _, vector := range vectors {
		t.Run(vector.name, func(t *testing.T) {
			data := testMessage("base64", []byte(vector.body))
			got, err := firstBody(t, data)
			if err != nil {
				t.Fatalf("DecodeBytes: %v", err)
			}
			if !bytes.Equal(got, vector.want) {
				t.Fatalf("body = %q, want %q", got, vector.want)
			}
			for _, size := range []int{1, 2, 3, 4, 7, 16, 64} {
				report, err := collectWithChunks(t, data, size)
				if err != nil {
					t.Fatalf("chunk size %d: %v", size, err)
				}
				if !bytes.Equal(report.Messages[0].Body, vector.want) {
					t.Fatalf("chunk size %d body = %q, want %q", size, report.Messages[0].Body, vector.want)
				}
			}
		})
	}

	raw := bytes.Repeat([]byte("The quick brown fox jumps over the lazy dog. "), 120)
	encoded := base64.StdEncoding.EncodeToString(raw)
	var wrapped bytes.Buffer
	for start := 0; start < len(encoded); start += 76 {
		end := minInt(start+76, len(encoded))
		wrapped.WriteString(encoded[start:end])
		wrapped.WriteString("\r\n")
	}
	data := testMessage("base64", wrapped.Bytes())
	got, err := firstBody(t, data)
	if err != nil {
		t.Fatalf("wrapped base64: %v", err)
	}
	if !bytes.Equal(got, raw) {
		t.Fatalf("wrapped base64 mismatch: got %d bytes, want %d", len(got), len(raw))
	}
	for seed := int64(1); seed <= 20; seed++ {
		report, err := collectRandomChunks(t, data, seed, 37)
		if err != nil {
			t.Fatalf("random chunk seed %d: %v", seed, err)
		}
		if !bytes.Equal(report.Messages[0].Body, raw) {
			t.Fatalf("random chunk seed %d changed body", seed)
		}
	}
}

func TestQuotedPrintableRules(t *testing.T) {
	vectors := []struct {
		name string
		body string
		want []byte
	}{
		{"hex escape", "Hello=20World=21", []byte("Hello World!")},
		{"soft CRLF break", "Hello=\r\nWorld", []byte("HelloWorld")},
		{"soft LF break", "Hello=\nWorld", []byte("HelloWorld")},
		{"utf8 bytes", "=E4=B8=AD=E6=96=87", []byte{0xe4, 0xb8, 0xad, 0xe6, 0x96, 0x87}},
		{"hard CRLF preserved", "Line1\r\nLine2\r\n", []byte("Line1\r\nLine2\r\n")},
		{"tab and space", "a\t b =20 c", []byte("a\t b   c")},
		{"mixed soft and hard", "a=\r\nb=20c\r\nd", []byte("ab c\r\nd")},
	}
	for _, vector := range vectors {
		t.Run(vector.name, func(t *testing.T) {
			data := testMessage("quoted-printable", []byte(vector.body))
			got, err := firstBody(t, data)
			if err != nil {
				t.Fatalf("DecodeBytes: %v", err)
			}
			if !bytes.Equal(got, vector.want) {
				t.Fatalf("got % x, want % x", got, vector.want)
			}
			for _, size := range []int{1, 2, 3, 5, 8, 13, 64} {
				report, err := collectWithChunks(t, data, size)
				if err != nil {
					t.Fatalf("chunk %d: %v", size, err)
				}
				if !bytes.Equal(report.Messages[0].Body, vector.want) {
					t.Fatalf("chunk %d got % x want % x", size, report.Messages[0].Body, vector.want)
				}
			}
		})
	}
}

func TestHeaderOrderAndFolding(t *testing.T) {
	data := []byte("From: first@example.com\r\n" +
		"Subject: order\r\n" +
		"X-Folded: start\r\n" +
		"\tcontinuation one\r\n" +
		"  continuation two\r\n" +
		"Content-Transfer-Encoding: base64\r\n" +
		"X-Last: value\r\n" +
		"\r\n" +
		"Zm9v\r\n")
	report, err := DecodeBytes(data)
	if err != nil {
		t.Fatal(err)
	}
	message := report.Messages[0]
	names := make([]string, len(message.Headers))
	values := make([]string, len(message.Headers))
	for i, header := range message.Headers {
		names[i] = header.Name
		values[i] = header.Value
	}
	wantNames := []string{"From", "Subject", "X-Folded", "Content-Transfer-Encoding", "X-Last"}
	if !reflect.DeepEqual(names, wantNames) {
		t.Fatalf("header order = %v, want %v", names, wantNames)
	}
	if got := message.Headers[2].Value; got != "start continuation one continuation two" {
		t.Fatalf("folded value = %q", got)
	}
	if message.Encoding != "base64" {
		t.Fatalf("encoding = %q", message.Encoding)
	}
	if !bytes.Equal(message.Body, []byte("foo")) {
		t.Fatalf("body = %q", message.Body)
	}

	for _, size := range []int{1, 2, 3, 17, 128} {
		chunkReport, chunkErr := collectWithChunks(t, data, size)
		if chunkErr != nil {
			t.Fatalf("size %d: %v", size, chunkErr)
		}
		if !reflect.DeepEqual(chunkReport, report) {
			t.Fatalf("chunk size %d changed report", size)
		}
	}
}

func TestContinuousMessagesBoundaries(t *testing.T) {
	firstBase64 := testMessage("base64", []byte("VGhpcyBpcyBtZXNzYWdlIG9uZS4=\r\n"))
	secondQP := testMessage("quoted-printable", []byte("Second=20message=20two\r\n"))
	concat := append(append([]byte(nil), firstBase64...), secondQP...)

	report, err := DecodeBytes(concat)
	if err != nil {
		t.Fatal(err)
	}
	if len(report.Messages) != 2 {
		t.Fatalf("messages = %d, want 2", len(report.Messages))
	}
	if got := report.Messages[0].Body; string(got) != "This is message one." {
		t.Fatalf("first body = %q", got)
	}
	if got := report.Messages[1].Body; string(got) != "Second message two\r\n" {
		t.Fatalf("second body = %q", got)
	}
	if report.Messages[0].EndOffset != int64(len(firstBase64)) {
		t.Fatalf("first end offset = %d, want %d", report.Messages[0].EndOffset, len(firstBase64))
	}
	if report.Messages[1].StartOffset != int64(len(firstBase64)) {
		t.Fatalf("second start = %d, want %d", report.Messages[1].StartOffset, len(firstBase64))
	}

	for _, size := range []int{1, 2, 3, 8, 64, 4096} {
		chunkReport, chunkErr := collectWithChunks(t, concat, size)
		if chunkErr != nil {
			t.Fatalf("concat chunk %d: %v", size, chunkErr)
		}
		if !reflect.DeepEqual(chunkReport, report) {
			t.Fatalf("concat chunk %d report differs", size)
		}
	}

	mbox := append([]byte("From envelope-one Mon Jan  1 00:00:00 2026\n"), firstBase64...)
	mbox = append(mbox, []byte("From envelope-two Tue Jan  2 00:00:00 2026\n")...)
	mbox = append(mbox, secondQP...)
	mboxReport, err := DecodeBytes(mbox, WithBoundary(BoundaryMBox))
	if err != nil {
		t.Fatal(err)
	}
	if len(mboxReport.Messages) != 2 {
		t.Fatalf("mbox messages = %d", len(mboxReport.Messages))
	}
	if !bytes.Equal(mboxReport.Messages[0].Body, report.Messages[0].Body) ||
		!bytes.Equal(mboxReport.Messages[1].Body, report.Messages[1].Body) {
		t.Fatal("mbox bodies differ")
	}
	for seed := int64(1); seed <= 10; seed++ {
		chunkReport, chunkErr := collectRandomChunks(t, mbox, seed, 19, WithBoundary(BoundaryMBox))
		if chunkErr != nil {
			t.Fatalf("mbox random seed %d: %v", seed, chunkErr)
		}
		if !reflect.DeepEqual(chunkReport.Messages, mboxReport.Messages) {
			t.Fatalf("mbox random seed %d changed messages", seed)
		}
	}
}

func TestHeaderBoundaryModeForQP(t *testing.T) {
	first := testMessage("quoted-printable", []byte("safe first body line\r\n"))
	second := testMessage("quoted-printable", []byte("safe second body line\r\n"))
	stream := append(first, second...)

	autoReport, err := DecodeBytes(stream)
	if err != nil {
		t.Fatal(err)
	}
	headerReport, err := DecodeBytes(stream, WithBoundary(BoundaryHeader))
	if err != nil {
		t.Fatal(err)
	}
	if len(headerReport.Messages) != 2 {
		t.Fatalf("BoundaryHeader messages = %d, want 2", len(headerReport.Messages))
	}
	if string(headerReport.Messages[0].Body) != "safe first body line\r\n" {
		t.Fatalf("first QP body = %q", headerReport.Messages[0].Body)
	}
	if string(headerReport.Messages[1].Body) != "safe second body line\r\n" {
		t.Fatalf("second QP body = %q", headerReport.Messages[1].Body)
	}
	if len(autoReport.Messages) != 2 {
		t.Fatalf("Auto confirmed header block should split QP stream, got %d", len(autoReport.Messages))
	}
	if !reflect.DeepEqual(autoReport, headerReport) {
		t.Fatalf("Auto candidate confirmation differs from explicit header mode: %#v vs %#v", autoReport, headerReport)
	}
	for _, size := range []int{1, 2, 3, 8, 64} {
		chunkReport, chunkErr := collectWithChunks(t, stream, size)
		if chunkErr != nil {
			t.Fatalf("Auto QP concat chunk %d: %v", size, chunkErr)
		}
		if !reflect.DeepEqual(chunkReport, autoReport) {
			t.Fatalf("Auto QP concat chunk %d report differs", size)
		}
	}
}

func TestAutoQPCandidateRollbackForHeaderLikeBody(t *testing.T) {
	body := []byte("Subject: this is body text\r\nOrdinary continuation line\r\n")
	data := testMessage("quoted-printable", body)
	report, err := DecodeBytes(data)
	if err != nil {
		t.Fatal(err)
	}
	if len(report.Messages) != 1 {
		t.Fatalf("header-shaped QP body must not start a new mail, got %d", len(report.Messages))
	}
	if !bytes.Equal(report.Messages[0].Body, body) {
		t.Fatalf("rolled-back body = %q, want %q", report.Messages[0].Body, body)
	}
	for _, size := range []int{1, 2, 3, 5, 13, 64} {
		chunkReport, chunkErr := collectWithChunks(t, data, size)
		if chunkErr != nil {
			t.Fatalf("chunk %d: %v", size, chunkErr)
		}
		if !reflect.DeepEqual(chunkReport, report) {
			t.Fatalf("chunk %d changed rollback result", size)
		}
	}
}

type errorCase struct {
	name       string
	data       []byte
	wantKind   ErrorKind
	wantOffset int64
}

func TestMalformedInputsHaveStableOffsets(t *testing.T) {
	cases := []errorCase{
		{"base64 illegal symbol", testMessage("base64", []byte("Z!==\r\n")), ErrInvalidBase64, -1},
		{"base64 early padding", testMessage("base64", []byte("A=\r\n")), ErrInvalidPadding, -1},
		{"base64 three pads", testMessage("base64", []byte("A===\r\n")), ErrInvalidPadding, -1},
		{"base64 data after first pad", testMessage("base64", []byte("AA=A\r\n")), ErrInvalidPadding, -1},
		{"base64 missing second pad", testMessage("base64", []byte("AA=")), ErrTruncatedBase64, -1},
		{"base64 missing single pad", testMessage("base64", []byte("AAA")), ErrTruncatedBase64, -1},
		{"base64 trailing garbage after pad", testMessage("base64", []byte("AA==X\r\n")), ErrInvalidBase64, -1},
		{"qp bad hex first", testMessage("quoted-printable", []byte("=ZZ\r\n")), ErrInvalidQuotedPrintable, -1},
		{"qp bad hex second", testMessage("quoted-printable", []byte("=4Z\r\n")), ErrInvalidQuotedPrintable, -1},
		{"qp truncated escape", testMessage("quoted-printable", []byte("=4")), ErrTruncatedQuotedPrintable, -1},
		{"bad header line", []byte("not-a-header\r\n\r\nbody\r\n"), ErrInvalidHeader, -1},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, oneShotErr := DecodeBytes(tc.data)
			if oneShotErr == nil {
				t.Fatal("expected error, got nil")
			}
			var oneShot *Error
			if !errors.As(oneShotErr, &oneShot) {
				t.Fatalf("error type %T is not *mimeflow.Error", oneShotErr)
			}
			if oneShot.Kind != tc.wantKind {
				t.Fatalf("kind = %q, want %q (error: %v)", oneShot.Kind, tc.wantKind, oneShotErr)
			}
			if tc.wantOffset >= 0 && oneShot.Offset != tc.wantOffset {
				t.Fatalf("offset = %d, want %d", oneShot.Offset, tc.wantOffset)
			}

			for size := 1; size <= 25; size++ {
				_, chunkErr := collectWithChunks(t, tc.data, size)
				if chunkErr == nil {
					t.Fatalf("chunk size %d expected error", size)
				}
				var chunkError *Error
				if !errors.As(chunkErr, &chunkError) {
					t.Fatalf("chunk size %d error type %T", size, chunkErr)
				}
				if chunkError.Kind != oneShot.Kind || chunkError.Offset != oneShot.Offset ||
					chunkError.MessageIndex != oneShot.MessageIndex || chunkError.Detail != oneShot.Detail {
					t.Fatalf("chunk size %d error = %+v, one-shot = %+v", size, chunkError, oneShot)
				}
			}
			for seed := int64(1); seed <= 30; seed++ {
				_, randomErr := collectRandomChunks(t, tc.data, seed, 7)
				if randomErr == nil {
					t.Fatalf("random seed %d expected error", seed)
				}
				var randomError *Error
				if !errors.As(randomErr, &randomError) {
					t.Fatalf("random seed %d error type", seed)
				}
				if randomError.Kind != oneShot.Kind || randomError.Offset != oneShot.Offset {
					t.Fatalf("random seed %d error = %+v, one-shot = %+v", seed, randomError, oneShot)
				}
			}
		})
	}
}

func TestTruncatedUnitReportedOnce(t *testing.T) {
	for _, data := range [][]byte{testMessage("base64", []byte("AA=")), testMessage("quoted-printable", []byte("=4"))} {
		engine := NewEngine()
		var firstErr error
		for _, b := range data {
			if err := engine.Feed([]byte{b}, func(Event) {}); err != nil {
				firstErr = err
				break
			}
		}
		if firstErr != nil {
			t.Fatalf("error should wait for Finish for a truncated final unit: %v", firstErr)
		}
		err := engine.Finish(func(Event) {})
		if err == nil {
			t.Fatal("Finish expected truncation error")
		}
		again := engine.Finish(func(Event) {})
		if again == nil || again.Error() != err.Error() {
			t.Fatalf("second Finish error = %v, want same %v", again, err)
		}
	}
}

func TestMalformedFirstMailDoesNotBecomeNextMail(t *testing.T) {
	broken := testMessage("base64", []byte("AA=\r\n"))
	next := testMessage("base64", []byte("Zm9v\r\n"))
	stream := append(broken, next...)

	_, err := DecodeBytes(stream)
	if err == nil {
		t.Fatal("expected missing padding / illegal next header error")
	}
	var decodeError *Error
	if !errors.As(err, &decodeError) {
		t.Fatal(err)
	}
	for size := 1; size <= 40; size++ {
		_, chunkErr := collectWithChunks(t, stream, size)
		if chunkErr == nil {
			t.Fatalf("chunk size %d expected failure", size)
		}
		var chunkError *Error
		if !errors.As(chunkErr, &chunkError) || chunkError.Offset != decodeError.Offset || chunkError.Kind != decodeError.Kind {
			t.Fatalf("chunk %d error %v differs from one-shot %v", size, chunkErr, decodeError)
		}
	}
}

func TestEngineWorkingSetRemainsLineBounded(t *testing.T) {
	line := bytes.Repeat([]byte("A"), 76)
	var stream bytes.Buffer
	stream.WriteString("Content-Transfer-Encoding: base64\r\n\r\n")
	for i := 0; i < 20000; i++ {
		stream.Write(line)
		stream.WriteString("\r\n")
	}
	engine := NewEngine()
	data := stream.Bytes()
	for start := 0; start < len(data); start++ {
		if err := engine.Feed(data[start:start+1], func(Event) {}); err != nil {
			t.Fatal(err)
		}
	}
	if err := engine.Finish(func(Event) {}); err != nil {
		t.Fatal(err)
	}
	if cap(engine.lineBuf) > 256 {
		t.Fatalf("line buffer capacity = %d", cap(engine.lineBuf))
	}
	if cap(engine.eolBuf) > 256 || cap(engine.bodyOut) > 256 {
		t.Fatalf("scratch capacities line=%d eol=%d body=%d", cap(engine.lineBuf), cap(engine.eolBuf), cap(engine.bodyOut))
	}
}

func minInt(a, b int) int {
	if a < b {
		return a
	}
	return b
}
