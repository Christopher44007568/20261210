package jclass

import (
	"fmt"
	"strings"
	"unicode/utf8"
)

// decodeModifiedUTF8 decodes the modified UTF-8 encoding used by class files.
// Unlike ordinary UTF-8, NUL is encoded as C0 80 and supplementary characters
// are represented by a surrogate pair of three-byte sequences.
func decodeModifiedUTF8(input []byte) (string, int, error) {
	var output strings.Builder
	output.Grow(len(input))

	for i := 0; i < len(input); {
		c := input[i]
		switch {
		case c < 0x80:
			output.WriteByte(c)
			i++
		case c == 0xC0:
			if i+1 >= len(input) || input[i+1] != 0x80 {
				return "", i, fmt.Errorf("invalid NUL encoding at byte %d", i)
			}
			output.WriteRune(0)
			i += 2
		case c&0xE0 == 0xC0:
			if i+1 >= len(input) || input[i+1]&0xC0 != 0x80 {
				return "", i, fmt.Errorf("truncated two-byte UTF-8 at %d", i)
			}
			r := rune(c&0x1F)<<6 | rune(input[i+1]&0x3F)
			if r < 0x80 || (r >= 0xD800 && r <= 0xDFFF) {
				return "", i, fmt.Errorf("invalid two-byte modified UTF-8 sequence at %d", i)
			}
			output.WriteRune(r)
			i += 2
		case c&0xF0 == 0xE0:
			if i+2 >= len(input) || input[i+1]&0xC0 != 0x80 || input[i+2]&0xC0 != 0x80 {
				return "", i, fmt.Errorf("truncated three-byte UTF-8 at %d", i)
			}
			r := rune(c&0x0F)<<12 | rune(input[i+1]&0x3F)<<6 | rune(input[i+2]&0x3F)
			if r < 0x800 {
				return "", i, fmt.Errorf("overlong three-byte UTF-8 at %d", i)
			}
			if r >= 0xD800 && r <= 0xDBFF && i+5 < len(input) {
				next := input[i+3]
				if next == 0xED && input[i+4]&0xF0 == 0xA0 && input[i+5]&0xC0 == 0x80 {
					low := rune(input[i+4]&0x0F)<<6 | rune(input[i+5]&0x3F)
					if low >= 0xDC00 && low <= 0xDFFF {
						combined := 0x10000 + (r-0xD800)<<10 + (low - 0xDC00)
						output.WriteRune(combined)
						i += 6
						continue
					}
				}
			}
			output.WriteRune(r)
			i += 3
		case c&0xF8 == 0xF0:
			if i+3 >= len(input) || input[i+1]&0xC0 != 0x80 || input[i+2]&0xC0 != 0x80 || input[i+3]&0xC0 != 0x80 {
				return "", i, fmt.Errorf("truncated four-byte UTF-8 at %d", i)
			}
			r := rune(c&0x07)<<18 | rune(input[i+1]&0x3F)<<12 | rune(input[i+2]&0x3F)<<6 | rune(input[i+3]&0x3F)
			if !utf8.ValidRune(r) || r > 0x10FFFF || r < 0x10000 {
				return "", i, fmt.Errorf("invalid four-byte UTF-8 at %d", i)
			}
			output.WriteRune(r)
			i += 4
		default:
			return "", i, fmt.Errorf("invalid UTF-8 lead byte 0x%02x at %d", c, i)
		}
	}
	return output.String(), -1, nil
}
