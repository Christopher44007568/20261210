package mysqlproto

// CountHandler is a minimal RowFieldHandler that retains no row data: it
// counts rows/fields/NULLs and sums decoded field bytes. It is the canonical
// high-throughput consumer for the performance gate (the parser still fully
// decodes every length prefix and field boundary in column order).
type CountHandler struct {
	NopHandler
	Rows      int64
	Fields    int64
	Nulls     int64
	DataBytes int64
}

// NewCountHandler returns a zero counter sink.
func NewCountHandler() *CountHandler { return &CountHandler{} }

func (c *CountHandler) OnRowBegin(m PacketMeta, ncol int) {}

func (c *CountHandler) OnRowField(m PacketMeta, col int, isNull bool, data []byte) {
	c.Fields++
	if isNull {
		c.Nulls++
		return
	}
	c.DataBytes += int64(len(data))
}

func (c *CountHandler) OnRowEnd(m PacketMeta) { c.Rows++ }
