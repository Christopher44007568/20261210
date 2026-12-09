package thriftcompact

import (
	"fmt"
	"testing"
)

func TestRichMessageCanonicalTraceIsChunkInvariant(t *testing.T) {
	data := BuildRichMessage()
	schema := RichSchema()
	baseConfig := Config{Schema: schema}

	whole, err := RunCanonicalChunked(data, ChunkConfig{Mode: ChunkWhole, Parser: baseConfig})
	if err != nil {
		t.Fatalf("whole parse: %v", err)
	}
	want := whole.Canonical()

	modes := []struct {
		name string
		cfg  ChunkConfig
	}{
		{"byte", ChunkConfig{Mode: ChunkByte, Parser: baseConfig}},
		{"fixed-1", ChunkConfig{Mode: ChunkFixed, BlockSize: 1, Parser: baseConfig}},
		{"fixed-2", ChunkConfig{Mode: ChunkFixed, BlockSize: 2, Parser: baseConfig}},
		{"fixed-7", ChunkConfig{Mode: ChunkFixed, BlockSize: 7, Parser: baseConfig}},
		{"fixed-64", ChunkConfig{Mode: ChunkFixed, BlockSize: 64, Parser: baseConfig}},
		{"fixed-4096", ChunkConfig{Mode: ChunkFixed, BlockSize: 4096, Parser: baseConfig}},
	}
	for _, tc := range modes {
		t.Run(tc.name, func(t *testing.T) {
			rec, err := RunCanonicalChunked(data, tc.cfg)
			if err != nil {
				t.Fatalf("%s parse: %v", tc.name, err)
			}
			if got := rec.Canonical(); got != want {
				diff := firstCanonicalDiff(want, got)
				t.Fatalf("%s canonical trace mismatch:\n%s", tc.name, diff)
			}
		})
	}

	for seed := int64(1); seed <= 64; seed++ {
		for _, maxBlock := range []int{1, 2, 3, 5, 16, 64, 257} {
			name := fmt.Sprintf("random-seed%d-block%d", seed, maxBlock)
			t.Run(name, func(t *testing.T) {
				cfg := ChunkConfig{Mode: ChunkRandom, Seed: seed, MaxBlock: maxBlock, Parser: baseConfig}
				rec, err := RunCanonicalChunked(data, cfg)
				if err != nil {
					t.Fatalf("%s parse: %v", name, err)
				}
				if got := rec.Canonical(); got != want {
					t.Fatalf("%s canonical trace mismatch:\n%s", name, firstCanonicalDiff(want, got))
				}
			})
		}
	}
}

func TestBulkMessageChunkInvariance(t *testing.T) {
	data := BuildBulkMessage()
	whole, err := RunCanonicalChunked(data, ChunkConfig{Mode: ChunkWhole})
	if err != nil {
		t.Fatal(err)
	}
	want := whole.Canonical()
	for _, mode := range []ChunkMode{ChunkByte, ChunkFixed, ChunkRandom} {
		cfg := ChunkConfig{Mode: mode, BlockSize: 37, MaxBlock: 97, Seed: 20261210}
		rec, err := RunCanonicalChunked(data, cfg)
		if err != nil {
			t.Fatalf("mode=%d: %v", mode, err)
		}
		if rec.Canonical() != want {
			t.Fatalf("bulk trace mismatch mode=%d:\n%s", mode, firstCanonicalDiff(want, rec.Canonical()))
		}
	}
}

func firstCanonicalDiff(want, got string) string {
	wLines := splitLines(want)
	gLines := splitLines(got)
	limit := len(wLines)
	if len(gLines) < limit {
		limit = len(gLines)
	}
	for i := 0; i < limit; i++ {
		if wLines[i] != gLines[i] {
			return fmt.Sprintf("first line %d\nwant: %s\ngot:  %s", i, wLines[i], gLines[i])
		}
	}
	return fmt.Sprintf("lengths differ want=%d got=%d\nwant tail: %s\ngot tail: %s",
		len(wLines), len(gLines), tailLines(wLines, 3), tailLines(gLines, 3))
}

func splitLines(s string) []string {
	if s == "" {
		return nil
	}
	var lines []string
	start := 0
	for i := 0; i < len(s); i++ {
		if s[i] == '\n' {
			lines = append(lines, s[start:i])
			start = i + 1
		}
	}
	lines = append(lines, s[start:])
	return lines
}

func tailLines(lines []string, n int) string {
	if len(lines) <= n {
		return joinLines(lines)
	}
	return joinLines(lines[len(lines)-n:])
}

func joinLines(lines []string) string {
	out := ""
	for i, line := range lines {
		if i > 0 {
			out += "\n"
		}
		out += line
	}
	return out
}
