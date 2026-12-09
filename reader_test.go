package mimeflow

import (
	"bytes"
	"strings"
	"testing"
)

func TestRunReaderIdentityAndLargeInput(t *testing.T) {
	data := []byte("From: plain@example.com\r\n" +
		"Content-Transfer-Encoding: 7bit\r\n" +
		"\r\n" +
		"first line\r\n" +
		"second line\r\n")

	var bodies bytes.Buffer
	messageCount := 0
	err := RunReader(strings.NewReader(string(data)), func(event Event) {
		switch event.Kind {
		case EventMessageStart:
			messageCount++
		case EventBody:
			bodies.Write(event.Data)
		}
	})
	if err != nil {
		t.Fatal(err)
	}
	if messageCount != 1 {
		t.Fatalf("message count = %d", messageCount)
	}
	if want := "first line\r\nsecond line\r\n"; bodies.String() != want {
		t.Fatalf("identity body = %q, want %q", bodies.String(), want)
	}

	large := testMessage("base64", bytes.Repeat([]byte("QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVpb\n"), 20000))
	var largeBody bytes.Buffer
	if err := RunReader(bytes.NewReader(large), func(event Event) {
		if event.Kind == EventBody {
			largeBody.Write(event.Data)
		}
	}); err != nil {
		t.Fatal(err)
	}
	if largeBody.Len() == 0 {
		t.Fatal("expected decoded large body")
	}
}

func TestEmptyStreamHasNoMessages(t *testing.T) {
	report, err := DecodeBytes(nil)
	if err != nil {
		t.Fatalf("empty stream: %v", err)
	}
	if len(report.Messages) != 0 {
		t.Fatalf("empty stream produced %d messages", len(report.Messages))
	}

	engine := NewEngine()
	events := 0
	if err := engine.Finish(func(Event) { events++ }); err != nil {
		t.Fatal(err)
	}
	if events != 0 {
		t.Fatalf("empty engine emitted %d events", events)
	}
}
