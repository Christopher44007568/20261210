package mysqlproto

import "encoding/binary"

// MySQL wire protocol constants.
const (
	// MaxPacketPayload is the largest payload carried by one packet header
	// (3-byte little-endian length). A packet whose payload length equals
	// MaxPacketPayload is a full chunk and another header follows.
	MaxPacketPayload = 0xFFFFFF
	// HeaderSize is the 3-byte length + 1-byte sequence id header.
	HeaderSize = 4

	// Marker bytes used by the classic result-set terminators.
	MarkerEOF byte = 0xfe
	MarkerErr byte = 0xff
	MarkerOK  byte = 0x00
)

// Command codes (client -> server), see MySQL internals "Command Packets".
const (
	ComSleep            byte = 0x00
	ComQuit             byte = 0x01
	ComInitDB           byte = 0x02
	ComQuery            byte = 0x03
	ComFieldList        byte = 0x04
	ComCreateDB         byte = 0x05
	ComDropDB           byte = 0x06
	ComRefresh          byte = 0x07
	ComShutdown         byte = 0x08
	ComStatistics       byte = 0x09
	ComProcessInfo      byte = 0x0a
	ComConnect          byte = 0x0b
	ComProcessKill      byte = 0x0c
	ComDebug            byte = 0x0d
	ComPing             byte = 0x0e
	ComTime             byte = 0x0f
	ComDelayedInsert    byte = 0x10
	ComChangeUser       byte = 0x11
	ComBinlogDump       byte = 0x12
	ComTableDump        byte = 0x13
	ComConnectOut       byte = 0x14
	ComRegisterSlave    byte = 0x15
	ComStmtPrepare      byte = 0x16
	ComStmtExecute      byte = 0x17
	ComStmtSendLongData byte = 0x18
	ComStmtClose        byte = 0x19
	ComStmtReset        byte = 0x1a
	ComSetOption        byte = 0x1b
	ComStmtFetch        byte = 0x1c
	ComDaemon           byte = 0x1d
	ComBinlogDumpGtid   byte = 0x1e
	ComResetConnection  byte = 0x1f
	ComClone            byte = 0x21
)

var commandNames = map[byte]string{
	ComSleep: "COM_SLEEP", ComQuit: "COM_QUIT", ComInitDB: "COM_INIT_DB",
	ComQuery: "COM_QUERY", ComFieldList: "COM_FIELD_LIST", ComCreateDB: "COM_CREATE_DB",
	ComDropDB: "COM_DROP_DB", ComRefresh: "COM_REFRESH", ComShutdown: "COM_SHUTDOWN",
	ComStatistics: "COM_STATISTICS", ComProcessInfo: "COM_PROCESS_INFO", ComConnect: "COM_CONNECT",
	ComProcessKill: "COM_PROCESS_KILL", ComDebug: "COM_DEBUG", ComPing: "COM_PING",
	ComTime: "COM_TIME", ComDelayedInsert: "COM_DELAYED_INSERT", ComChangeUser: "COM_CHANGE_USER",
	ComBinlogDump: "COM_BINLOG_DUMP", ComTableDump: "COM_TABLE_DUMP", ComConnectOut: "COM_CONNECT_OUT",
	ComRegisterSlave: "COM_REGISTER_SLAVE", ComStmtPrepare: "COM_STMT_PREPARE",
	ComStmtExecute: "COM_STMT_EXECUTE", ComStmtSendLongData: "COM_STMT_SEND_LONG_DATA",
	ComStmtClose: "COM_STMT_CLOSE", ComStmtReset: "COM_STMT_RESET", ComSetOption: "COM_SET_OPTION",
	ComStmtFetch: "COM_STMT_FETCH", ComDaemon: "COM_DAEMON", ComBinlogDumpGtid: "COM_BINLOG_DUMP_GTID",
	ComResetConnection: "COM_RESET_CONNECTION", ComClone: "COM_CLONE",
}

// CommandName returns the symbolic name of a command id, or "COM_UNKNOWN_xx".
func CommandName(id byte) string {
	if name, ok := commandNames[id]; ok {
		return name
	}
	return "COM_UNKNOWN_0x" + hexByte(id)
}

func hexByte(b byte) string {
	const digits = "0123456789abcdef"
	return string([]byte{digits[b>>4], digits[b&0x0f]})
}

// Column type codes used in ColumnDefinition packets.
const (
	TypeDecimal    byte = 0x00
	TypeTiny       byte = 0x01
	TypeShort      byte = 0x02
	TypeLong       byte = 0x03
	TypeFloat      byte = 0x04
	TypeDouble     byte = 0x05
	TypeNull       byte = 0x06
	TypeTimestamp  byte = 0x07
	TypeLongLong   byte = 0x08
	TypeInt24      byte = 0x09
	TypeDate       byte = 0x0a
	TypeTime       byte = 0x0b
	TypeDateTime   byte = 0x0c
	TypeYear       byte = 0x0d
	TypeNewDate    byte = 0x0e
	TypeVarString  byte = 0x0f
	TypeBit        byte = 0x10
	TypeTimestamp2 byte = 0x11
	TypeDateTime2  byte = 0x12
	TypeTime2      byte = 0x13
	TypeJSON       byte = 0xf5
	TypeNewDecimal byte = 0xf6
	TypeEnum       byte = 0xf7
	TypeSet        byte = 0xf8
	TypeTinyBlob   byte = 0xf9
	TypeMediumBlob byte = 0xfa
	TypeLongBlob   byte = 0xfb
	TypeBlob       byte = 0xfc
	TypeVarString2 byte = 0xfd
	TypeString     byte = 0xfe
	TypeGeometry   byte = 0xff
)

var typeNames = map[byte]string{
	TypeDecimal: "DECIMAL", TypeTiny: "TINY", TypeShort: "SHORT", TypeLong: "LONG",
	TypeFloat: "FLOAT", TypeDouble: "DOUBLE", TypeNull: "NULL", TypeTimestamp: "TIMESTAMP",
	TypeLongLong: "LONGLONG", TypeInt24: "INT24", TypeDate: "DATE", TypeTime: "TIME",
	TypeDateTime: "DATETIME", TypeYear: "YEAR", TypeNewDate: "NEWDATE", TypeVarString: "VARCHAR",
	TypeBit: "BIT", TypeTimestamp2: "TIMESTAMP2", TypeDateTime2: "DATETIME2", TypeTime2: "TIME2",
	TypeJSON: "JSON", TypeNewDecimal: "NEWDECIMAL", TypeEnum: "ENUM", TypeSet: "SET",
	TypeTinyBlob: "TINY_BLOB", TypeMediumBlob: "MEDIUM_BLOB", TypeLongBlob: "LONG_BLOB",
	TypeBlob: "BLOB", TypeVarString2: "VAR_STRING", TypeString: "STRING", TypeGeometry: "GEOMETRY",
}

// TypeName returns the symbolic column type name.
func TypeName(t byte) string {
	if name, ok := typeNames[t]; ok {
		return name
	}
	return "TYPE_UNKNOWN_0x" + hexByte(t)
}

// Capability flags (subset relevant to decoding).
const (
	CapLongPassword         uint32 = 0x00000001
	CapFoundRows            uint32 = 0x00000002
	CapLongFlag             uint32 = 0x00000004
	CapConnectWithDB        uint32 = 0x00000008
	CapProtocol41           uint32 = 0x00000200
	CapTransactions         uint32 = 0x00002000
	CapSecureConnection     uint32 = 0x00008000
	CapMultiStatements      uint32 = 0x00010000
	CapMultiResults         uint32 = 0x00020000
	CapPSMultiResults       uint32 = 0x00040000
	CapPluginAuth           uint32 = 0x00080000
	CapConnectAttrs         uint32 = 0x00100000
	CapPluginAuthLenencData uint32 = 0x00200000
	CapDeprecateEOF         uint32 = 0x01000000
	CapSessionTrack         uint32 = 0x00800000
)

// Status flags.
const (
	StatusInTrans          uint16 = 0x0001
	StatusAutocommit       uint16 = 0x0002
	StatusMoreResultsExist uint16 = 0x0008
	StatusNoBackslashEsc   uint16 = 0x0020
	StatusSessionState     uint16 = 0x4000
)

// reader is a bounds-checked little-endian cursor over a packet payload.
type reader struct {
	b   []byte
	pos int
}

func newReader(b []byte) *reader { return &reader{b: b} }

func (r *reader) remaining() int { return len(r.b) - r.pos }

func (r *reader) byteAt() (byte, error) {
	if r.pos >= len(r.b) {
		return 0, ErrShort
	}
	v := r.b[r.pos]
	r.pos++
	return v, nil
}

func (r *reader) u16() (uint16, error) {
	if r.pos+2 > len(r.b) {
		return 0, ErrShort
	}
	v := binary.LittleEndian.Uint16(r.b[r.pos:])
	r.pos += 2
	return v, nil
}

func (r *reader) u24() (uint32, error) {
	if r.pos+3 > len(r.b) {
		return 0, ErrShort
	}
	v := uint32(r.b[r.pos]) | uint32(r.b[r.pos+1])<<8 | uint32(r.b[r.pos+2])<<16
	r.pos += 3
	return v, nil
}

func (r *reader) u32() (uint32, error) {
	if r.pos+4 > len(r.b) {
		return 0, ErrShort
	}
	v := binary.LittleEndian.Uint32(r.b[r.pos:])
	r.pos += 4
	return v, nil
}

func (r *reader) u64() (uint64, error) {
	if r.pos+8 > len(r.b) {
		return 0, ErrShort
	}
	v := binary.LittleEndian.Uint64(r.b[r.pos:])
	r.pos += 8
	return v, nil
}

func (r *reader) fixed(n int) ([]byte, error) {
	if n < 0 || r.pos+n > len(r.b) {
		return nil, ErrShort
	}
	v := r.b[r.pos : r.pos+n]
	r.pos += n
	return v, nil
}

// nulString reads a NUL-terminated string. The returned slice aliases r.b.
func (r *reader) nulString() ([]byte, error) {
	start := r.pos
	for r.pos < len(r.b) && r.b[r.pos] != 0 {
		r.pos++
	}
	if r.pos >= len(r.b) {
		return nil, ErrShort
	}
	s := r.b[start:r.pos]
	r.pos++ // skip NUL
	return s, nil
}

// lenEncInt reads a length-encoded integer per the MySQL spec.
func (r *reader) lenEncInt() (uint64, error) {
	b, err := r.byteAt()
	if err != nil {
		return 0, err
	}
	switch {
	case b < 0xfb:
		return uint64(b), nil
	case b == 0xfb:
		return 0, ErrNullMarker
	case b == 0xfc:
		v, err := r.u16()
		return uint64(v), err
	case b == 0xfd:
		v, err := r.u24()
		return uint64(v), err
	case b == 0xfe:
		return r.u64()
	default: // 0xff is reserved (and clashes with ERR marker)
		return 0, ErrBadLenEnc
	}
}

// lenEncBytes reads a length-encoded string. A NULL marker (0xfb) returns
// nil, true, nil. The returned slice aliases r.b.
func (r *reader) lenEncBytes() (v []byte, isNull bool, err error) {
	n, err := r.lenEncInt()
	if err == ErrNullMarker {
		return nil, true, nil
	}
	if err != nil {
		return nil, false, err
	}
	if n > uint64(r.remaining()) {
		return nil, false, ErrShort
	}
	v = r.b[r.pos : r.pos+int(n)]
	r.pos += int(n)
	return v, false, nil
}

// ErrShort is returned when a payload ends before a field can be read.
var (
	ErrShort      = &wireError{"short payload"}
	ErrNullMarker = &wireError{"length-encoded NULL marker"}
	ErrBadLenEnc  = &wireError{"invalid length-encoded integer marker 0xff"}
)

type wireError struct{ msg string }

func (e *wireError) Error() string { return "mysqlproto wire: " + e.msg }
