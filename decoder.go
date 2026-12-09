package mimeflow

// bodyDecoder is implemented by the two supported MIME transfer decoders and
// by the identity decoder for 7bit/8bit/binary bodies.
type bodyDecoder interface {
	// feed decodes one complete logical line plus its LF terminator when
	// hasLF is true. base is the absolute offset of p[0]. dst is reused by
	// the engine and may be returned extended.
	feed(p []byte, base int64, dst []byte) ([]byte, error)

	// finish validates the final incomplete unit at end of input. total is
	// the absolute length of the complete input stream.
	finish(total int64) error

	// boundarySafe reports whether the decoder is at a quantum/unit boundary
	// where a new header line can unambiguously begin.
	boundarySafe() bool

	// headerResyncAllowed reports whether a line containing ':' cannot be
	// valid body syntax. This is true for strict Base64 and false for QP,
	// whose literal text may contain header-shaped lines.
	headerResyncAllowed() bool
}

func transferEncoding(headers []Header) string {
	for _, header := range headers {
		if equalFoldASCII(header.Name, "Content-Transfer-Encoding") {
			return lowerASCII(trimASCIIWhitespace(header.Value))
		}
	}
	return ""
}

func newBodyDecoder(encoding string) bodyDecoder {
	switch encoding {
	case "base64":
		return newBase64Decoder()
	case "quoted-printable", "qp":
		return newQuotedPrintableDecoder()
	default:
		return identityDecoder{}
	}
}

func equalFoldASCII(a, b string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := 0; i < len(a); i++ {
		x, y := a[i], b[i]
		if x >= 'A' && x <= 'Z' {
			x += 'a' - 'A'
		}
		if y >= 'A' && y <= 'Z' {
			y += 'a' - 'A'
		}
		if x != y {
			return false
		}
	}
	return true
}

func lowerASCII(s string) string {
	b := []byte(s)
	for i, c := range b {
		if c >= 'A' && c <= 'Z' {
			b[i] = c + ('a' - 'A')
		}
	}
	return string(b)
}

func trimASCIIWhitespace(s string) string {
	start := 0
	for start < len(s) && isASCIISpace(s[start]) {
		start++
	}
	end := len(s)
	for end > start && isASCIISpace(s[end-1]) {
		end--
	}
	return s[start:end]
}

func isASCIISpace(b byte) bool {
	switch b {
	case ' ', '\t', '\r', '\n', '\v', '\f':
		return true
	default:
		return false
	}
}
