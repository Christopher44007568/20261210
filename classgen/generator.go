// Package classgen builds deterministic, structurally valid Java class files
// for parser tests and benchmarks without requiring a JDK.
package classgen

import (
	"encoding/binary"
	"math"
)

// Pool is a mutable constant-pool writer. Index zero remains unused.
type Pool struct {
	buf  []byte
	next uint16
}

func NewPool() *Pool { return &Pool{next: 1} }

// Count returns constant_pool_count, i.e. the next unused index.
func (p *Pool) Count() uint16 { return p.next }
func (p *Pool) Bytes() []byte { return p.buf }

func (p *Pool) writeU8(value byte) { p.buf = append(p.buf, value) }
func (p *Pool) writeU16(value uint16) {
	var b [2]byte
	binary.BigEndian.PutUint16(b[:], value)
	p.buf = append(p.buf, b[:]...)
}
func (p *Pool) writeU32(value uint32) {
	var b [4]byte
	binary.BigEndian.PutUint32(b[:], value)
	p.buf = append(p.buf, b[:]...)
}

func encodeModifiedUTF8(text string) []byte {
	out := make([]byte, 0, len(text))
	for _, r := range text {
		if r == 0 {
			out = append(out, 0xC0, 0x80)
			continue
		}
		if r < 0x80 {
			out = append(out, byte(r))
		} else if r < 0x800 {
			out = append(out, byte(0xC0|(r>>6)), byte(0x80|(r&0x3F)))
		} else if r < 0x10000 {
			out = append(out, byte(0xE0|(r>>12)), byte(0x80|((r>>6)&0x3F)), byte(0x80|(r&0x3F)))
		} else {
			r -= 0x10000
			high := 0xD800 + (r >> 10)
			low := 0xDC00 + (r & 0x3FF)
			out = append(out,
				byte(0xED), byte(0xA0|((high>>6)&0x0F)), byte(0x80|(high&0x3F)),
				byte(0xED), byte(0xB0|((low>>6)&0x0F)), byte(0x80|(low&0x3F)))
		}
	}
	return out
}

func (p *Pool) Utf8(text string) uint16 {
	index := p.next
	p.next++
	raw := encodeModifiedUTF8(text)
	p.writeU8(1)
	p.writeU16(uint16(len(raw)))
	p.buf = append(p.buf, raw...)
	return index
}

func (p *Pool) Class(name string) uint16 {
	nameIndex := p.Utf8(name)
	index := p.next
	p.next++
	p.writeU8(7)
	p.writeU16(nameIndex)
	return index
}

func (p *Pool) String(text string) uint16 {
	stringIndex := p.Utf8(text)
	index := p.next
	p.next++
	p.writeU8(8)
	p.writeU16(stringIndex)
	return index
}

func (p *Pool) NameAndType(name, descriptor string) uint16 {
	nameIndex := p.Utf8(name)
	descriptorIndex := p.Utf8(descriptor)
	index := p.next
	p.next++
	p.writeU8(12)
	p.writeU16(nameIndex)
	p.writeU16(descriptorIndex)
	return index
}

func (p *Pool) MemberRef(tag byte, className, name, descriptor string) uint16 {
	classIndex := p.Class(className)
	natIndex := p.NameAndType(name, descriptor)
	index := p.next
	p.next++
	p.writeU8(tag)
	p.writeU16(classIndex)
	p.writeU16(natIndex)
	return index
}

func (p *Pool) Integer(value int32) uint16 {
	index := p.next
	p.next++
	p.writeU8(3)
	p.writeU32(uint32(value))
	return index
}

func (p *Pool) Float(value float32) uint16 {
	index := p.next
	p.next++
	p.writeU8(4)
	p.writeU32(math.Float32bits(value))
	return index
}

func (p *Pool) Long(value int64) uint16 {
	index := p.next
	p.next += 2
	bits := uint64(value)
	p.writeU8(5)
	p.writeU32(uint32(bits >> 32))
	p.writeU32(uint32(bits))
	return index
}

func (p *Pool) Double(value float64) uint16 {
	index := p.next
	p.next += 2
	bits := math.Float64bits(value)
	p.writeU8(6)
	p.writeU32(uint32(bits >> 32))
	p.writeU32(uint32(bits))
	return index
}

func (p *Pool) MethodHandle(kind byte, referenceIndex uint16) uint16 {
	index := p.next
	p.next++
	p.writeU8(15)
	p.writeU8(kind)
	p.writeU16(referenceIndex)
	return index
}

func (p *Pool) MethodType(descriptor string) uint16 {
	descriptorIndex := p.Utf8(descriptor)
	index := p.next
	p.next++
	p.writeU8(16)
	p.writeU16(descriptorIndex)
	return index
}

func (p *Pool) InvokeDynamic(bootstrapMethodAttrIndex uint16, name, descriptor string) uint16 {
	natIndex := p.NameAndType(name, descriptor)
	index := p.next
	p.next++
	p.writeU8(18)
	p.writeU16(bootstrapMethodAttrIndex)
	p.writeU16(natIndex)
	return index
}

func (p *Pool) Module(name string) uint16 {
	nameIndex := p.Utf8(name)
	index := p.next
	p.next++
	p.writeU8(19)
	p.writeU16(nameIndex)
	return index
}

func (p *Pool) Package(name string) uint16 {
	nameIndex := p.Utf8(name)
	index := p.next
	p.next++
	p.writeU8(20)
	p.writeU16(nameIndex)
	return index
}

// Writer accumulates the class body after the constant pool.
type Writer struct {
	Pool *Pool
	Body []byte
}

func NewWriter() *Writer { return &Writer{Pool: NewPool()} }

func (w *Writer) U8(value byte) { w.Body = append(w.Body, value) }
func (w *Writer) U16(value uint16) {
	var b [2]byte
	binary.BigEndian.PutUint16(b[:], value)
	w.Body = append(w.Body, b[:]...)
}
func (w *Writer) U32(value uint32) {
	var b [4]byte
	binary.BigEndian.PutUint32(b[:], value)
	w.Body = append(w.Body, b[:]...)
}
func (w *Writer) Raw(value []byte) { w.Body = append(w.Body, value...) }

// AttributeBytes encodes a complete attribute_info, adding its name to CP.
func (w *Writer) AttributeBytes(name string, payload []byte) []byte {
	nameIndex := w.Pool.Utf8(name)
	var attribute []byte
	attribute = appendU16(attribute, nameIndex)
	attribute = appendU32(attribute, uint32(len(payload)))
	attribute = append(attribute, payload...)
	return attribute
}

func (w *Writer) Attribute(name string, payload []byte) {
	w.Raw(w.AttributeBytes(name, payload))
}

func (w *Writer) Build(major uint16) []byte {
	out := make([]byte, 0, 16+len(w.Pool.Bytes())+len(w.Body))
	out = appendU32(out, 0xCAFEBABE)
	out = appendU16(out, 0) // minor
	out = appendU16(out, major)
	out = appendU16(out, w.Pool.Count())
	out = append(out, w.Pool.Bytes()...)
	out = append(out, w.Body...)
	return out
}

// Payload is a small big-endian byte buffer for attribute contents.
type Payload struct {
	Data []byte
}

func NewPayload() *Payload          { return &Payload{} }
func (p *Payload) U8(value byte)    { p.Data = append(p.Data, value) }
func (p *Payload) U16(value uint16) { p.Data = appendU16(p.Data, value) }
func (p *Payload) U32(value uint32) { p.Data = appendU32(p.Data, value) }
func (p *Payload) Raw(value []byte) { p.Data = append(p.Data, value...) }
func (p *Payload) Bytes() []byte    { return p.Data }

func appendU16(dst []byte, value uint16) []byte {
	var b [2]byte
	binary.BigEndian.PutUint16(b[:], value)
	return append(dst, b[:]...)
}

func appendU32(dst []byte, value uint32) []byte {
	var b [4]byte
	binary.BigEndian.PutUint32(b[:], value)
	return append(dst, b[:]...)
}
