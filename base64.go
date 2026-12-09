package mimeflow

const base64Alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"

var base64DecodeMap [256]uint8

func init() {
	for i := range base64DecodeMap {
		base64DecodeMap[i] = 0xff
	}
	for i := 0; i < len(base64Alphabet); i++ {
		base64DecodeMap[base64Alphabet[i]] = uint8(i)
	}
}

// base64Decoder keeps only the current four-symbol quantum and padding state.
// CR and LF are MIME line wrapping and are ignored, not decoded.
type base64Decoder struct {
	values       [4]byte
	n            int
	firstPad     bool
	finished     bool
	quantumStart int64
}

func newBase64Decoder() *base64Decoder {
	return &base64Decoder{}
}

func (d *base64Decoder) feed(p []byte, base int64, dst []byte) ([]byte, error) {
	for i, symbol := range p {
		offset := base + int64(i)
		if symbol == '\r' || symbol == '\n' {
			continue
		}
		if d.finished {
			return dst, newError(ErrInvalidBase64, -1, offset, "data appears after terminal Base64 padding")
		}

		if symbol == '=' {
			switch d.n {
			case 0, 1:
				return dst, newError(ErrInvalidPadding, -1, offset, "Base64 padding occurs too early in a quantum")
			case 2:
				if d.firstPad {
					value := uint32(d.values[0])<<18 | uint32(d.values[1])<<12
					dst = append(dst, byte(value>>16))
					d.resetTerminal()
				} else {
					d.firstPad = true
				}
			case 3:
				value := uint32(d.values[0])<<18 | uint32(d.values[1])<<12 | uint32(d.values[2])<<6
				dst = append(dst, byte(value>>16), byte(value>>8))
				d.resetTerminal()
			}
			continue
		}

		if d.firstPad {
			return dst, newError(ErrInvalidPadding, -1, offset, "expected the second '=' padding character")
		}
		value := base64DecodeMap[symbol]
		if value == 0xff {
			return dst, newError(ErrInvalidBase64, -1, offset, "illegal Base64 symbol")
		}
		if d.n == 0 {
			d.quantumStart = offset
		}
		d.values[d.n] = value
		d.n++
		if d.n == 4 {
			quantum := uint32(d.values[0])<<18 |
				uint32(d.values[1])<<12 |
				uint32(d.values[2])<<6 |
				uint32(d.values[3])
			dst = append(dst, byte(quantum>>16), byte(quantum>>8), byte(quantum))
			d.n = 0
		}
	}
	return dst, nil
}

func (d *base64Decoder) finish(total int64) error {
	if d.finished {
		return nil
	}
	if d.firstPad {
		return newError(ErrTruncatedBase64, -1, d.quantumStart, "Base64 quantum is missing its second '=' padding")
	}
	if d.n > 0 {
		return newError(ErrTruncatedBase64, -1, d.quantumStart, "Base64 quantum ends before a complete four-symbol unit or valid padding")
	}
	return nil
}

func (d *base64Decoder) boundarySafe() bool {
	return d.n == 0 && !d.firstPad
}

func (d *base64Decoder) headerResyncAllowed() bool { return true }

func (d *base64Decoder) resetTerminal() {
	d.n = 0
	d.firstPad = false
	d.finished = true
}
