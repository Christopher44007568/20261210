package thriftcompact

import "math"

// WireWriter is a small bounds-safe Compact encoder used by tests, workload
// generation and CLI fixtures. It is not part of the parser hot path.
type WireWriter struct {
	buf []byte
}

// NewWireWriter returns an empty encoder.
func NewWireWriter() *WireWriter { return &WireWriter{buf: make([]byte, 0, 4096)} }

// Bytes returns the encoded bytes.
func (w *WireWriter) Bytes() []byte { return w.buf }

// Reset clears the encoder while retaining capacity.
func (w *WireWriter) Reset() { w.buf = w.buf[:0] }

func (w *WireWriter) byte(b byte) { w.buf = append(w.buf, b) }

// UVarint appends an unsigned LEB128 varint.
func (w *WireWriter) UVarint(v uint64) {
	for v >= 0x80 {
		w.byte(byte(v) | 0x80)
		v >>= 7
	}
	w.byte(byte(v))
}

// ZigZag32 appends a zigzag-encoded int32.
func (w *WireWriter) ZigZag32(v int32) {
	w.UVarint(uint64(uint32((v << 1) ^ (v >> 31))))
}

// ZigZag64 appends a zigzag-encoded int64.
func (w *WireWriter) ZigZag64(v int64) {
	w.UVarint(uint64((v << 1) ^ (v >> 63)))
}

// Byte appends a signed i8 value.
func (w *WireWriter) Byte(v int8) { w.byte(byte(v)) }

// I16 appends a Compact i16.
func (w *WireWriter) I16(v int16) { w.ZigZag32(int32(v)) }

// I32 appends a Compact i32.
func (w *WireWriter) I32(v int32) { w.ZigZag32(v) }

// I64 appends a Compact i64.
func (w *WireWriter) I64(v int64) { w.ZigZag64(v) }

// Double appends a little-endian IEEE-754 double.
func (w *WireWriter) Double(v float64) {
	var bits [8]byte
	b := math.Float64bits(v)
	for i := 0; i < 8; i++ {
		bits[i] = byte(b >> (8 * i))
	}
	w.buf = append(w.buf, bits[:]...)
}

// UUID appends 16 big-endian-ish two-long UUID bytes as Compact UUID does.
func (w *WireWriter) UUID(v [16]byte) { w.buf = append(w.buf, v[:]...) }

// String appends a varint-length UTF-8 string.
func (w *WireWriter) String(s string) {
	w.Binary([]byte(s))
}

// Binary appends a varint-length binary payload.
func (w *WireWriter) Binary(b []byte) {
	w.UVarint(uint64(len(b)))
	w.buf = append(w.buf, b...)
}

// MessageBegin appends a Compact message envelope.
func (w *WireWriter) MessageBegin(name string, typ MessageType, seq int32) {
	w.byte(0x82)
	w.byte(byte(1&0x1f) | (byte(typ) << 5 & 0xe0))
	w.UVarint(uint64(seq))
	w.String(name)
}

// FieldHeader writes a non-boolean field header using delta when possible.
// last is the previous field ID in the current struct; it returns the new last.
func (w *WireWriter) FieldHeader(id int, wt WireType, last int) int {
	if id > last && id-last <= 15 {
		w.byte(byte((id-last)<<4) | byte(wt&0x0f))
	} else {
		w.byte(byte(wt & 0x0f))
		w.I16(int16(id))
	}
	return id
}

// BoolField writes a Compact boolean field whose value is carried by the type
// nibble. It returns the updated last field ID.
func (w *WireWriter) BoolField(id int, value bool, last int) int {
	raw := rawBoolFalse
	if value {
		raw = rawBoolTrue
	}
	if id > last && id-last <= 15 {
		w.byte(byte((id-last)<<4) | byte(raw))
	} else {
		w.byte(byte(raw))
		w.I16(int16(id))
	}
	return id
}

// StandaloneBool writes a boolean value outside a field header.
func (w *WireWriter) StandaloneBool(value bool) {
	if value {
		w.byte(byte(rawBoolTrue))
	} else {
		w.byte(byte(rawBoolFalse))
	}
}

// Stop writes a struct terminator.
func (w *WireWriter) Stop() { w.byte(0x00) }

// ListBegin writes a list/set header.
func (w *WireWriter) ListBegin(elem WireType, count int) {
	w.collectionBegin(elem, count)
}

// SetBegin writes a set header.
func (w *WireWriter) SetBegin(elem WireType, count int) {
	w.collectionBegin(elem, count)
}

func (w *WireWriter) collectionBegin(elem WireType, count int) {
	if count >= 0 && count <= 14 {
		w.byte(byte(count<<4) | byte(elem&0x0f))
	} else {
		w.byte(0xf0 | byte(elem&0x0f))
		w.UVarint(uint64(count))
	}
}

// MapBegin writes a map header. Empty maps omit the key/value type byte.
func (w *WireWriter) MapBegin(key, value WireType, count int) {
	w.UVarint(uint64(count))
	if count != 0 {
		w.byte(byte(key<<4) | byte(value&0x0f))
	}
}
