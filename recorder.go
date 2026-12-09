package amqpframe

import (
	"crypto/sha256"
	"encoding/hex"
)

// Message is a reassembled AMQP content message. The core parser remains
// streaming; this collector is the optional application-side reassembler.
type Message struct {
	Channel      uint16
	ClassID      uint16
	Header       *ContentHeader
	BodySize     uint64
	Body         []byte
	HeaderOffset int64
	Offset       int64
	EndOffset    int64
}

type MessageCollector struct {
	Messages []*Message
	current  map[uint16]*Message
}

func NewMessageCollector() *MessageCollector {
	return &MessageCollector{current: make(map[uint16]*Message)}
}

func (c *MessageCollector) HandleEvent(event Event) {
	switch event.Type {
	case EventContentHeader:
		c.current[event.Channel] = &Message{
			Channel:      event.Channel,
			ClassID:      event.ContentHeader.ClassID,
			Header:       event.ContentHeader,
			BodySize:     event.ContentHeader.BodySize,
			HeaderOffset: event.Offset,
			Offset:       event.Offset,
		}
	case EventBody:
		if message := c.current[event.Channel]; message != nil {
			message.Body = append(message.Body, event.Body...)
		}
	case EventMessageComplete:
		message := c.current[event.Channel]
		if message == nil {
			return
		}
		message.EndOffset = event.EndOffset
		if event.Message != nil {
			message.BodySize = event.Message.BodySize
			message.Offset = event.Message.Offset
		}
		c.Messages = append(c.Messages, message)
		delete(c.current, event.Channel)
	}
}

// MultiHandler fans one parser event out to several synchronous handlers.
type MultiHandler []Handler

func (handlers MultiHandler) HandleEvent(event Event) {
	for _, handler := range handlers {
		handler.HandleEvent(event)
	}
}

func AssembleAll(data []byte) ([]*Message, []*ParseError, error) {
	parser := NewParser()
	collector := NewMessageCollector()
	parser.FeedTo(data, collector)
	finishErr := parser.Finish()
	return collector.Messages, parser.Errors(), finishErr
}

type CanonicalEvent struct {
	Type          string             `json:"type"`
	Offset        int64              `json:"offset"`
	EndOffset     int64              `json:"end_offset"`
	Channel       uint16             `json:"channel"`
	FrameType     string             `json:"frame_type,omitempty"`
	Method        *MethodFrame       `json:"method,omitempty"`
	ContentHeader *ContentHeader     `json:"content_header,omitempty"`
	BodyLength    int                `json:"body_length,omitempty"`
	BodySHA256    string             `json:"body_sha256,omitempty"`
	Message       *MessageCompletion `json:"message_complete,omitempty"`
	Error         *ParseError        `json:"error,omitempty"`
}

// CanonicalEvents removes transient buffer references and produces the stable
// trace used to prove whole-buffer and arbitrarily chunked parsing agree.
func CanonicalEvents(events []Event) []CanonicalEvent {
	canonical := make([]CanonicalEvent, 0, len(events))
	for _, event := range events {
		item := CanonicalEvent{
			Type:          event.Type.String(),
			Offset:        event.Offset,
			EndOffset:     event.EndOffset,
			Channel:       event.Channel,
			Method:        event.Method,
			ContentHeader: event.ContentHeader,
			Message:       event.Message,
			Error:         event.Error,
		}
		if event.FrameType != 0 {
			item.FrameType = event.FrameType.String()
		}
		if event.Type == EventBody {
			item.BodyLength = len(event.Body)
			sum := sha256.Sum256(event.Body)
			item.BodySHA256 = hex.EncodeToString(sum[:])
		}
		canonical = append(canonical, item)
	}
	return canonical
}
