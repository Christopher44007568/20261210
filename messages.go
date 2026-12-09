package mysqlproto

// PacketMeta identifies one wire packet in the stream.
type PacketMeta struct {
	// Seq is the header sequence id (0..255).
	Seq int
	// Offset is the absolute byte offset of the 4-byte packet header.
	Offset int64
	// Length is the declared payload length (0..MaxPacketPayload).
	Length int
}

// HandshakeV10 is the server initial handshake packet.
type HandshakeV10 struct {
	ProtocolVersion   byte
	ServerVersion     []byte
	ConnectionID      uint32
	AuthDataPart1     []byte
	CapabilityLower   uint16
	Charset           byte
	StatusFlags       uint16
	CapabilityUpper   uint16
	Capability        uint32
	AuthPluginDataLen byte
	Reserved          []byte
	AuthDataPart2     []byte
	AuthPluginName    []byte
}

// ServerVersionText returns the server version as UTF-8 (lossy).
func (h *HandshakeV10) ServerVersionText() string { return string(h.ServerVersion) }

func decodeHandshakeV10(p []byte, m PacketMeta) (*HandshakeV10, *Error) {
	r := newReader(p)
	h := &HandshakeV10{}
	var err error
	if h.ProtocolVersion, err = r.byteAt(); err != nil {
		return nil, shortErr(m, "handshake protocol version")
	}
	if h.ProtocolVersion != 10 {
		return nil, newError(CodeProtocol, m.Offset, m.Seq, "unsupported handshake protocol version %d", h.ProtocolVersion)
	}
	if h.ServerVersion, err = r.nulString(); err != nil {
		return nil, shortErr(m, "server version")
	}
	if h.ConnectionID, err = r.u32(); err != nil {
		return nil, shortErr(m, "connection id")
	}
	if h.AuthDataPart1, err = r.fixed(8); err != nil {
		return nil, shortErr(m, "auth data part 1")
	}
	if h.CapabilityLower, err = r.u16(); err != nil {
		return nil, shortErr(m, "capability lower")
	}
	if h.Charset, err = r.byteAt(); err != nil {
		return nil, shortErr(m, "charset")
	}
	if h.StatusFlags, err = r.u16(); err != nil {
		return nil, shortErr(m, "status flags")
	}
	if h.CapabilityUpper, err = r.u16(); err != nil {
		return nil, shortErr(m, "capability upper")
	}
	h.Capability = uint32(h.CapabilityLower) | uint32(h.CapabilityUpper)<<16
	if h.AuthPluginDataLen, err = r.byteAt(); err != nil {
		return nil, shortErr(m, "auth plugin data length")
	}
	if h.Reserved, err = r.fixed(10); err != nil {
		return nil, shortErr(m, "reserved")
	}
	auth2Len := 13
	if h.AuthPluginDataLen >= 9 {
		auth2Len = int(h.AuthPluginDataLen) - 8
	}
	if h.Capability&CapPluginAuth != 0 && h.AuthPluginDataLen > 0 {
		auth2Len = int(h.AuthPluginDataLen) - 8
	}
	if auth2Len > r.remaining() {
		auth2Len = r.remaining()
	}
	if h.AuthDataPart2, err = r.fixed(auth2Len); err != nil {
		return nil, shortErr(m, "auth data part 2")
	}
	if h.Capability&CapPluginAuth != 0 {
		if h.AuthPluginName, err = r.nulString(); err != nil {
			// Plugin name is optional in lenient streams; keep what we have.
			h.AuthPluginName = nil
		}
	}
	return h, nil
}

// HandshakeResponse41 is the client reply to HandshakeV10.
type HandshakeResponse41 struct {
	Capability   uint32
	MaxPacket    uint32
	Charset      byte
	Username     []byte
	AuthResponse []byte
	Database     []byte
	PluginName   []byte
}

func decodeHandshakeResponse41(p []byte, m PacketMeta) (*HandshakeResponse41, *Error) {
	r := newReader(p)
	h := &HandshakeResponse41{}
	var err error
	if h.Capability, err = r.u32(); err != nil {
		return nil, shortErr(m, "response capability")
	}
	if h.MaxPacket, err = r.u32(); err != nil {
		return nil, shortErr(m, "max packet size")
	}
	if h.Charset, err = r.byteAt(); err != nil {
		return nil, shortErr(m, "response charset")
	}
	if _, err = r.fixed(23); err != nil {
		return nil, shortErr(m, "response reserved")
	}
	if h.Username, err = r.nulString(); err != nil {
		return nil, shortErr(m, "username")
	}
	switch {
	case h.Capability&CapPluginAuthLenencData != 0:
		if h.AuthResponse, _, err = r.lenEncBytes(); err != nil {
			return nil, shortErr(m, "lenenc auth response")
		}
	case h.Capability&CapSecureConnection != 0:
		n, err := r.byteAt()
		if err != nil {
			return nil, shortErr(m, "auth response length")
		}
		if h.AuthResponse, err = r.fixed(int(n)); err != nil {
			return nil, shortErr(m, "auth response data")
		}
	default:
		if h.AuthResponse, err = r.nulString(); err != nil {
			return nil, shortErr(m, "nul auth response")
		}
	}
	if h.Capability&CapConnectWithDB != 0 {
		if h.Database, err = r.nulString(); err != nil {
			return nil, shortErr(m, "database")
		}
	}
	if h.Capability&CapPluginAuth != 0 {
		if h.PluginName, err = r.nulString(); err != nil {
			h.PluginName = nil
		}
	}
	return h, nil
}

// Command is a client -> server command packet.
type Command struct {
	ID       byte
	Name     string
	Argument []byte
}

func decodeCommand(p []byte, m PacketMeta) (*Command, *Error) {
	if len(p) < 1 {
		return nil, newError(CodeProtocol, m.Offset, m.Seq, "empty command packet")
	}
	c := &Command{ID: p[0], Name: CommandName(p[0])}
	if len(p) > 1 {
		c.Argument = append([]byte(nil), p[1:]...)
	}
	return c, nil
}

// ColumnDef is one ColumnDefinition41 packet. Order of emitted ColumnDef
// values is the wire order and is never reordered.
type ColumnDef struct {
	Catalog      []byte
	Schema       []byte
	Table        []byte
	OrgTable     []byte
	Name         []byte
	OrgName      []byte
	Charset      uint16
	ColumnLength uint32
	Type         byte
	Flags        uint16
	Decimals     byte
}

// NameText returns the column name as UTF-8 (lossy).
func (c *ColumnDef) NameText() string { return string(c.Name) }

// TypeNameText returns the symbolic column type.
func (c *ColumnDef) TypeNameText() string { return TypeName(c.Type) }

func decodeColumnDef(p []byte, m PacketMeta) (*ColumnDef, *Error) {
	r := newReader(p)
	c := &ColumnDef{}
	var err error
	if c.Catalog, _, err = r.lenEncBytes(); err != nil {
		return nil, shortErr(m, "column catalog")
	}
	if c.Schema, _, err = r.lenEncBytes(); err != nil {
		return nil, shortErr(m, "column schema")
	}
	if c.Table, _, err = r.lenEncBytes(); err != nil {
		return nil, shortErr(m, "column table")
	}
	if c.OrgTable, _, err = r.lenEncBytes(); err != nil {
		return nil, shortErr(m, "column org table")
	}
	if c.Name, _, err = r.lenEncBytes(); err != nil {
		return nil, shortErr(m, "column name")
	}
	if c.OrgName, _, err = r.lenEncBytes(); err != nil {
		return nil, shortErr(m, "column org name")
	}
	fixedLen, err := r.byteAt()
	if err != nil || fixedLen != 0x0c {
		return nil, newError(CodeProtocol, m.Offset, m.Seq, "bad column fixed-fields length %d", fixedLen)
	}
	if c.Charset, err = r.u16(); err != nil {
		return nil, shortErr(m, "column charset")
	}
	if c.ColumnLength, err = r.u32(); err != nil {
		return nil, shortErr(m, "column length")
	}
	if c.Type, err = r.byteAt(); err != nil {
		return nil, shortErr(m, "column type")
	}
	if c.Flags, err = r.u16(); err != nil {
		return nil, shortErr(m, "column flags")
	}
	if c.Decimals, err = r.byteAt(); err != nil {
		return nil, shortErr(m, "column decimals")
	}
	if _, err = r.fixed(2); err != nil {
		return nil, shortErr(m, "column filler")
	}
	return c, nil
}

// EOF is the classic EOF_Packet terminator.
type EOF struct {
	Warnings    uint16
	StatusFlags uint16
}

func decodeEOF(p []byte, m PacketMeta) (*EOF, *Error) {
	if len(p) != 5 || p[0] != MarkerEOF {
		return nil, newError(CodeProtocol, m.Offset, m.Seq, "invalid EOF packet (len=%d)", len(p))
	}
	r := newReader(p[1:])
	w, err := r.u16()
	if err != nil {
		return nil, shortErr(m, "eof warnings")
	}
	s, err := r.u16()
	if err != nil {
		return nil, shortErr(m, "eof status")
	}
	return &EOF{Warnings: w, StatusFlags: s}, nil
}

// OK is an OK_Packet (also used as the DEPRECATE_EOF result terminator).
type OK struct {
	AffectedRows uint64
	LastInsertID uint64
	StatusFlags  uint16
	Warnings     uint16
	Info         []byte
}

func decodeOK(p []byte, m PacketMeta) (*OK, *Error) {
	if len(p) < 1 || p[0] != MarkerOK {
		return nil, newError(CodeProtocol, m.Offset, m.Seq, "invalid OK packet marker")
	}
	r := newReader(p[1:])
	o := &OK{}
	var err error
	if o.AffectedRows, err = r.lenEncInt(); err != nil {
		return nil, shortErr(m, "ok affected rows")
	}
	if o.LastInsertID, err = r.lenEncInt(); err != nil {
		return nil, shortErr(m, "ok last insert id")
	}
	if r.remaining() >= 4 {
		if o.StatusFlags, err = r.u16(); err != nil {
			return nil, shortErr(m, "ok status")
		}
		if o.Warnings, err = r.u16(); err != nil {
			return nil, shortErr(m, "ok warnings")
		}
	}
	if r.remaining() > 0 {
		o.Info = append([]byte(nil), r.b[r.pos:]...)
	}
	return o, nil
}

// ErrPacket is an ERR_Packet.
type ErrPacket struct {
	Code     uint16
	SQLState string
	Message  []byte
}

func (e *ErrPacket) MessageText() string { return string(e.Message) }

func decodeErr(p []byte, m PacketMeta) (*ErrPacket, *Error) {
	if len(p) < 3 || p[0] != MarkerErr {
		return nil, newError(CodeProtocol, m.Offset, m.Seq, "invalid ERR packet marker")
	}
	r := newReader(p[1:])
	e := &ErrPacket{}
	code, err := r.u16()
	if err != nil {
		return nil, shortErr(m, "err code")
	}
	e.Code = code
	if r.remaining() >= 6 {
		if marker, _ := r.byteAt(); marker == '#' {
			state, err := r.fixed(5)
			if err == nil {
				e.SQLState = string(state)
			}
		}
	}
	if r.remaining() > 0 {
		e.Message = append([]byte(nil), r.b[r.pos:]...)
	}
	return e, nil
}

// Field is one decoded row value. Null is true for the 0xfb marker;
// otherwise Data holds the raw length-encoded string bytes.
type Field struct {
	Null bool
	Data []byte
}

// String returns the field value as a UTF-8 string (lossy); NULL yields "".
func (f Field) String() string {
	if f.Null {
		return ""
	}
	return string(f.Data)
}

// Row is one result-set row with Values in column order. The slice order
// matches the ordered ColumnDef list exactly; a swapped column order is
// observable as a different canonical result.
type Row struct {
	Values []Field
}

func shortErr(m PacketMeta, what string) *Error {
	return newError(CodeTruncated, m.Offset, m.Seq, "truncated payload while decoding %s", what)
}
