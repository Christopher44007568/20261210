package mysqlproto

// rowFieldEmitter receives one decoded row field. For the zero-copy fast path
// data may alias the caller's input chunk and is only valid for the duration
// of the call; the materialized adapter copies it.
type rowFieldEmitter func(col int, isNull bool, data []byte)

// rowDecodeState is the incremental state of one result-set row parser.
type rowDecodeState int

const (
	rowPrefixFirst rowDecodeState = iota // reading the first length-prefix byte
	rowPrefixRest                        // gathering marker-defined prefix bytes
	rowContent                           // gathering field content bytes
)

// rowDecoder decodes one row's length-encoded field stream incrementally across
// arbitrary payload chunks. It never stores a row history: completed fields
// are handed to the emitter and the decoder is discarded after the row.
type rowDecoder struct {
	ncol int
	emit rowFieldEmitter
	idx  int

	state   rowDecodeState
	marker  byte
	prefix  []byte // gathered prefix bytes after a 0xfc/0xfd/0xfe marker
	pfxNeed int

	length uint64 // current field content length
	remain uint64 // content bytes still to gather
	cur    []byte // accumulated content when a field spans chunks

	done bool
}

func newRowDecoder(ncol int, emit rowFieldEmitter) *rowDecoder {
	return &rowDecoder{ncol: ncol, emit: emit}
}

// reset reinitializes the decoder for a new row while retaining its prefix
// buffer capacity.
func (d *rowDecoder) reset(ncol int) {
	d.ncol = ncol
	d.idx = 0
	d.state = rowPrefixFirst
	d.marker = 0
	d.pfxNeed = 0
	d.length = 0
	d.remain = 0
	d.cur = nil
	d.done = false
	// d.prefix is retained (its length is managed via slicing in feed).
	d.prefix = d.prefix[:0]
}

// feed consumes one payload chunk of the row packet.
func (d *rowDecoder) feed(chunk []byte) *Error {
	for len(chunk) > 0 && !d.done {
		switch d.state {
		case rowPrefixFirst:
			b := chunk[0]
			chunk = chunk[1:]
			switch {
			case b < 0xfb:
				d.length = uint64(b)
				d.remain = d.length
				d.cur = nil
				d.state = rowContent
				if d.remain == 0 {
					d.emitField(nil)
				}
			case b == 0xfb:
				d.emit(d.idx, true, nil)
				d.idx++
				d.checkComplete()
			case b == 0xfc:
				d.marker = b
				d.prefix = d.prefix[:0]
				d.pfxNeed = 2
				d.state = rowPrefixRest
			case b == 0xfd:
				d.marker = b
				d.prefix = d.prefix[:0]
				d.pfxNeed = 3
				d.state = rowPrefixRest
			case b == 0xfe:
				d.marker = b
				d.prefix = d.prefix[:0]
				d.pfxNeed = 8
				d.state = rowPrefixRest
			default:
				return newError(CodeProtocol, 0, 0, "invalid row length-encoded marker 0x%02x", b)
			}

		case rowPrefixRest:
			take := d.pfxNeed
			if take > len(chunk) {
				take = len(chunk)
			}
			d.prefix = append(d.prefix, chunk[:take]...)
			chunk = chunk[take:]
			d.pfxNeed -= take
			if d.pfxNeed > 0 {
				continue
			}
			var n uint64
			switch d.marker {
			case 0xfc:
				n = uint64(d.prefix[0]) | uint64(d.prefix[1])<<8
			case 0xfd:
				n = uint64(d.prefix[0]) | uint64(d.prefix[1])<<8 | uint64(d.prefix[2])<<16
			case 0xfe:
				for i := 0; i < 8; i++ {
					n |= uint64(d.prefix[i]) << (8 * i)
				}
			}
			d.length = n
			d.remain = n
			d.cur = nil
			d.state = rowContent
			if d.remain == 0 {
				d.emitField(nil)
			}

		case rowContent:
			take := int(d.remain)
			if take > len(chunk) {
				take = len(chunk)
			}
			if take > 0 {
				if d.cur == nil && uint64(take) == d.remain {
					// Whole field fits in this chunk: zero-copy view.
					field := chunk[:take]
					chunk = chunk[take:]
					d.remain = 0
					d.emitField(field)
				} else {
					d.cur = append(d.cur, chunk[:take]...)
					chunk = chunk[take:]
					d.remain -= uint64(take)
					if d.remain == 0 {
						d.emitField(d.cur)
					}
				}
			}
		}
	}
	return nil
}

// emitField dispatches a completed non-NULL field and advances the column index.
func (d *rowDecoder) emitField(data []byte) {
	d.emit(d.idx, false, data)
	d.cur = nil
	d.idx++
	d.state = rowPrefixFirst
	d.checkComplete()
}

func (d *rowDecoder) checkComplete() {
	if d.idx >= d.ncol {
		d.done = true
	}
}

// decodeRowContiguous strict-decodes a complete contiguous row payload into a
// Row, preserving column order and requiring exact consumption.
func decodeRowContiguous(payload []byte, ncol int) *Row {
	row := &Row{Values: make([]Field, 0, ncol)}
	d := newRowDecoder(ncol, func(col int, null bool, data []byte) {
		if null {
			row.Values = append(row.Values, Field{Null: true})
			return
		}
		cp := append([]byte(nil), data...)
		row.Values = append(row.Values, Field{Data: cp})
	})
	if e := d.feed(payload); e != nil {
		return nil
	}
	if !d.done {
		return nil
	}
	r := newReader(payload)
	for i := 0; i < ncol; i++ {
		if _, _, err := r.lenEncBytes(); err != nil {
			return nil
		}
	}
	if r.pos != len(payload) {
		return nil
	}
	if len(row.Values) != ncol {
		return nil
	}
	return row
}
