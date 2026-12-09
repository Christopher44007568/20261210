package mysqlproto

import "hash/crc32"

var (
	digestColPrefix = []byte("COL:")
	digestNulSep    = []byte("N;")
	digestFieldSep  = []byte{';'}
	digestRowEnd    = []byte("R\n")
	digestZero      = []byte{0}
)

// DigestHandler is a RowFieldHandler that retains no rows: it folds the
// ordered column names and every row field into an order-sensitive CRC-32
// using zero-copy field views. It is used by the throughput/memory benchmark
// and for large-stream chunking equivalence.
type DigestHandler struct {
	NopHandler
	h       hash32
	Columns int64
	Rows    int64
}

type hash32 interface {
	Write(p []byte) (int, error)
	Sum32() uint32
}

// NewDigestHandler creates a CRC-32 (IEEE) digest sink.
func NewDigestHandler() *DigestHandler {
	return &DigestHandler{h: crc32.NewIEEE()}
}

// Sum returns the accumulated digest.
func (d *DigestHandler) Sum() uint32 { return d.h.Sum32() }

func (d *DigestHandler) OnColumn(c *ColumnDef, index int, m PacketMeta) {
	d.Columns++
	d.h.Write(digestColPrefix)
	d.h.Write(c.Name)
	d.h.Write(digestZero)
}

func (d *DigestHandler) OnRowBegin(m PacketMeta, ncol int) {}

func (d *DigestHandler) OnRowField(m PacketMeta, col int, isNull bool, data []byte) {
	if isNull {
		d.h.Write(digestNulSep)
		return
	}
	d.h.Write(data)
	d.h.Write(digestFieldSep)
}

func (d *DigestHandler) OnRowEnd(m PacketMeta) {
	d.Rows++
	d.h.Write(digestRowEnd)
}
