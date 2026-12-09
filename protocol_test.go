package thriftcompact

import (
	"bytes"
	"testing"
)

func TestAllScalarTypesAndContainerBooleans(t *testing.T) {
	w := NewWireWriter()
	w.MessageBegin("Types", MessageReply, 9)

	last := 0
	last = w.FieldHeader(1, WireList, last)
	w.ListBegin(WireBool, 4)
	w.StandaloneBool(true)
	w.StandaloneBool(false)
	w.StandaloneBool(true)
	w.StandaloneBool(false)

	last = w.FieldHeader(2, WireMap, last)
	w.MapBegin(WireBinary, WireBool, 2)
	w.String("enabled")
	w.StandaloneBool(true)
	w.String("disabled")
	w.StandaloneBool(false)

	last = w.BoolField(3, true, last)
	last = w.FieldHeader(4, WireByte, last)
	w.Byte(-7)
	last = w.FieldHeader(5, WireI16, last)
	w.I16(-123)
	last = w.FieldHeader(6, WireI32, last)
	w.I32(-123456)
	last = w.FieldHeader(7, WireI64, last)
	w.I64(-123456789012)
	last = w.FieldHeader(8, WireDouble, last)
	w.Double(2.5)
	last = w.FieldHeader(9, WireUUID, last)
	var uuid [16]byte
	for i := range uuid {
		uuid[i] = byte(0x10 + i)
	}
	w.UUID(uuid)
	w.Stop()
	data := w.Bytes()

	message, err := DecodeMessage(data, nil)
	if err != nil {
		t.Fatal(err)
	}
	root := message.Root
	boolList := scalarNode(t, root, 1)
	if boolList.Kind != NodeList || len(boolList.Items) != 4 {
		t.Fatalf("bool list=%+v", boolList)
	}
	wantBools := []bool{true, false, true, false}
	for i, want := range wantBools {
		if boolList.Items[i].Bool != want {
			t.Fatalf("bool[%d]=%v want %v", i, boolList.Items[i].Bool, want)
		}
	}
	boolMap := scalarNode(t, root, 2)
	if len(boolMap.Entries) != 2 ||
		string(boolMap.Entries[0].Key.Bytes) != "enabled" || boolMap.Entries[0].Value.Bool != true ||
		string(boolMap.Entries[1].Key.Bytes) != "disabled" || boolMap.Entries[1].Value.Bool != false {
		t.Fatalf("bool map=%+v", boolMap.Entries)
	}
	if !scalarNode(t, root, 3).Bool {
		t.Fatal("field bool should be true")
	}
	checks := []struct {
		id   int
		want int64
	}{
		{4, -7}, {5, -123}, {6, -123456}, {7, -123456789012},
	}
	for _, check := range checks {
		if got := scalarNode(t, root, check.id).Int; got != check.want {
			t.Fatalf("field %d=%d want %d", check.id, got, check.want)
		}
	}
	if got := scalarNode(t, root, 8).Float; got != 2.5 {
		t.Fatalf("double=%v", got)
	}
	uuidNode := scalarNode(t, root, 9)
	if !bytes.Equal(uuidNode.Bytes, uuid[:]) {
		t.Fatalf("uuid=%x want %x", uuidNode.Bytes, uuid)
	}

	whole, err := RunCanonicalChunked(data, ChunkConfig{Mode: ChunkWhole})
	if err != nil {
		t.Fatal(err)
	}
	byteTrace, err := RunCanonicalChunked(data, ChunkConfig{Mode: ChunkByte})
	if err != nil {
		t.Fatal(err)
	}
	if byteTrace.Canonical() != whole.Canonical() {
		t.Fatalf("scalar chunk trace mismatch:\n%s", firstCanonicalDiff(whole.Canonical(), byteTrace.Canonical()))
	}
}
