package mimeflow

import (
	"strings"
	"testing"
)

func benchBase64Stream(size int) []byte {
	const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
	var line strings.Builder
	for line.Len() < 76 {
		line.WriteByte(alphabet[line.Len()%len(alphabet)])
	}
	line.WriteString("\r\n")

	var stream strings.Builder
	stream.WriteString("From: bench@example.com\r\n")
	stream.WriteString("Subject: throughput\r\n")
	stream.WriteString("Content-Transfer-Encoding: base64\r\n\r\n")
	for stream.Len() < size {
		stream.WriteString(line.String())
	}
	result := stream.String()
	if last := strings.LastIndex(result, "\r\n"); last >= 0 {
		result = result[:last+2]
	}
	return []byte(result)
}

func benchQPStream(size int) []byte {
	line := "The quick brown fox jumps over the lazy dog. =E4=B8=AD=E6=96=87\r\n"
	var stream strings.Builder
	stream.WriteString("From: bench@example.com\r\n")
	stream.WriteString("Subject: throughput\r\n")
	stream.WriteString("Content-Transfer-Encoding: quoted-printable\r\n\r\n")
	for stream.Len() < size {
		stream.WriteString(line)
	}
	result := stream.String()
	if last := strings.LastIndex(result, "\r\n"); last >= 0 {
		result = result[:last+2]
	}
	return []byte(result)
}

func splitTestChunks(data []byte, size int) [][]byte {
	var chunks [][]byte
	for start := 0; start < len(data); start += size {
		end := minInt(start+size, len(data))
		chunks = append(chunks, data[start:end])
	}
	return chunks
}

func runBenchEngine(b *testing.B, data []byte, chunkSize int) {
	b.Helper()
	chunks := splitTestChunks(data, chunkSize)
	noop := func(Event) {}
	b.SetBytes(int64(len(data)))
	b.ReportAllocs()
	b.ResetTimer()
	for iteration := 0; iteration < b.N; iteration++ {
		engine := NewEngine()
		for _, chunk := range chunks {
			if err := engine.Feed(chunk, noop); err != nil {
				b.Fatal(err)
			}
		}
		if err := engine.Finish(noop); err != nil {
			b.Fatal(err)
		}
	}
}

func BenchmarkBase6464KiBChunks(b *testing.B) {
	runBenchEngine(b, benchBase64Stream(64<<20), 64<<10)
}

func BenchmarkQuotedPrintable64KiBChunks(b *testing.B) {
	runBenchEngine(b, benchQPStream(64<<20), 64<<10)
}

func BenchmarkBase64OneByteChunks1MiB(b *testing.B) {
	runBenchEngine(b, benchBase64Stream(1<<20), 1)
}
