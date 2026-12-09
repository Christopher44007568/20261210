package thriftcompact

// varintDecode is a non-consuming LEB128 decode result.
type varintDecode struct {
	Value     uint64
	N         int
	Complete  bool
	Overflow  bool
	BadOffset int // relative offset within the decoded region
}

// decodeVarint decodes at most maxBytes unsigned LEB128 bytes from buf[pos:].
// It never modifies buf and never advances the caller cursor. Incomplete input
// returns Complete=false without an error.
func decodeVarint(buf []byte, pos, maxBytes int) varintDecode {
	var value uint64
	for i := 0; i < maxBytes; i++ {
		if pos >= len(buf) {
			return varintDecode{Complete: false}
		}
		b := buf[pos]
		payload := uint64(b & 0x7f)
		if i == maxBytes-1 {
			if b&0x80 != 0 {
				return varintDecode{Complete: true, Overflow: true, BadOffset: i}
			}
			if maxBytes == 5 && payload&^0x0f != 0 {
				return varintDecode{Complete: true, Overflow: true, BadOffset: i}
			}
			if maxBytes == 10 && payload&^0x01 != 0 {
				return varintDecode{Complete: true, Overflow: true, BadOffset: i}
			}
			if maxBytes == 10 {
				value |= payload << 63
			} else {
				value |= payload << uint(7*i)
			}
			return varintDecode{Value: value, N: i + 1, Complete: true}
		}
		value |= payload << uint(7*i)
		if b&0x80 == 0 {
			return varintDecode{Value: value, N: i + 1, Complete: true}
		}
		pos++
	}
	return varintDecode{Complete: true, Overflow: true, BadOffset: maxBytes}
}

func zigzag32(value uint64) int32 {
	u := uint32(value)
	return int32((u >> 1) ^ (0 - (u & 1)))
}

func zigzag64(value uint64) int64 {
	return int64((value >> 1) ^ (0 - (value & 1)))
}

func cloneBytes(in []byte) []byte {
	if len(in) == 0 {
		return nil
	}
	out := make([]byte, len(in))
	copy(out, in)
	return out
}
