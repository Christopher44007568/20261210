package thriftcompact

import "fmt"

// BuildBulkMessage encodes a throughput-oriented but still deeply nested
// message: primitives, booleans, strings, sets, maps and a list of struct
// records, each containing a double list and a string map plus a large binary
// payload.
func BuildBulkMessage() []byte {
	w := NewWireWriter()
	w.MessageBegin("BulkBatch", MessageCall, 7)

	last := 0
	last = w.FieldHeader(1, WireI64, last)
	w.I64(20261210001)
	last = w.BoolField(2, true, last)
	last = w.FieldHeader(3, WireSet, last)
	w.SetBegin(WireBinary, 4)
	w.String("north")
	w.String("south")
	w.String("east")
	w.String("west")

	last = w.FieldHeader(4, WireList, last)
	w.ListBegin(WireStruct, 64)
	for i := 0; i < 64; i++ {
		encodeBulkRecord(w, i)
	}

	last = w.FieldHeader(5, WireBinary, last)
	payload := make([]byte, 16<<10)
	for i := range payload {
		payload[i] = byte(i*31 + (i >> 8))
	}
	w.Binary(payload)
	w.Stop() // BulkBatch
	return w.Bytes()
}

func encodeBulkRecord(w *WireWriter, index int) {
	last := 0
	last = w.FieldHeader(1, WireI64, last)
	w.I64(int64(500000 + index))
	last = w.BoolField(2, index%2 == 0, last)
	last = w.FieldHeader(3, WireDouble, last)
	w.Double(float64(index)*0.5 + 0.25)
	last = w.FieldHeader(4, WireBinary, last)
	w.String(fmt.Sprintf("record-%04d", index))

	last = w.FieldHeader(5, WireList, last)
	w.ListBegin(WireDouble, 4)
	w.Double(float64(index))
	w.Double(float64(index + 1))
	w.Double(float64(index + 2))
	w.Double(float64(index + 3))

	last = w.FieldHeader(6, WireMap, last)
	w.MapBegin(WireBinary, WireBinary, 2)
	w.String("zone")
	w.String(fmt.Sprintf("z%02d", index%16))
	w.String("shard")
	w.String(fmt.Sprintf("s%02d", index%8))
	w.Stop() // BulkRecord
}

// BuildBulkStream concatenates whole bulk messages until targetBytes.
func BuildBulkStream(targetBytes int) ([]byte, int) {
	message := BuildBulkMessage()
	if targetBytes <= 0 || len(message) >= targetBytes {
		return append([]byte(nil), message...), 1
	}
	count := (targetBytes + len(message) - 1) / len(message)
	stream := make([]byte, 0, count*len(message))
	for i := 0; i < count; i++ {
		stream = append(stream, message...)
	}
	return stream, count
}
