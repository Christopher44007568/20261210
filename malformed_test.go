package jclass_test

import (
	"math/rand"
	"testing"

	jclass "github.com/jclassstream/jclass"
	"github.com/jclassstream/jclass/classgen"
)

func TestTruncationOffsetsAreChunkIndependent(t *testing.T) {
	data := classgen.Rich()
	cuts := []int{0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 15, 20, 50, 100, 500, 1000, 1500, 2000, 2500, len(data) - 1}
	for _, cut := range cuts {
		prefix := data[:cut]
		report, err := jclass.ParseBytes(prefix)
		if err == nil {
			t.Fatalf("cut %d: expected truncation error, report=%+v", cut, report)
		}
		pe, ok := jclass.AsParseError(err)
		if !ok {
			t.Fatalf("cut %d: non-ParseError %T %v", cut, err, err)
		}
		if pe.Offset != int64(cut) {
			t.Fatalf("cut %d: offset=%d want %d code=%s", cut, pe.Offset, cut, pe.Code)
		}
		if pe.Code != jclass.ErrTruncated && pe.Code != jclass.ErrBadMagic {
			t.Fatalf("cut %d: code=%s message=%s", cut, pe.Code, pe.Message)
		}

		chunkReport, chunkErr := jclass.ParseReader(&chunkReader{data: prefix, max: 1})
		if chunkErr == nil {
			t.Fatalf("byte-chunk cut %d: expected error", cut)
		}
		chunkPE, ok := jclass.AsParseError(chunkErr)
		if !ok || chunkPE.Code != pe.Code || chunkPE.Offset != pe.Offset {
			t.Fatalf("cut %d chunk error=%v pe=%+v whole=%+v report=%+v", cut, chunkErr, chunkPE, pe, chunkReport)
		}
	}
}

func TestBadMagicAndInvalidReferenceOffsets(t *testing.T) {
	data := classgen.Rich()
	badMagic := append([]byte(nil), data...)
	badMagic[0] = 0x00
	_, err := jclass.ParseBytes(badMagic)
	pe := mustParseError(t, err)
	if pe.Code != jclass.ErrBadMagic || pe.Offset != 0 {
		t.Fatalf("bad magic error=%+v", pe)
	}

	badTag := append([]byte(nil), data...)
	badTag[10] = 0x7F
	_, err = jclass.ParseBytes(badTag)
	pe = mustParseError(t, err)
	if pe.Code != jclass.ErrBadConstantTag || pe.Offset != 10 {
		t.Fatalf("bad CP tag error=%+v", pe)
	}

	valid, validErr := jclass.ParseBytes(data)
	requireParseOK(t, valid, validErr)
	badRef := append([]byte(nil), data...)
	offset := valid.ThisClassOffset
	badRef[offset] = 0xEA
	badRef[offset+1] = 0x60
	_, err = jclass.ParseBytes(badRef)
	pe = mustParseError(t, err)
	if pe.Code != jclass.ErrBadConstantIndex || pe.Offset != offset {
		t.Fatalf("bad reference error=%+v want offset %d", pe, offset)
	}
}

func TestRandomMutationsNeverPanicAndStayBounded(t *testing.T) {
	base := classgen.Rich()
	rng := rand.New(rand.NewSource(99173))
	for seed := 0; seed < 250; seed++ {
		mutated := append([]byte(nil), base...)
		mutations := 1 + rng.Intn(8)
		for i := 0; i < mutations; i++ {
			position := rng.Intn(len(mutated))
			switch rng.Intn(3) {
			case 0:
				mutated[position] = byte(rng.Intn(256))
			case 1:
				mutated[position] = 0
			case 2:
				mutated[position] = 0xFF
			}
		}
		if seed%3 == 0 && len(mutated) > 64 {
			mutated = mutated[:len(mutated)-rng.Intn(80)]
		}
		report, err := jclass.ParseBytes(mutated)
		if err != nil {
			if _, ok := jclass.AsParseError(err); !ok {
				t.Fatalf("seed %d: unexpected error type %T: %v", seed, err, err)
			}
		}
		if report != nil && report.Error != nil && report.Error.Offset < 0 {
			t.Fatalf("seed %d: negative offset", seed)
		}
	}
}

func mustParseError(t *testing.T, err error) *jclass.ParseError {
	t.Helper()
	if err == nil {
		t.Fatal("expected error")
	}
	pe, ok := jclass.AsParseError(err)
	if !ok {
		t.Fatalf("expected ParseError, got %T: %v", err, err)
	}
	return pe
}
