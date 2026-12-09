package jclass_test

import (
	"encoding/binary"
	"encoding/json"
	"io"
	"testing"

	jclass "github.com/jclassstream/jclass"
)

type chunkReader struct {
	data []byte
	pos  int
	max  int
}

func (r *chunkReader) Read(p []byte) (int, error) {
	if r.pos >= len(r.data) {
		return 0, io.EOF
	}
	limit := len(p)
	if r.max > 0 && r.max < limit {
		limit = r.max
	}
	remaining := len(r.data) - r.pos
	if limit > remaining {
		limit = remaining
	}
	copy(p[:limit], r.data[r.pos:r.pos+limit])
	r.pos += limit
	return limit, nil
}

func canonicalReport(t *testing.T, report *jclass.Report) string {
	t.Helper()
	data, err := json.Marshal(report)
	if err != nil {
		t.Fatalf("marshal report: %v", err)
	}
	return string(data)
}

func requireParseOK(t *testing.T, report *jclass.Report, err error) *jclass.Report {
	t.Helper()
	if err != nil {
		if pe, ok := jclass.AsParseError(err); ok {
			t.Fatalf("unexpected parse error %s at %d: %s", pe.Code, pe.Offset, pe.Message)
		}
		t.Fatalf("unexpected error: %v", err)
	}
	if report == nil {
		t.Fatal("nil report")
	}
	if report.Error != nil {
		t.Fatalf("report contains error %+v", report.Error)
	}
	return report
}

func methodByName(report *jclass.Report, name string) *jclass.Member {
	for _, method := range report.Methods {
		if method.Name == name {
			return method
		}
	}
	return nil
}

func attributeByName(attributes []*jclass.Attribute, name string) *jclass.Attribute {
	for _, attribute := range attributes {
		if attribute.Name == name {
			return attribute
		}
	}
	return nil
}

func checkReferenceOffsets(t *testing.T, data []byte, report *jclass.Report) {
	t.Helper()
	if len(report.References) == 0 {
		t.Fatal("expected references")
	}
	for i, reference := range report.References {
		if reference.ID != i+1 {
			t.Fatalf("reference IDs not contiguous at %d: id=%d", i, reference.ID)
		}
		width := reference.Width
		if width == 0 {
			width = 2
		}
		if reference.Offset < 0 || reference.Offset+int64(width) > int64(len(data)) {
			t.Fatalf("reference %d offset %d width %d outside file %d", reference.ID, reference.Offset, width, len(data))
		}
		var actual uint16
		if width == 1 {
			actual = uint16(data[reference.Offset])
		} else {
			actual = binary.BigEndian.Uint16(data[reference.Offset:])
		}
		if actual != reference.Index {
			t.Fatalf("reference %d (%s) at offset %d has index %d but bytes contain %d",
				reference.ID, reference.Path, reference.Offset, reference.Index, actual)
		}
	}
}
