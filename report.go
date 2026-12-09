package mimeflow

import "io"

// CollectReport feeds all chunks through one Engine and returns the collected
// messages. Body bytes are copied, so the returned Report is independent of
// Engine reuse and callback buffers.
func CollectReport(chunks [][]byte, opts ...Option) (*Report, error) {
	engine := NewEngine(opts...)
	report := &Report{}
	var current *Message

	emit := func(event Event) {
		switch event.Kind {
		case EventMessageStart:
			report.Messages = append(report.Messages, Message{Index: event.Message, StartOffset: event.Offset})
			current = &report.Messages[len(report.Messages)-1]
		case EventHeader:
			if current != nil {
				current.Headers = append(current.Headers, event.Header)
			}
		case EventHeadersEnd:
			if current != nil {
				current.HeadersEndOffset = event.Offset
				current.Encoding = event.Encoding
				current.Headers = append([]Header(nil), event.Headers...)
			}
		case EventBody:
			if current != nil {
				current.Body = append(current.Body, event.Data...)
			}
		case EventMessageEnd:
			if current != nil {
				current.EndOffset = event.Offset
			}
		}
	}

	for _, chunk := range chunks {
		if err := engine.Feed(chunk, emit); err != nil {
			return report, err
		}
	}
	if err := engine.Finish(emit); err != nil {
		return report, err
	}
	return report, nil
}

// DecodeBytes is the one-shot convenience wrapper.
func DecodeBytes(data []byte, opts ...Option) (*Report, error) {
	return CollectReport([][]byte{data}, opts...)
}

// RunReader reads from r in fixed 64 KiB chunks and drives emit. The read
// buffer is the only large reusable allocation on the input path.
func RunReader(r io.Reader, emit EventFunc, opts ...Option) error {
	engine := NewEngine(opts...)
	buffer := make([]byte, 64<<10)
	for {
		n, readErr := r.Read(buffer)
		if n > 0 {
			if err := engine.Feed(buffer[:n], emit); err != nil {
				return err
			}
		}
		if readErr == io.EOF {
			break
		}
		if readErr != nil {
			return readErr
		}
	}
	return engine.Finish(emit)
}
