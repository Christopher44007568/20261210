package mysqlproto

import (
	"bytes"
	"encoding/binary"
)

// SeqGen assigns wire sequence ids with uint8 wraparound and explicit resets
// at command/handshake boundaries, matching MySQL rules.
type SeqGen struct{ next int }

// NewSeqGen creates a generator whose first sequence is start (mod 256).
func NewSeqGen(start int) *SeqGen { return &SeqGen{next: start & 0xff} }

// Next returns the current sequence and advances modulo 256.
func (s *SeqGen) Next() byte {
	v := byte(s.next)
	s.next = (s.next + 1) & 0xff
	return v
}

// Reset arms the next sequence value.
func (s *SeqGen) Reset(v int) { s.next = v & 0xff }

// WireBuilder serializes MySQL packets and records their boundaries. It is the
// reference encoder used by tests and the benchmark generator.
type WireBuilder struct {
	buf    bytes.Buffer
	bounds []PacketBound
}

// NewWireBuilder returns an empty builder.
func NewWireBuilder() *WireBuilder { return &WireBuilder{} }

// WritePacket appends one packet with the given sequence and payload.
func (b *WireBuilder) WritePacket(seq byte, payload []byte) PacketBound {
	off := int64(b.buf.Len())
	var hdr [HeaderSize]byte
	hdr[0] = byte(len(payload))
	hdr[1] = byte(len(payload) >> 8)
	hdr[2] = byte(len(payload) >> 16)
	hdr[3] = seq
	b.buf.Write(hdr[:])
	b.buf.Write(payload)
	pb := PacketBound{Offset: off, Seq: int(seq), Length: len(payload)}
	b.bounds = append(b.bounds, pb)
	return pb
}

// WriteLogical writes a logical payload, splitting it into MaxPacketPayload
// chunks with consecutive sequence ids. When the payload length is an exact
// multiple of MaxPacketPayload, MySQL requires an empty terminating packet;
// it is emitted here as well.
func (b *WireBuilder) WriteLogical(seq *SeqGen, payload []byte) []PacketBound {
	var out []PacketBound
	if len(payload) == 0 {
		out = append(out, b.WritePacket(seq.Next(), nil))
		return out
	}
	for len(payload) > 0 {
		chunk := payload
		full := false
		if len(chunk) > MaxPacketPayload {
			chunk = chunk[:MaxPacketPayload]
			full = true
		}
		out = append(out, b.WritePacket(seq.Next(), chunk))
		payload = payload[len(chunk):]
		if !full {
			break
		}
	}
	if len(payload) == 0 && len(out) > 0 && out[len(out)-1].Length == MaxPacketPayload {
		// Exact multiple: the last full chunk must be followed by an empty
		// packet so the receiver knows the logical message ended.
		out = append(out, b.WritePacket(seq.Next(), nil))
	}
	return out
}

// Bytes returns the serialized stream.
func (b *WireBuilder) Bytes() []byte { return b.buf.Bytes() }

// Bounds returns the recorded wire packet boundaries in emission order.
func (b *WireBuilder) Bounds() []PacketBound { return b.bounds }

// BuildHandshakePayload encodes a HandshakeV10 payload (protocol 10,
// CLIENT_PROTOCOL_41-style layout).
func BuildHandshakePayload(serverVersion string, connectionID uint32, caps uint32, charset byte, status uint16, authPlugin string) []byte {
	var p bytes.Buffer
	p.WriteByte(10)
	p.WriteString(serverVersion)
	p.WriteByte(0)
	var u4 [4]byte
	binary.LittleEndian.PutUint32(u4[:], connectionID)
	p.Write(u4[:])
	auth1 := []byte("12345678")
	p.Write(auth1)
	var u2 [2]byte
	binary.LittleEndian.PutUint16(u2[:], uint16(caps&0xffff))
	p.Write(u2[:])
	p.WriteByte(charset)
	binary.LittleEndian.PutUint16(u2[:], status)
	p.Write(u2[:])
	binary.LittleEndian.PutUint16(u2[:], uint16(caps>>16))
	p.Write(u2[:])
	authDataLen := byte(21) // 8 part1 + 13 part2 (incl. NUL)
	p.WriteByte(authDataLen)
	p.Write(make([]byte, 10)) // reserved
	auth2 := make([]byte, 13)
	copy(auth2, []byte("abcdefghijklm"))
	auth2[12] = 0
	p.Write(auth2)
	p.WriteString(authPlugin)
	p.WriteByte(0)
	return p.Bytes()
}

// BuildHandshakeResponsePayload encodes a HandshakeResponse41 using the
// classic secure-connection auth encoding (1-byte length prefix).
func BuildHandshakeResponsePayload(username string, auth []byte, caps uint32, charset byte, database string) []byte {
	var p bytes.Buffer
	var u4 [4]byte
	binary.LittleEndian.PutUint32(u4[:], caps)
	p.Write(u4[:])
	binary.LittleEndian.PutUint32(u4[:], 16<<20) // max packet size
	p.Write(u4[:])
	p.WriteByte(charset)
	p.Write(make([]byte, 23))
	p.WriteString(username)
	p.WriteByte(0)
	p.WriteByte(byte(len(auth)))
	p.Write(auth)
	if caps&CapConnectWithDB != 0 {
		p.WriteString(database)
		p.WriteByte(0)
	}
	if caps&CapPluginAuth != 0 {
		p.WriteString("mysql_native_password")
		p.WriteByte(0)
	}
	return p.Bytes()
}

// BuildCommandPayload encodes a command packet payload (id + argument).
func BuildCommandPayload(id byte, argument []byte) []byte {
	p := make([]byte, 0, 1+len(argument))
	p = append(p, id)
	p = append(p, argument...)
	return p
}

// BuildColumnDefPayload encodes a ColumnDefinition41 packet payload.
func BuildColumnDefPayload(name string, typ byte, charset uint16, length uint32, flags uint16, decimals byte) []byte {
	var p bytes.Buffer
	writeLenEncString(&p, "def")
	writeLenEncString(&p, "testdb")
	writeLenEncString(&p, "t")
	writeLenEncString(&p, "t")
	writeLenEncString(&p, name)
	writeLenEncString(&p, name) // org_name
	p.WriteByte(0x0c)
	var u2 [2]byte
	binary.LittleEndian.PutUint16(u2[:], charset)
	p.Write(u2[:])
	var u4 [4]byte
	binary.LittleEndian.PutUint32(u4[:], length)
	p.Write(u4[:])
	p.WriteByte(typ)
	binary.LittleEndian.PutUint16(u2[:], flags)
	p.Write(u2[:])
	p.WriteByte(decimals)
	p.Write([]byte{0, 0}) // filler
	return p.Bytes()
}

// BuildEOFPayload encodes a classic EOF packet payload (5 bytes).
func BuildEOFPayload(warnings, status uint16) []byte {
	p := []byte{MarkerEOF}
	var u2 [2]byte
	binary.LittleEndian.PutUint16(u2[:], warnings)
	p = append(p, u2[:]...)
	binary.LittleEndian.PutUint16(u2[:], status)
	p = append(p, u2[:]...)
	return p
}

// BuildOKPayload encodes an OK packet payload.
func BuildOKPayload(affected, lastInsertID uint64, status, warnings uint16) []byte {
	var p bytes.Buffer
	p.WriteByte(MarkerOK)
	writeLenEncInt(&p, affected)
	writeLenEncInt(&p, lastInsertID)
	var u2 [2]byte
	binary.LittleEndian.PutUint16(u2[:], status)
	p.Write(u2[:])
	binary.LittleEndian.PutUint16(u2[:], warnings)
	p.Write(u2[:])
	return p.Bytes()
}

// BuildErrPayload encodes an ERR packet payload with SQL state.
func BuildErrPayload(code uint16, sqlState, message string) []byte {
	var p bytes.Buffer
	p.WriteByte(MarkerErr)
	var u2 [2]byte
	binary.LittleEndian.PutUint16(u2[:], code)
	p.Write(u2[:])
	p.WriteByte('#')
	state := sqlState
	if len(state) > 5 {
		state = state[:5]
	}
	p.WriteString(state)
	p.WriteString(message)
	return p.Bytes()
}

// BuildRowPayload encodes a row from ordered fields.
func BuildRowPayload(fields []Field) []byte {
	var p bytes.Buffer
	for _, f := range fields {
		if f.Null {
			p.WriteByte(0xfb)
			continue
		}
		writeLenEncInt(&p, uint64(len(f.Data)))
		p.Write(f.Data)
	}
	return p.Bytes()
}

func writeLenEncInt(p *bytes.Buffer, v uint64) {
	switch {
	case v < 251:
		p.WriteByte(byte(v))
	case v <= 0xffff:
		p.WriteByte(0xfc)
		var u [2]byte
		binary.LittleEndian.PutUint16(u[:], uint16(v))
		p.Write(u[:])
	case v <= 0xffffff:
		p.WriteByte(0xfd)
		p.WriteByte(byte(v))
		p.WriteByte(byte(v >> 8))
		p.WriteByte(byte(v >> 16))
	default:
		p.WriteByte(0xfe)
		var u [8]byte
		binary.LittleEndian.PutUint64(u[:], v)
		p.Write(u[:])
	}
}

func writeLenEncString(p *bytes.Buffer, s string) {
	writeLenEncInt(p, uint64(len(s)))
	p.WriteString(s)
}

// DuplicatePacketAfter returns a copy of data with the packet identified by
// pb re-inserted immediately after itself. The inserted duplicate's header
// starts at pb.Offset+HeaderSize+pb.Length.
func DuplicatePacketAfter(data []byte, pb PacketBound) []byte {
	pktEnd := int(pb.Offset) + HeaderSize + pb.Length
	dup := append([]byte(nil), data[pb.Offset:pktEnd]...)
	out := make([]byte, 0, len(data)+len(dup))
	out = append(out, data[:pktEnd]...)
	out = append(out, dup...)
	out = append(out, data[pktEnd:]...)
	return out
}

// FlipSequenceByte returns data with the sequence byte of the packet at pb
// XOR-flipped (all bits), producing an invalid sequence chain.
func FlipSequenceByte(data []byte, pb PacketBound) []byte {
	out := append([]byte(nil), data...)
	out[pb.Offset+3] ^= 0xff
	return out
}

// TruncateTo returns the first n bytes of data.
func TruncateTo(data []byte, n int) []byte {
	if n > len(data) {
		n = len(data)
	}
	return append([]byte(nil), data[:n]...)
}
