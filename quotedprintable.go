package mimeflow

// quotedPrintableDecoder is a strict RFC 2045 decoder. Unlike permissive
// legacy decoders, a raw '=' that does not begin a valid hex escape or a soft
// line break is an error, and a truncated escape at EOF is reported once.
type quotedPrintableDecoder struct {
	afterEquals bool
	haveNibble  bool
	nibble      byte
	softCR      bool
	escapeStart int64
}

func newQuotedPrintableDecoder() *quotedPrintableDecoder {
	return &quotedPrintableDecoder{}
}

func (d *quotedPrintableDecoder) feed(p []byte, base int64, dst []byte) ([]byte, error) {
	for i, b := range p {
		offset := base + int64(i)

		if d.softCR {
			d.softCR = false
			if b == '\n' {
				continue
			}
		}

		if d.haveNibble {
			nibble, ok := qpHexValue(b)
			if !ok {
				return dst, newError(ErrInvalidQuotedPrintable, -1, offset, "second hex digit in '=XX' escape is invalid")
			}
			dst = append(dst, d.nibble<<4|nibble)
			d.haveNibble = false
			continue
		}

		if d.afterEquals {
			d.afterEquals = false
			switch b {
			case '\n':
				continue
			case '\r':
				d.softCR = true
				continue
			}
			if nibble, ok := qpHexValue(b); ok {
				d.nibble = nibble
				d.haveNibble = true
				continue
			}
			return dst, newError(ErrInvalidQuotedPrintable, -1, offset, "raw '=' is not a valid Quoted-Printable escape or soft line break")
		}

		switch b {
		case '=':
			d.afterEquals = true
			d.escapeStart = offset
		case '\t', ' ', '\r', '\n':
			dst = append(dst, b)
		case 0x7f:
			return dst, newError(ErrInvalidQuotedPrintable, -1, offset, "unescaped DEL control byte")
		default:
			if b < 0x20 {
				return dst, newError(ErrInvalidQuotedPrintable, -1, offset, "unescaped control byte in Quoted-Printable body")
			}
			dst = append(dst, b)
		}
	}
	return dst, nil
}

func (d *quotedPrintableDecoder) finish(total int64) error {
	if d.afterEquals || d.haveNibble {
		return newError(ErrTruncatedQuotedPrintable, -1, d.escapeStart, "Quoted-Printable escape is incomplete at end of input")
	}
	return nil
}

func (d *quotedPrintableDecoder) boundarySafe() bool {
	return !d.afterEquals && !d.haveNibble && !d.softCR
}

func (d *quotedPrintableDecoder) headerResyncAllowed() bool { return false }

func qpHexValue(b byte) (byte, bool) {
	switch {
	case b >= '0' && b <= '9':
		return b - '0', true
	case b >= 'A' && b <= 'F':
		return b - 'A' + 10, true
	case b >= 'a' && b <= 'f':
		return b - 'a' + 10, true
	default:
		return 0, false
	}
}
