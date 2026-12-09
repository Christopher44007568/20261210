package amqpframe

import (
	"encoding/binary"
	"fmt"
)

type Config struct {
	// MaxFramePayload, when nonzero, rejects a declared frame payload larger
	// than this value. The parser never allocates based on the declared size.
	MaxFramePayload uint32
}

type Option func(*Config)

func WithMaxFramePayload(maximum uint32) Option {
	return func(config *Config) {
		config.MaxFramePayload = maximum
	}
}

type ContentState struct {
	Header       *ContentHeader
	BodySize     uint64
	Received     uint64
	BodyFrames   int
	HeaderOffset int64
}

type ChannelState struct {
	ID             uint16
	Frames         int
	Methods        int
	ContentHeaders int
	BodyFrames     int
	Heartbeats     int
	Messages       int
	BodyBytes      uint64
	Failed         bool
	FirstError     *ParseError
	Errors         []*ParseError
	Content        *ContentState
}

type ChannelStats struct {
	ID               uint16
	Frames           int
	Methods          int
	ContentHeaders   int
	BodyFrames       int
	Heartbeats       int
	Messages         int
	BodyBytes        uint64
	Failed           bool
	FirstError       *ParseError
	ActiveBodySize   uint64
	ReceivedBody     uint64
	ActiveBodyFrames int
	MemoryBytes      int64
}

// Parser is a streaming AMQP 0-9-1 frame parser. It owns one global byte
// buffer for the frame currently crossing chunk boundaries and independent
// per-channel content reassembly state. A protocol error on one channel is
// recorded on that channel and does not stop later frames on other channels.
type Parser struct {
	config       Config
	buffer       []byte
	bufferStart  int64
	fedBytes     int64
	finished     bool
	channels     map[uint16]*ChannelState
	channelOrder []uint16
	errors       []*ParseError
}

func NewParser(options ...Option) *Parser {
	parser := &Parser{
		channels: make(map[uint16]*ChannelState),
	}
	for _, option := range options {
		option(&parser.config)
	}
	return parser
}

// Feed consumes one arbitrary network chunk and returns complete-frame events.
// Event body slices are copied and remain valid after the next Feed call.
func (p *Parser) Feed(chunk []byte) []Event {
	events := make([]Event, 0)
	p.process(chunk, HandlerFunc(func(event Event) {
		events = append(events, cloneEvent(event))
	}))
	return events
}

// FeedTo delivers events synchronously to handler. Body slices reference the
// parser buffer and are valid only for the duration of the HandleEvent call;
// high-throughput sinks should count or copy them immediately.
func (p *Parser) FeedTo(chunk []byte, handler Handler) {
	if handler == nil {
		handler = HandlerFunc(func(Event) {})
	}
	p.process(chunk, handler)
}

func (p *Parser) process(chunk []byte, handler Handler) {
	p.fedBytes += int64(len(chunk))
	p.buffer = append(p.buffer, chunk...)

	pos := 0
	for pos < len(p.buffer) {
		if len(p.buffer)-pos < FrameHeaderSize {
			break
		}
		header := readWireHeader(p.buffer[pos:])
		frameStart := p.bufferStart + int64(pos)
		frameLength := FrameHeaderSize + int(header.Size) + 1
		if len(p.buffer)-pos < frameLength {
			break
		}

		payloadStart := frameStart + FrameHeaderSize
		markerOffset := frameStart + FrameHeaderSize + int64(header.Size)
		endOffset := markerOffset + 1
		markerIndex := pos + FrameHeaderSize + int(header.Size)
		marker := p.buffer[markerIndex]

		if marker != FrameEnd {
			err := &ParseError{
				Code:       ErrBadFrameEnd,
				Message:    fmt.Sprintf("expected frame-end 0x%02X, found 0x%02X", FrameEnd, marker),
				Offset:     markerOffset,
				FrameStart: frameStart,
				Channel:    header.Channel,
				Field:      "frame_end",
				Expected:   fmt.Sprintf("0x%02X", FrameEnd),
				Actual:     fmt.Sprintf("0x%02X", marker),
			}
			channel := p.channel(header.Channel)
			channel.Frames++
			p.recordError(channel, err)
			handler.HandleEvent(Event{
				Type:      EventError,
				Offset:    err.Offset,
				EndOffset: endOffset,
				Channel:   header.Channel,
				FrameType: header.Type,
				Error:     err,
			})
			pos += frameLength
			continue
		}

		payload := p.buffer[pos+FrameHeaderSize : pos+FrameHeaderSize+int(header.Size)]
		p.dispatchValidFrame(handler, header, payload, frameStart, payloadStart, endOffset)
		pos += frameLength
	}

	if pos > 0 {
		remaining := append([]byte(nil), p.buffer[pos:]...)
		p.buffer = remaining
		p.bufferStart += int64(pos)
	}
}

func (p *Parser) dispatchValidFrame(
	handler Handler,
	header wireHeader,
	payload []byte,
	frameStart int64,
	payloadStart int64,
	endOffset int64,
) {
	channel := p.channel(header.Channel)
	channel.Frames++

	if p.config.MaxFramePayload != 0 && header.Size > p.config.MaxFramePayload {
		err := &ParseError{
			Code:       ErrFrameLimit,
			Message:    fmt.Sprintf("frame payload %d exceeds configured limit %d", header.Size, p.config.MaxFramePayload),
			Offset:     frameStart + 3,
			FrameStart: frameStart,
			Channel:    header.Channel,
			Field:      "size",
			Expected:   fmt.Sprintf("<=%d", p.config.MaxFramePayload),
			Actual:     fmt.Sprintf("%d", header.Size),
		}
		p.recordError(channel, err)
		handler.HandleEvent(Event{
			Type:      EventError,
			Offset:    err.Offset,
			EndOffset: endOffset,
			Channel:   header.Channel,
			FrameType: header.Type,
			Error:     err,
		})
		return
	}

	switch header.Type {
	case FrameMethod:
		method, err := decodeMethod(payload, payloadStart)
		if err != nil {
			parseErr := asParseError(err)
			parseErr.Channel = header.Channel
			parseErr.FrameStart = frameStart
			p.recordError(channel, parseErr)
			handler.HandleEvent(Event{
				Type:      EventError,
				Offset:    parseErr.Offset,
				EndOffset: endOffset,
				Channel:   header.Channel,
				FrameType: header.Type,
				Error:     parseErr,
			})
			return
		}
		channel.Methods++
		handler.HandleEvent(Event{
			Type:      EventMethod,
			Offset:    frameStart,
			EndOffset: endOffset,
			Channel:   header.Channel,
			FrameType: header.Type,
			Method:    method,
		})

	case FrameContentHeader:
		contentHeader, err := decodeContentHeader(payload, payloadStart)
		if err != nil {
			parseErr := asParseError(err)
			parseErr.Channel = header.Channel
			parseErr.FrameStart = frameStart
			p.recordError(channel, parseErr)
			handler.HandleEvent(Event{
				Type:      EventError,
				Offset:    parseErr.Offset,
				EndOffset: endOffset,
				Channel:   header.Channel,
				FrameType: header.Type,
				Error:     parseErr,
			})
			return
		}
		channel.ContentHeaders++
		if channel.Content != nil {
			sequenceErr := &ParseError{
				Code:       ErrProtocolSequence,
				Message:    "new content header arrived before previous content body reached declared length",
				Offset:     frameStart,
				FrameStart: frameStart,
				Channel:    header.Channel,
				Field:      "content_header",
			}
			p.recordError(channel, sequenceErr)
			handler.HandleEvent(Event{
				Type:      EventError,
				Offset:    sequenceErr.Offset,
				EndOffset: endOffset,
				Channel:   header.Channel,
				FrameType: header.Type,
				Error:     sequenceErr,
			})
		}
		channel.Content = &ContentState{
			Header:       contentHeader,
			BodySize:     contentHeader.BodySize,
			HeaderOffset: frameStart,
		}
		handler.HandleEvent(Event{
			Type:          EventContentHeader,
			Offset:        frameStart,
			EndOffset:     endOffset,
			Channel:       header.Channel,
			FrameType:     header.Type,
			ContentHeader: contentHeader,
		})
		if contentHeader.BodySize == 0 {
			channel.Messages++
			completion := &MessageCompletion{
				Channel:      header.Channel,
				ClassID:      contentHeader.ClassID,
				BodySize:     0,
				HeaderOffset: frameStart,
				Offset:       frameStart,
				EndOffset:    endOffset,
			}
			channel.Content = nil
			handler.HandleEvent(Event{
				Type:      EventMessageComplete,
				Offset:    frameStart,
				EndOffset: endOffset,
				Channel:   header.Channel,
				FrameType: header.Type,
				Message:   completion,
			})
		}

	case FrameBody:
		if channel.Content == nil {
			err := &ParseError{
				Code:       ErrMissingContent,
				Message:    "body frame has no preceding content header for this channel",
				Offset:     frameStart,
				FrameStart: frameStart,
				Channel:    header.Channel,
				Field:      "frame_type",
			}
			p.recordError(channel, err)
			handler.HandleEvent(Event{
				Type:      EventError,
				Offset:    err.Offset,
				EndOffset: endOffset,
				Channel:   header.Channel,
				FrameType: header.Type,
				Error:     err,
			})
			return
		}
		content := channel.Content
		payloadLength := uint64(len(payload))
		if content.Received+payloadLength > content.BodySize {
			markerOffset := frameStart + FrameHeaderSize + int64(header.Size)
			err := &ParseError{
				Code: ErrBodyLengthMismatch,
				Message: fmt.Sprintf(
					"content header declares %d body bytes; this frame would bring received total to %d",
					content.BodySize, content.Received+payloadLength,
				),
				Offset:     markerOffset,
				FrameStart: content.HeaderOffset,
				Channel:    header.Channel,
				Field:      "body_size",
				Expected:   fmt.Sprintf("<= %d", content.BodySize-content.Received),
				Actual:     fmt.Sprintf("%d", payloadLength),
			}
			handler.HandleEvent(Event{
				Type:      EventBody,
				Offset:    frameStart,
				EndOffset: endOffset,
				Channel:   header.Channel,
				FrameType: header.Type,
				Body:      payload,
			})
			p.recordError(channel, err)
			handler.HandleEvent(Event{
				Type:      EventError,
				Offset:    err.Offset,
				EndOffset: endOffset,
				Channel:   header.Channel,
				FrameType: header.Type,
				Error:     err,
			})
			channel.Content = nil
			return
		}

		content.Received += payloadLength
		content.BodyFrames++
		channel.BodyFrames++
		channel.BodyBytes += payloadLength
		handler.HandleEvent(Event{
			Type:      EventBody,
			Offset:    frameStart,
			EndOffset: endOffset,
			Channel:   header.Channel,
			FrameType: header.Type,
			Body:      payload,
		})
		if content.Received == content.BodySize {
			channel.Messages++
			completion := &MessageCompletion{
				Channel:      header.Channel,
				ClassID:      content.Header.ClassID,
				BodySize:     content.BodySize,
				BodyFrames:   content.BodyFrames,
				HeaderOffset: content.HeaderOffset,
				Offset:       content.HeaderOffset,
				EndOffset:    endOffset,
			}
			channel.Content = nil
			handler.HandleEvent(Event{
				Type:      EventMessageComplete,
				Offset:    completion.Offset,
				EndOffset: endOffset,
				Channel:   header.Channel,
				FrameType: header.Type,
				Message:   completion,
			})
		}

	case FrameHeartbeat:
		if header.Channel != 0 || header.Size != 0 {
			err := &ParseError{
				Code:       ErrInvalidHeartbeat,
				Message:    "heartbeat frame must use channel 0 and an empty payload",
				Offset:     frameStart,
				FrameStart: frameStart,
				Channel:    header.Channel,
				Field:      "heartbeat",
				Expected:   "channel=0,size=0",
				Actual:     fmt.Sprintf("channel=%d,size=%d", header.Channel, header.Size),
			}
			p.recordError(channel, err)
			handler.HandleEvent(Event{
				Type:      EventError,
				Offset:    err.Offset,
				EndOffset: endOffset,
				Channel:   header.Channel,
				FrameType: header.Type,
				Error:     err,
			})
			return
		}
		channel.Heartbeats++
		handler.HandleEvent(Event{
			Type:      EventHeartbeat,
			Offset:    frameStart,
			EndOffset: endOffset,
			Channel:   0,
			FrameType: header.Type,
			Heartbeat: &Heartbeat{Channel: 0, Offset: frameStart},
		})

	default:
		err := &ParseError{
			Code:       ErrUnknownFrameType,
			Message:    fmt.Sprintf("unsupported AMQP frame type %d", uint8(header.Type)),
			Offset:     frameStart,
			FrameStart: frameStart,
			Channel:    header.Channel,
			Field:      "frame_type",
			Expected:   "1, 2, 3 or 4",
			Actual:     fmt.Sprintf("%d", uint8(header.Type)),
		}
		p.recordError(channel, err)
		handler.HandleEvent(Event{
			Type:      EventError,
			Offset:    err.Offset,
			EndOffset: endOffset,
			Channel:   header.Channel,
			FrameType: header.Type,
			Error:     err,
		})
	}
}

// Finish reports a truncated trailing frame. A nil result means every byte
// belonged to complete frames.
func (p *Parser) Finish() error {
	if p.finished {
		return nil
	}
	p.finished = true
	if len(p.buffer) == 0 {
		return nil
	}
	offset := p.bufferStart + int64(len(p.buffer))
	channelID := uint16(0)
	if len(p.buffer) >= 3 {
		channelID = binary.BigEndian.Uint16(p.buffer[1:3])
	}
	err := &ParseError{
		Code:       ErrTruncated,
		Message:    fmt.Sprintf("stream ended with %d unparsed byte(s) before a complete frame", len(p.buffer)),
		Offset:     offset,
		FrameStart: p.bufferStart,
		Channel:    channelID,
		Field:      "frame",
	}
	channel := p.channel(channelID)
	p.recordError(channel, err)
	return err
}

func (p *Parser) channel(id uint16) *ChannelState {
	channel := p.channels[id]
	if channel == nil {
		channel = &ChannelState{ID: id}
		p.channels[id] = channel
		p.channelOrder = append(p.channelOrder, id)
	}
	return channel
}

func (p *Parser) recordError(channel *ChannelState, err *ParseError) {
	p.errors = append(p.errors, err)
	channel.Errors = append(channel.Errors, err)
	if !channel.Failed {
		channel.Failed = true
		channel.FirstError = err
	}
}

func (p *Parser) Errors() []*ParseError {
	return append([]*ParseError(nil), p.errors...)
}

func (p *Parser) ChannelStats(id uint16) (ChannelStats, bool) {
	channel, ok := p.channels[id]
	if !ok {
		return ChannelStats{}, false
	}
	stats := ChannelStats{
		ID:             channel.ID,
		Frames:         channel.Frames,
		Methods:        channel.Methods,
		ContentHeaders: channel.ContentHeaders,
		BodyFrames:     channel.BodyFrames,
		Heartbeats:     channel.Heartbeats,
		Messages:       channel.Messages,
		BodyBytes:      channel.BodyBytes,
		Failed:         channel.Failed,
		FirstError:     channel.FirstError,
		MemoryBytes:    p.channelMemoryBytes(id, channel),
	}
	if channel.Content != nil {
		stats.ActiveBodySize = channel.Content.BodySize
		stats.ReceivedBody = channel.Content.Received
		stats.ActiveBodyFrames = channel.Content.BodyFrames
	}
	return stats, true
}

func (p *Parser) ChannelMemoryBytes(id uint16) int64 {
	channel, ok := p.channels[id]
	if !ok {
		return 0
	}
	return p.channelMemoryBytes(id, channel)
}

func (p *Parser) MaxChannelMemoryBytes() int64 {
	var maximum int64
	for _, id := range p.channelOrder {
		if size := p.channelMemoryBytes(id, p.channels[id]); size > maximum {
			maximum = size
		}
	}
	return maximum
}

func (p *Parser) channelMemoryBytes(id uint16, channel *ChannelState) int64 {
	size := channel.memoryBytes()
	// After Feed returns, the global buffer contains at most one incomplete
	// frame. Charge that pending frame to its declared channel so the channel
	// budget includes the one-frame wait explicitly allowed by the contract.
	if len(p.buffer) >= 3 && binary.BigEndian.Uint16(p.buffer[1:3]) == id {
		size += int64(len(p.buffer))
	}
	return size
}

func (p *Parser) ParserMemoryBytes() int64 {
	total := int64(cap(p.buffer))
	for _, id := range p.channelOrder {
		total += p.channelMemoryBytes(id, p.channels[id])
	}
	return total
}

func (c *ChannelState) memoryBytes() int64 {
	size := int64(192) // fixed channel state, map metadata excluded
	size += int64(len(c.Errors)) * 64
	if c.FirstError != nil {
		size += 128 + int64(len(c.FirstError.Message)) + int64(len(c.FirstError.Field))
	}
	if c.Content != nil {
		size += 64
		if c.Content.Header != nil {
			size += contentHeaderBytes(c.Content.Header)
		}
	}
	return size
}

func contentHeaderBytes(header *ContentHeader) int64 {
	properties := &header.Properties
	size := int64(len(properties.ContentType) + len(properties.ContentEncoding))
	size += int64(len(properties.CorrelationID) + len(properties.ReplyTo))
	size += int64(len(properties.Expiration) + len(properties.MessageID))
	size += int64(len(properties.Type) + len(properties.UserID))
	size += int64(len(properties.AppID) + len(properties.ClusterID))
	if properties.Headers != nil {
		size += tableBytes(properties.Headers)
	}
	return size
}

func tableBytes(table *Table) int64 {
	var size int64
	for _, field := range table.Entries {
		size += int64(len(field.Name)) + valueBytes(field.Value)
	}
	return size
}

func valueBytes(value Value) int64 {
	switch value.Type {
	case ValueShortString, ValueLongString:
		return int64(len(value.String))
	case ValueTable:
		return tableBytes(value.Table)
	case ValueArray:
		var size int64
		for _, item := range value.Array {
			size += valueBytes(item)
		}
		return size
	default:
		return 0
	}
}

func cloneEvent(event Event) Event {
	if event.Body != nil {
		body := make([]byte, len(event.Body))
		copy(body, event.Body)
		event.Body = body
	}
	return event
}
