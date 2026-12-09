package main

import (
	"encoding/base64"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"time"

	"mimeflow"
)

func main() {
	if len(os.Args) < 2 {
		usage()
		os.Exit(2)
	}
	var err error
	switch os.Args[1] {
	case "decode":
		err = runDecode(os.Args[2:])
	case "events":
		err = runEvents(os.Args[2:])
	case "bench":
		err = runBench(os.Args[2:])
	case "-h", "--help", "help":
		usage()
	default:
		fmt.Fprintf(os.Stderr, "mimeflow: unknown command %q\n", os.Args[1])
		usage()
		os.Exit(2)
	}
	if err != nil {
		fmt.Fprintf(os.Stderr, "mimeflow: %v\n", err)
		os.Exit(1)
	}
}

func usage() {
	fmt.Fprintln(os.Stderr, `Usage:
  mimeflow decode [--input FILE|-] [--out DIR] [--boundary auto|mbox|header]
  mimeflow events [--input FILE|-] [--boundary auto|mbox|header]
  mimeflow bench [--bytes 268435456] [--encoding base64|quoted-printable]`)
}

func boundaryMode(value string) mimeflow.BoundaryMode {
	switch strings.ToLower(value) {
	case "mbox":
		return mimeflow.BoundaryMBox
	case "header":
		return mimeflow.BoundaryHeader
	default:
		return mimeflow.BoundaryAuto
	}
}

func openInput(path string) (io.ReadCloser, error) {
	if path == "" || path == "-" {
		return io.NopCloser(os.Stdin), nil
	}
	return os.Open(path)
}

func runDecode(args []string) error {
	flags := flag.NewFlagSet("decode", flag.ContinueOnError)
	input := flags.String("input", "-", "input file; - means stdin")
	outDir := flags.String("out", "mimeflow-out", "directory for message headers and decoded bodies")
	boundary := flags.String("boundary", "auto", "boundary mode: auto, mbox, header")
	if err := flags.Parse(args); err != nil {
		return err
	}

	reader, err := openInput(*input)
	if err != nil {
		return err
	}
	defer reader.Close()
	if err := os.MkdirAll(*outDir, 0o755); err != nil {
		return err
	}

	var bodyFile *os.File
	closeBody := func() error {
		if bodyFile != nil {
			err := bodyFile.Close()
			bodyFile = nil
			return err
		}
		return nil
	}

	err = mimeflow.RunReader(reader, func(event mimeflow.Event) {
		switch event.Kind {
		case mimeflow.EventHeadersEnd:
			if err := closeBody(); err != nil {
				panic(err)
			}
			meta := map[string]any{
				"message":                   event.Message,
				"headers_end_offset":        event.Offset,
				"content_transfer_encoding": event.Encoding,
				"headers":                   event.Headers,
			}
			name := filepath.Join(*outDir, fmt.Sprintf("message-%03d.headers.json", event.Message))
			data, marshalErr := json.MarshalIndent(meta, "", "  ")
			if marshalErr != nil {
				panic(marshalErr)
			}
			if writeErr := os.WriteFile(name, append(data, '\n'), 0o644); writeErr != nil {
				panic(writeErr)
			}
		case mimeflow.EventBody:
			if bodyFile == nil {
				name := filepath.Join(*outDir, fmt.Sprintf("message-%03d.body.bin", event.Message))
				file, createErr := os.Create(name)
				if createErr != nil {
					panic(createErr)
				}
				bodyFile = file
			}
			if _, writeErr := bodyFile.Write(event.Data); writeErr != nil {
				panic(writeErr)
			}
		case mimeflow.EventMessageEnd:
			if err := closeBody(); err != nil {
				panic(err)
			}
		}
	}, mimeflow.WithBoundary(boundaryMode(*boundary)))
	if err != nil {
		_ = closeBody()
		return err
	}
	return closeBody()
}

type jsonEvent struct {
	Kind       string            `json:"kind"`
	Message    int               `json:"message"`
	Offset     int64             `json:"offset,omitempty"`
	Header     *mimeflow.Header  `json:"header,omitempty"`
	Headers    []mimeflow.Header `json:"headers,omitempty"`
	Encoding   string            `json:"encoding,omitempty"`
	DataBase64 string            `json:"data_base64,omitempty"`
}

func eventKindName(kind mimeflow.EventKind) string {
	switch kind {
	case mimeflow.EventMessageStart:
		return "message_start"
	case mimeflow.EventHeader:
		return "header"
	case mimeflow.EventHeadersEnd:
		return "headers_end"
	case mimeflow.EventBody:
		return "body"
	case mimeflow.EventMessageEnd:
		return "message_end"
	default:
		return "unknown"
	}
}

func runEvents(args []string) error {
	flags := flag.NewFlagSet("events", flag.ContinueOnError)
	input := flags.String("input", "-", "input file; - means stdin")
	boundary := flags.String("boundary", "auto", "boundary mode: auto, mbox, header")
	if err := flags.Parse(args); err != nil {
		return err
	}
	reader, err := openInput(*input)
	if err != nil {
		return err
	}
	defer reader.Close()
	encoder := json.NewEncoder(os.Stdout)
	return mimeflow.RunReader(reader, func(event mimeflow.Event) {
		out := jsonEvent{
			Kind:     eventKindName(event.Kind),
			Message:  event.Message,
			Offset:   event.Offset,
			Encoding: event.Encoding,
			Headers:  event.Headers,
		}
		if event.Kind == mimeflow.EventHeader {
			header := event.Header
			out.Header = &header
		}
		if len(event.Data) > 0 {
			out.DataBase64 = base64.StdEncoding.EncodeToString(event.Data)
		}
		if err := encoder.Encode(out); err != nil {
			panic(err)
		}
	}, mimeflow.WithBoundary(boundaryMode(*boundary)))
}

func runBench(args []string) error {
	flags := flag.NewFlagSet("bench", flag.ContinueOnError)
	size := flags.Int64("bytes", 256<<20, "approximate encoded input bytes")
	encoding := flags.String("encoding", "base64", "base64 or quoted-printable")
	if err := flags.Parse(args); err != nil {
		return err
	}

	stream := generateBenchStream(*size, *encoding)
	engine := mimeflow.NewEngine()
	chunks := splitBenchChunks(stream, 64<<10)
	started := time.Now()
	for _, chunk := range chunks {
		if err := engine.Feed(chunk, func(mimeflow.Event) {}); err != nil {
			return err
		}
	}
	if err := engine.Finish(func(mimeflow.Event) {}); err != nil {
		return err
	}
	elapsed := time.Since(started).Seconds()
	mbps := float64(len(stream)) / elapsed / (1 << 20)
	fmt.Printf("encoding=%s bytes=%d elapsed=%.3fs throughput=%.1f MiB/s (%.1f MB/s decimal)\n",
		*encoding, len(stream), elapsed, mbps, float64(len(stream))/elapsed/1e6)
	return nil
}

func generateBenchStream(size int64, encoding string) []byte {
	var builder strings.Builder
	builder.WriteString("From: bench@example.com\r\n")
	builder.WriteString("Subject: throughput\r\n")
	builder.WriteString("Content-Transfer-Encoding: ")
	builder.WriteString(encodingForBench(encoding))
	builder.WriteString("\r\n\r\n")

	line := benchLine(encoding)
	for builder.Len() < int(size) {
		builder.WriteString(line)
	}
	stream := builder.String()
	if last := strings.LastIndex(stream, "\r\n"); last >= 0 {
		stream = stream[:last+2]
	}
	return []byte(stream)
}

func encodingForBench(encoding string) string {
	switch encoding {
	case "base64":
		return "base64"
	case "quoted-printable", "qp":
		return "quoted-printable"
	default:
		return "base64"
	}
}

func benchLine(encoding string) string {
	switch encoding {
	case "quoted-printable", "qp":
		return "The quick brown fox=20jumps over the lazy dog=2E\r\n"
	default:
		const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
		var line strings.Builder
		for line.Len() < 76 {
			line.WriteByte(alphabet[line.Len()%len(alphabet)])
		}
		line.WriteString("\r\n")
		return line.String()
	}
}

func splitBenchChunks(data []byte, size int) [][]byte {
	var chunks [][]byte
	for start := 0; start < len(data); start += size {
		end := start + size
		if end > len(data) {
			end = len(data)
		}
		chunks = append(chunks, data[start:end])
	}
	return chunks
}
