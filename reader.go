package jclass

import (
	"encoding/binary"
	"io"
)

const defaultBufferSize = 64 << 10

// Reader is a small streaming big-endian reader. It keeps only a fixed-size
// read buffer and never seeks or rescans the input.
type Reader struct {
	r          io.Reader
	buf        []byte
	start      int
	filled     int
	base       int64
	discardBuf []byte
}

func NewReader(r io.Reader) *Reader {
	return NewReaderSize(r, defaultBufferSize)
}

func NewReaderSize(r io.Reader, size int) *Reader {
	if size < 1024 {
		size = defaultBufferSize
	}
	return &Reader{r: r, buf: make([]byte, size), discardBuf: make([]byte, 32<<10)}
}

func (r *Reader) Offset() int64 {
	return r.base + int64(r.start)
}

func (r *Reader) readFull(p []byte) error {
	for len(p) > 0 {
		if r.start < r.filled {
			n := copy(p, r.buf[r.start:r.filled])
			r.start += n
			p = p[n:]
			continue
		}
		if r.start > 0 {
			// Move unconsumed tail to the front.
			tail := r.buf[r.start:r.filled]
			copy(r.buf, tail)
			r.base += int64(r.start)
			r.filled = len(tail)
			r.start = 0
		}
		n, err := r.r.Read(r.buf[r.filled:])
		r.filled += n
		if n > 0 {
			continue
		}
		if err != nil {
			return err
		}
	}
	return nil
}

func (r *Reader) u8() (byte, error) {
	var value [1]byte
	if err := r.readFull(value[:]); err != nil {
		return 0, truncationError(r.Offset(), err)
	}
	return value[0], nil
}

func (r *Reader) u16() (uint16, error) {
	var value [2]byte
	if err := r.readFull(value[:]); err != nil {
		return 0, truncationError(r.Offset(), err)
	}
	return binary.BigEndian.Uint16(value[:]), nil
}

func (r *Reader) u32() (uint32, error) {
	var value [4]byte
	if err := r.readFull(value[:]); err != nil {
		return 0, truncationError(r.Offset(), err)
	}
	return binary.BigEndian.Uint32(value[:]), nil
}

func (r *Reader) readBytes(n int) ([]byte, error) {
	if n < 0 || n > 0x7fffffff {
		return nil, parseError(ErrBadArrayLength, r.Offset(), "invalid byte length %d", n)
	}
	value := make([]byte, n)
	if err := r.readFull(value); err != nil {
		return value, truncationError(r.Offset(), err)
	}
	return value, nil
}

func (r *Reader) discard(n int64) error {
	if n < 0 {
		return parseError(ErrBadArrayLength, r.Offset(), "negative discard length")
	}
	for n > 0 {
		want := int64(len(r.discardBuf))
		if n < want {
			want = n
		}
		if err := r.readFull(r.discardBuf[:want]); err != nil {
			return truncationError(r.Offset(), err)
		}
		n -= want
	}
	return nil
}

// Section is a bounded view over the same streaming reader. Attribute and
// Code payload lengths are enforced before a parser can accidentally consume
// the next structure.
type Section struct {
	r   *Reader
	end int64
}

func NewSection(r *Reader, end int64) *Section {
	return &Section{r: r, end: end}
}

func (s *Section) Offset() int64 { return s.r.Offset() }
func (s *Section) End() int64    { return s.end }

func (s *Section) check(size int64) error {
	if s.r.Offset()+size > s.end {
		return parseError(ErrTruncated, s.r.Offset(), "structure crosses declared boundary at %d", s.end)
	}
	return nil
}

func (s *Section) u8() (byte, error) {
	if err := s.check(1); err != nil {
		return 0, err
	}
	return s.r.u8()
}

func (s *Section) u16() (uint16, error) {
	if err := s.check(2); err != nil {
		return 0, err
	}
	return s.r.u16()
}

func (s *Section) u32() (uint32, error) {
	if err := s.check(4); err != nil {
		return 0, err
	}
	return s.r.u32()
}

func (s *Section) readBytes(n int) ([]byte, error) {
	if int64(n) < 0 || s.r.Offset()+int64(n) > s.end {
		return nil, parseError(ErrTruncated, s.r.Offset(), "byte array crosses declared boundary at %d", s.end)
	}
	return s.r.readBytes(n)
}

func (s *Section) discard(n int64) error {
	if n < 0 || s.r.Offset()+n > s.end {
		return parseError(ErrTruncated, s.r.Offset(), "skip crosses declared boundary at %d", s.end)
	}
	return s.r.discard(n)
}

type byteSource interface {
	Offset() int64
	u8() (byte, error)
	u16() (uint16, error)
	u32() (uint32, error)
	readBytes(n int) ([]byte, error)
	discard(n int64) error
}
