package thriftcompact

import "unsafe"

type parserPhase int

const (
	phaseEnvelope parserPhase = iota
	phaseBody
	phaseDone
)

type frameKind uint8

const (
	frameStruct frameKind = iota
	frameList
	frameSet
	frameMap
)

type mapPhase uint8

const (
	mapKeyPhase mapPhase = iota
	mapValuePhase
)

type mapChildSlot uint8

const (
	mapChildNone mapChildSlot = iota
	mapChildKey
	mapChildValue
)

// activeField tracks the field whose value is currently being decoded. The
// field start event has already been emitted; FieldEnd is emitted when the
// scalar value or nested composite frame completes.
type activeField struct {
	info FieldInfo
	typ  WireType
	ref  *TypeRef
}

// frame is one open Struct/List/Set/Map. The parser never stores container
// elements or historical events here; counts are only progress counters.
type frame struct {
	kind frameKind

	// Struct state.
	schema      *StructSchema
	typeName    string
	lastFieldID int
	hasActive   bool
	active      activeField

	// List/Set state.
	elemType    WireType
	elemRef     *TypeRef
	count       int
	remaining   int
	index       int
	childActive bool

	// Map state.
	keyType   WireType
	valueType WireType
	keyRef    *TypeRef
	valueRef  *TypeRef
	mapCount  int
	mapIndex  int
	mapPhase  mapPhase
	mapChild  mapChildSlot
}

func (f *frame) currentWireType() WireType {
	if f == nil {
		return WireStop
	}
	switch f.kind {
	case frameStruct:
		if f.hasActive {
			return f.active.typ
		}
		return WireStruct
	case frameList, frameSet:
		return f.elemType
	case frameMap:
		if f.mapPhase == mapKeyPhase {
			return f.keyType
		}
		return f.valueType
	default:
		return WireStop
	}
}

// Stats contains observable parser counters.
type Stats struct {
	Bytes      int64
	Messages   int64
	Events     uint64
	Fields     int64
	Containers int64
	Values     int64
	Errors     int64
}

// MemoryBytes reports parser-owned reusable state. Event objects retained by a
// caller and caller-supplied input slices are excluded.
func (p *Parser) MemoryBytes() int64 {
	var n int64
	n += int64(cap(p.buf))
	n += int64(cap(p.stack)) * int64(unsafe.Sizeof(frame{}))
	return n + int64(unsafe.Sizeof(Parser{}))
}

// Stats returns a copy of parser counters.
func (p *Parser) Stats() Stats { return p.stats }

// Err returns the terminal parse error, if any.
func (p *Parser) Err() error {
	if p.err == nil {
		return nil
	}
	return p.err
}
