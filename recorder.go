package thriftcompact

import (
	"encoding/hex"
	"fmt"
	"math/rand"
	"strconv"
	"strings"
)

// CanonicalRecorder records one deterministic textual rendering of every event.
// It is the equivalence oracle for chunking strategies: the same bytes fed in
// whole, one-byte, fixed-block or random pieces must produce identical text.
type CanonicalRecorder struct {
	Lines []string
}

// NewCanonicalRecorder returns an empty recorder.
func NewCanonicalRecorder() *CanonicalRecorder { return &CanonicalRecorder{} }

// OnEvent implements Handler.
func (r *CanonicalRecorder) OnEvent(e *Event) {
	r.Lines = append(r.Lines, CanonicalEvent(e))
}

// Canonical returns the complete ordered event trace.
func (r *CanonicalRecorder) Canonical() string { return strings.Join(r.Lines, "\n") }

// CanonicalEvent renders one event without relying on Go pointer or map order.
func CanonicalEvent(e *Event) string {
	var b strings.Builder
	fmt.Fprintf(&b, "%06d %s off=%d end=%d depth=%d", e.Seq, e.Type, e.Offset, e.EndOffset, e.Depth)
	if e.FieldID != 0 || e.Type == EventFieldStart || e.Type == EventFieldEnd {
		fmt.Fprintf(&b, " field_id=%d", e.FieldID)
	}
	if e.Message.Name != "" || e.Type == EventMessageBegin || e.Type == EventMessageEnd {
		fmt.Fprintf(&b, " msg=%q type=%s(%d) seq=%d schema=%q",
			e.Message.Name, e.Message.Type, int(e.Message.Type), e.Message.SeqID, e.Message.SchemaRef)
	}
	if e.Field.Name != "" || e.Field.TypeName != "" || e.Type == EventFieldStart || e.Type == EventFieldEnd {
		fmt.Fprintf(&b, " field_name=%q field_type=%s known=%t type_ref=%q bool=%t",
			e.Field.Name, e.Field.WireType, e.Field.Known, e.Field.TypeName, e.Field.Bool)
	}
	if e.Container.WireType != WireStop || e.Type >= EventStructStart && e.Type <= EventMapEnd {
		c := e.Container
		fmt.Fprintf(&b, " container=%s count=%d", c.WireType, c.Count)
		if c.ElementType != WireStop {
			fmt.Fprintf(&b, " elem=%s", c.ElementType)
		}
		if c.KeyType != WireStop || c.ValueType != WireStop {
			fmt.Fprintf(&b, " key=%s value=%s", c.KeyType, c.ValueType)
		}
		if c.TypeName != "" {
			fmt.Fprintf(&b, " type_ref=%q", c.TypeName)
		}
		if c.KeyTypeName != "" || c.ValueTypeName != "" {
			fmt.Fprintf(&b, " key_ref=%q value_ref=%q", c.KeyTypeName, c.ValueTypeName)
		}
	}
	if e.Type == EventValue {
		fmt.Fprintf(&b, " role=%s index=%d value=", e.Role, e.Index)
		switch e.Value.Type {
		case WireBool:
			fmt.Fprintf(&b, "bool:%t", e.Value.Bool)
		case WireByte, WireI16, WireI32, WireI64:
			fmt.Fprintf(&b, "int:%d", e.Value.Int)
		case WireDouble:
			fmt.Fprintf(&b, "float:%s", strconv.FormatFloat(e.Value.Float, 'g', -1, 64))
		case WireBinary, WireUUID:
			fmt.Fprintf(&b, "bytes(%d):%s", len(e.Value.Bytes), hex.EncodeToString(e.Value.Bytes))
		default:
			fmt.Fprintf(&b, "unknown")
		}
	}
	if e.Err != nil {
		fmt.Fprintf(&b, " error=%s", e.Err.Code)
	}
	return b.String()
}

// ChunkMode selects a feeding strategy.
type ChunkMode int

const (
	ChunkWhole ChunkMode = iota
	ChunkByte
	ChunkFixed
	ChunkRandom
)

// ChunkConfig controls RunCanonicalChunked.
type ChunkConfig struct {
	Mode      ChunkMode
	Seed      int64
	BlockSize int
	MaxBlock  int
	Parser    Config
}

// RunCanonicalChunked parses data with a fresh parser and returns the canonical
// trace plus terminal error. Chunk boundaries are the only variable.
func RunCanonicalChunked(data []byte, cfg ChunkConfig) (*CanonicalRecorder, error) {
	rec := NewCanonicalRecorder()
	parserCfg := cfg.Parser
	parserCfg.Handler = rec
	p := NewParser(parserCfg)

	var err error
	feed := func(chunk []byte) {
		if err == nil {
			err = p.FeedTo(chunk, rec)
		}
	}

	switch cfg.Mode {
	case ChunkWhole:
		feed(data)
	case ChunkByte:
		for _, b := range data {
			feed([]byte{b})
		}
	case ChunkFixed:
		block := cfg.BlockSize
		if block <= 0 {
			block = 1
		}
		for off := 0; off < len(data); off += block {
			end := off + block
			if end > len(data) {
				end = len(data)
			}
			feed(data[off:end])
		}
	case ChunkRandom:
		maxBlock := cfg.MaxBlock
		if maxBlock <= 0 {
			maxBlock = 32
		}
		rng := rand.New(rand.NewSource(cfg.Seed))
		for off := 0; off < len(data); {
			n := 1 + rng.Intn(maxBlock)
			if n > len(data)-off {
				n = len(data) - off
			}
			feed(data[off : off+n])
			off += n
		}
	default:
		return nil, fmt.Errorf("unknown chunk mode %d", cfg.Mode)
	}
	if err == nil {
		err = p.Finish()
	}
	return rec, err
}
