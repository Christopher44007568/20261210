package mysqlproto

import "testing"

// BenchmarkParseThroughput measures end-to-end parsing of the deterministic
// 8-column result set (framing + sequence + column decode + row decode +
// order-sensitive digest).
func BenchmarkParseThroughput(b *testing.B) {
	const rows = 200000
	data := BuildThroughputStream(rows)
	b.SetBytes(int64(len(data)))
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		d := NewDigestHandler()
		p := NewParser(Config{Handler: d, InitialPhase: PhaseCommandResponse})
		if err := p.Feed(data); err != nil {
			b.Fatal(err)
		}
		if err := p.Finish(); err != nil {
			b.Fatal(err)
		}
		if d.Rows != rows {
			b.Fatalf("rows = %d", d.Rows)
		}
		_ = d.Sum()
	}
}

// BenchmarkParseChunked64K measures the push API with realistic 64 KiB chunks.
func BenchmarkParseChunked64K(b *testing.B) {
	const rows = 200000
	data := BuildThroughputStream(rows)
	const block = 64 * 1024
	b.SetBytes(int64(len(data)))
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		d := NewDigestHandler()
		p := NewParser(Config{Handler: d, InitialPhase: PhaseCommandResponse})
		for off := 0; off < len(data); off += block {
			end := off + block
			if end > len(data) {
				end = len(data)
			}
			if err := p.Feed(data[off:end]); err != nil {
				b.Fatal(err)
			}
		}
		if err := p.Finish(); err != nil {
			b.Fatal(err)
		}
		_ = d.Sum()
	}
}
