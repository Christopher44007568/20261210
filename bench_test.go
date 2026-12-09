package thriftcompact

import "testing"

func BenchmarkRichEventStream(b *testing.B) {
	stream, _ := BuildRepeatedStream(16 << 20)
	schema := RichSchema()
	block := 64 << 10
	b.SetBytes(int64(len(stream)))
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		parser := NewParser(Config{Schema: schema})
		counter := &CountHandler{}
		for off := 0; off < len(stream); off += block {
			end := off + block
			if end > len(stream) {
				end = len(stream)
			}
			if err := parser.FeedTo(stream[off:end], counter); err != nil {
				b.Fatal(err)
			}
		}
		if err := parser.Finish(); err != nil {
			b.Fatal(err)
		}
	}
}

func BenchmarkBulkThroughput(b *testing.B) {
	stream, _ := BuildBulkStream(64 << 20)
	block := 32 << 10
	b.SetBytes(int64(len(stream)))
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		parser := NewParser(Config{})
		counter := &CountHandler{}
		for off := 0; off < len(stream); off += block {
			end := off + block
			if end > len(stream) {
				end = len(stream)
			}
			if err := parser.FeedTo(stream[off:end], counter); err != nil {
				b.Fatal(err)
			}
		}
		if err := parser.Finish(); err != nil {
			b.Fatal(err)
		}
	}
}
