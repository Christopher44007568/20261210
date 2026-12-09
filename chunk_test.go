package jclass_test

import (
	"io"
	"math/rand"
	"testing"

	jclass "github.com/jclassstream/jclass"
	"github.com/jclassstream/jclass/classgen"
)

func TestChunkingDoesNotChangeCanonicalReport(t *testing.T) {
	data := classgen.Rich()
	whole, wholeErr := jclass.ParseBytes(data)
	requireParseOK(t, whole, wholeErr)
	want := canonicalReport(t, whole)

	sizes := []int{1, 2, 3, 4, 5, 7, 8, 13, 16, 31, 64, 257, 4096, 65536}
	for _, size := range sizes {
		report, err := jclass.ParseReader(&chunkReader{data: data, max: size})
		requireParseOK(t, report, err)
		if got := canonicalReport(t, report); got != want {
			t.Fatalf("chunk size %d changed canonical report", size)
		}
	}

	rng := rand.New(rand.NewSource(0x51A7))
	for seed := 0; seed < 40; seed++ {
		maxSize := 1 + rng.Intn(257)
		reader := &randomChunkReader{data: data, rng: rand.New(rand.NewSource(int64(seed))), max: maxSize}
		report, err := jclass.ParseReader(reader)
		requireParseOK(t, report, err)
		if got := canonicalReport(t, report); got != want {
			t.Fatalf("random chunk seed %d max %d changed report", seed, maxSize)
		}
	}
}

type randomChunkReader struct {
	data []byte
	pos  int
	rng  *rand.Rand
	max  int
}

func (r *randomChunkReader) Read(p []byte) (int, error) {
	if r.pos >= len(r.data) {
		return 0, io.EOF
	}
	limit := 1 + r.rng.Intn(r.max)
	if limit > len(p) {
		limit = len(p)
	}
	remaining := len(r.data) - r.pos
	if limit > remaining {
		limit = remaining
	}
	copy(p[:limit], r.data[r.pos:r.pos+limit])
	r.pos += limit
	return limit, nil
}
