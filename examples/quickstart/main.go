// Command quickstart demonstrates the mysqlproto streaming API: build a small
// result-set byte stream, feed it byte-by-byte through the parser, and print
// the ordered columns and rows.
package main

import (
	"fmt"

	mysqlproto "mysqlproto"
)

func main() {
	cols := []mysqlproto.ColSpec{
		mysqlproto.DefaultCol("id", mysqlproto.TypeLong),
		mysqlproto.DefaultCol("name", mysqlproto.TypeVarString),
	}
	rows := []mysqlproto.Row{{Values: []mysqlproto.Field{
		{Data: []byte("1")},
		{Data: []byte("alice")},
	}}}
	stream := mysqlproto.BuildResultSetBytes(cols, rows, 1, false, mysqlproto.StatusAutocommit)

	rec, err := mysqlproto.RunChunkedResultSet(stream, mysqlproto.ChunkByte, 0, 0)
	if err != nil {
		panic(err)
	}
	names, dataRows := rec.RowSignature()
	fmt.Println("columns (wire order):", names)
	for _, row := range dataRows {
		fmt.Println("row:", row)
	}
	fmt.Printf("packets=%d EOFs=%d\n", len(rec.Bounds), len(rec.EOFs))
}
