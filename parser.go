package thriftcompact

import (
	"fmt"
	"math"
)

// Parser is a push-style, chunk-incremental Thrift Compact event parser.
//
// A Parser is not safe for concurrent use. Feed/FeedTo may be called with
// arbitrarily small chunks; all observable events and absolute error offsets
// are independent of chunk boundaries. The parser keeps only a small unconsumed
// tail and O(depth) container progress state; it does not accumulate message
// history or completed containers.
type Parser struct {
	cfg  Config
	sink Handler

	buf   []byte
	pos   int
	base  int64
	total int64

	seq   uint64
	stack []frame
	phase parserPhase
	event Event

	binaryRole  ValueRole
	binaryIndex int
	binaryLeft  int
	binaryStart int64

	messageCount int
	err          *ParseError
	stats        Stats
}

// NewParser creates a parser with safe defaults.
func NewParser(cfg Config) *Parser {
	cfg = cfg.defaults()
	if cfg.Schema != nil {
		cfg.Schema.Prepare()
	}
	return &Parser{
		cfg:   cfg,
		sink:  cfg.Handler,
		phase: phaseEnvelope,
	}
}

// Feed injects one arbitrary chunk and returns all events produced by this call.
// Byte slices in returned events are copied and remain owned by the caller.
func (p *Parser) Feed(data []byte) ([]Event, error) {
	oldSink := p.sink
	events := make([]Event, 0)
	p.sink = HandlerFunc(func(e *Event) {
		copied := *e
		if len(e.Value.Bytes) > 0 {
			copied.Value.Bytes = cloneBytes(e.Value.Bytes)
		}
		events = append(events, copied)
	})
	defer func() { p.sink = oldSink }()

	if err := p.feed(data); err != nil {
		return events, err
	}
	return events, nil
}

// FeedTo injects one chunk and delivers events directly to h. Event byte slices
// may reference parser memory and are valid only during the OnEvent call.
func (p *Parser) FeedTo(data []byte, h Handler) error {
	if h == nil {
		h = NopHandler{}
	}
	oldSink := p.sink
	p.sink = h
	defer func() { p.sink = oldSink }()
	return p.feed(data)
}

// Finish validates that the stream ended at a complete message boundary.
func (p *Parser) Finish() error {
	if p.err != nil {
		return p.err
	}
	if p.phase == phaseDone {
		if len(p.buf) > 0 {
			return p.failAt(ErrTrailingBytes, p.base, 0, 0, "unexpected bytes after the first Compact message")
		}
		return nil
	}
	if p.messageCount == 0 {
		return p.fail(ErrTruncated, p.total, "no complete Compact message before end of input")
	}
	if p.phase == phaseEnvelope && len(p.stack) == 0 && p.binaryLeft == 0 && len(p.buf) == 0 {
		return nil
	}
	return p.fail(ErrTruncated, p.total, "input ended in the middle of a Compact message")
}

func (p *Parser) feed(data []byte) error {
	if p.err != nil {
		return p.err
	}
	p.stats.Bytes += int64(len(data))
	p.total += int64(len(data))
	if len(data) > 0 {
		p.buf = append(p.buf, data...)
	}
	if p.phase == phaseDone && len(p.buf) > 0 {
		p.err = p.failAt(ErrTrailingBytes, p.base, 0, 0, "unexpected bytes after the first Compact message")
		p.stats.Errors++
		return p.err
	}
	if pe := p.run(); pe != nil {
		p.err = pe
		p.stats.Errors++
		return pe
	}
	p.compact()
	return nil
}

func (p *Parser) run() *ParseError {
	for {
		if p.err != nil {
			return p.err
		}
		if p.binaryLeft > 0 {
			done, pe := p.resumeBinary()
			if pe != nil {
				return pe
			}
			if !done {
				return nil
			}
			continue
		}
		switch p.phase {
		case phaseEnvelope:
			done, pe := p.readMessageBegin()
			if pe != nil {
				return pe
			}
			if !done {
				return nil
			}
		case phaseBody:
			if len(p.stack) == 0 {
				p.phase = phaseEnvelope
				continue
			}
			done, pe := p.stepTop()
			if pe != nil {
				return pe
			}
			if !done {
				return nil
			}
		case phaseDone:
			return nil
		}
	}
}

func (p *Parser) compact() {
	if p.pos <= 0 {
		return
	}
	remaining := p.buf[p.pos:]
	p.base += int64(p.pos)
	if len(remaining) == 0 {
		p.buf = p.buf[:0]
	} else {
		copy(p.buf, remaining)
		p.buf = p.buf[:len(remaining)]
	}
	p.pos = 0
}

func (p *Parser) abs(pos int) int64 { return p.base + int64(pos) }

func (p *Parser) beginEvent(t EventType, start, end int, depth int) *Event {
	return p.beginEventAt(t, p.abs(start), p.abs(end), depth)
}

func (p *Parser) beginEventAt(t EventType, offset, end int64, depth int) *Event {
	p.event = Event{}
	p.event.Type = t
	p.event.Offset = offset
	p.event.EndOffset = end
	p.event.Depth = depth
	return &p.event
}

func (p *Parser) commitEvent() {
	p.event.Seq = p.seq
	p.seq++
	p.sink.OnEvent(&p.event)
	p.stats.Events++
	switch p.event.Type {
	case EventMessageBegin:
		p.stats.Messages++
	case EventFieldStart:
		p.stats.Fields++
	case EventListStart, EventSetStart, EventMapStart, EventStructStart:
		p.stats.Containers++
	case EventValue:
		p.stats.Values++
	}
}

func (p *Parser) emitValue(t WireType, role ValueRole, index int, v Value, start, end int) {
	e := p.beginEvent(EventValue, start, end, len(p.stack))
	e.Role = role
	e.Index = index
	e.Value = v
	e.Value.Type = t
	p.commitEvent()
}

func (p *Parser) emitFieldEnd(info FieldInfo, pos int) {
	e := p.beginEvent(EventFieldEnd, pos, pos, len(p.stack))
	e.FieldID = info.ID
	e.Field = info
	p.commitEvent()
}

func (p *Parser) pushFrame(f frame) *ParseError {
	if len(p.stack) >= p.cfg.MaxDepth {
		return p.fail(ErrDepthLimit, p.abs(p.pos), fmt.Sprintf("maximum nesting depth %d exceeded", p.cfg.MaxDepth))
	}
	p.stack = append(p.stack, f)
	return nil
}

func (p *Parser) topFrame() *frame {
	if len(p.stack) == 0 {
		return nil
	}
	return &p.stack[len(p.stack)-1]
}

func (p *Parser) topStruct() *frame {
	for i := len(p.stack) - 1; i >= 0; i-- {
		if p.stack[i].kind == frameStruct {
			return &p.stack[i]
		}
	}
	return nil
}

func (p *Parser) readMessageBegin() (bool, *ParseError) {
	buf := p.buf
	pos := p.pos
	start := pos
	if len(buf)-pos < 2 {
		return false, nil
	}
	if buf[pos] != 0x82 {
		return false, p.failAt(ErrProtocolID, p.abs(pos), 0, 0,
			fmt.Sprintf("expected Compact protocol id 0x82 but got 0x%02x", buf[pos]))
	}
	versionAndType := buf[pos+1]
	version := versionAndType & 0x1f
	if version != 1 {
		return false, p.failAt(ErrVersion, p.abs(pos+1), 0, 0,
			fmt.Sprintf("expected Compact version 1 but got %d", version))
	}
	messageType := MessageType((versionAndType >> 5) & 0x07)
	if messageType < MessageCall || messageType > MessageOneway {
		return false, p.failAt(ErrMessageType, p.abs(pos+1), 0, 0,
			fmt.Sprintf("invalid Compact message type %d", messageType))
	}

	seqDecode := decodeVarint(buf, pos+2, 5)
	if !seqDecode.Complete {
		return false, nil
	}
	if seqDecode.Overflow {
		return false, p.failAt(ErrVarintOverflow, p.abs(pos+2+seqDecode.BadOffset), 0, 0, "message sequence varint is too long")
	}
	seqEnd := pos + 2 + seqDecode.N

	nameDecode := decodeVarint(buf, seqEnd, 5)
	if !nameDecode.Complete {
		return false, nil
	}
	if nameDecode.Overflow {
		return false, p.failAt(ErrVarintOverflow, p.abs(seqEnd+nameDecode.BadOffset), 0, 0, "message name length varint is too long")
	}
	nameLen := int(nameDecode.Value)
	nameStart := seqEnd + nameDecode.N
	nameEnd := nameStart + nameLen
	if nameLen < 0 || nameEnd > len(buf) {
		return false, nil
	}

	p.pos = nameEnd
	info := MessageInfo{
		Name:  string(buf[nameStart:nameEnd]),
		Type:  messageType,
		SeqID: int32(seqDecode.Value),
	}
	rootSchema := p.cfg.Schema.RootForMessage(info.Name, info.Type)
	if rootSchema != nil {
		info.SchemaRef = rootSchema.Qualified()
	}
	messageEvent := p.beginEvent(EventMessageBegin, start, p.pos, 0)
	messageEvent.Message = info
	p.commitEvent()
	p.messageCount++

	root := frame{kind: frameStruct, schema: rootSchema, typeName: info.SchemaRef}
	if pe := p.pushFrame(root); pe != nil {
		return false, pe
	}
	rootStructEvent := p.beginEvent(EventStructStart, start, p.pos, len(p.stack))
	rootStructEvent.Container = ContainerInfo{WireType: WireStruct, TypeName: info.SchemaRef}
	p.commitEvent()
	p.phase = phaseBody
	return true, nil
}

func (p *Parser) stepTop() (bool, *ParseError) {
	f := p.topFrame()
	switch f.kind {
	case frameStruct:
		return p.stepStruct()
	case frameList:
		return p.stepCollection(RoleListElement)
	case frameSet:
		return p.stepCollection(RoleSetElement)
	case frameMap:
		return p.stepMap()
	default:
		return false, p.fail(ErrInvalidWireType, p.abs(p.pos), "unknown parser frame")
	}
}

func (p *Parser) stepStruct() (bool, *ParseError) {
	f := p.topFrame()
	if f == nil {
		return false, p.fail(ErrParserTerminal, p.abs(p.pos), "missing struct frame")
	}
	if f.hasActive {
		active := f.active
		if isScalarWireType(active.typ) {
			return p.parseScalar(active.typ, RoleField, 0)
		}
		return p.beginComposite(active.typ, active.ref)
	}
	if p.pos >= len(p.buf) {
		return false, nil
	}
	headerStart := p.pos
	rawHeader := p.buf[p.pos]

	if WireType(rawHeader) == WireStop {
		p.pos++
		return true, p.closeTop(headerStart)
	}
	rawType := WireType(rawHeader & 0x0f)
	wireType, valid := normalizeWireType(rawType)
	if !valid {
		return false, p.failAt(ErrInvalidWireType, p.abs(headerStart), rawType, 0,
			fmt.Sprintf("unsupported Compact field type nibble 0x%x", rawType))
	}

	delta := int(rawHeader >> 4)
	fieldID := 0
	headerLen := 1
	if delta != 0 {
		fieldID = f.lastFieldID + delta
	} else {
		idDecode := decodeVarint(p.buf, p.pos+1, 5)
		if !idDecode.Complete {
			return false, nil
		}
		if idDecode.Overflow {
			return false, p.failAt(ErrVarintOverflow, p.abs(p.pos+1+idDecode.BadOffset), wireType, 0, "field id varint is too long")
		}
		fieldID = int(zigzag32(idDecode.Value))
		headerLen = 1 + idDecode.N
	}
	if fieldID < -32768 || fieldID > 32767 {
		return false, p.failAt(ErrInvalidFieldID, p.abs(headerStart), wireType, fieldID, "field id is outside Thrift i16 range")
	}

	p.pos += headerLen
	f.lastFieldID = fieldID

	var fieldSchema *FieldSchema
	var typeRef *TypeRef
	if f.schema != nil {
		fieldSchema = f.schema.Fields[fieldID]
	}
	info := FieldInfo{
		ID:       fieldID,
		WireType: wireType,
		Known:    fieldSchema != nil,
	}
	if fieldSchema != nil {
		info.Name = fieldSchema.Name
		if fieldSchema.Type != nil {
			info.TypeName = fieldSchema.Type.Qualified()
			typeRef = fieldSchema.Type
		}
	}
	if rawType == rawBoolTrue || rawType == rawBoolFalse {
		info.Bool = rawType == rawBoolTrue
	}

	fieldEvent := p.beginEvent(EventFieldStart, headerStart, p.pos, len(p.stack))
	fieldEvent.FieldID = fieldID
	fieldEvent.Field = info
	p.commitEvent()

	if wireType == WireBool {
		p.emitValue(WireBool, RoleField, 0, Value{Bool: info.Bool}, headerStart, p.pos)
		p.emitFieldEnd(info, p.pos)
		return true, nil
	}

	f.hasActive = true
	f.active = activeField{info: info, typ: wireType, ref: typeRef}
	if isScalarWireType(wireType) {
		return p.parseScalar(wireType, RoleField, 0)
	}
	return p.beginComposite(wireType, typeRef)
}

func (p *Parser) stepCollection(role ValueRole) (bool, *ParseError) {
	f := p.topFrame()
	if f == nil {
		return false, p.fail(ErrParserTerminal, p.abs(p.pos), "missing collection frame")
	}
	if f.remaining <= 0 {
		return true, p.closeTop(p.pos)
	}
	if isScalarWireType(f.elemType) {
		return p.parseScalar(f.elemType, role, f.index)
	}
	parentIndex := len(p.stack) - 1
	done, pe := p.beginComposite(f.elemType, f.elemRef)
	if pe != nil {
		return false, pe
	}
	if done {
		p.stack[parentIndex].childActive = true
	}
	return done, nil
}

func (p *Parser) stepMap() (bool, *ParseError) {
	f := p.topFrame()
	if f == nil {
		return false, p.fail(ErrParserTerminal, p.abs(p.pos), "missing map frame")
	}
	if f.mapIndex >= f.mapCount {
		return true, p.closeTop(p.pos)
	}
	if f.mapPhase == mapKeyPhase {
		if isScalarWireType(f.keyType) {
			return p.parseScalar(f.keyType, RoleMapKey, f.mapIndex)
		}
		parentIndex := len(p.stack) - 1
		done, pe := p.beginComposite(f.keyType, f.keyRef)
		if pe != nil {
			return false, pe
		}
		if done {
			p.stack[parentIndex].mapChild = mapChildKey
		}
		return done, nil
	}
	if isScalarWireType(f.valueType) {
		return p.parseScalar(f.valueType, RoleMapValue, f.mapIndex)
	}
	parentIndex := len(p.stack) - 1
	done, pe := p.beginComposite(f.valueType, f.valueRef)
	if pe != nil {
		return false, pe
	}
	if done {
		p.stack[parentIndex].mapChild = mapChildValue
	}
	return done, nil
}

func (p *Parser) beginComposite(t WireType, ref *TypeRef) (bool, *ParseError) {
	start := p.pos
	switch t {
	case WireStruct:
		typeName := ref.Qualified()
		schema := p.cfg.Schema.StructFor(ref)
		if pe := p.pushFrame(frame{kind: frameStruct, schema: schema, typeName: typeName}); pe != nil {
			return false, pe
		}
		structEvent := p.beginEvent(EventStructStart, start, p.pos, len(p.stack))
		structEvent.Container = ContainerInfo{WireType: WireStruct, TypeName: typeName}
		p.commitEvent()
		return true, nil

	case WireList, WireSet:
		if p.pos >= len(p.buf) {
			return false, nil
		}
		first := p.buf[p.pos]
		count := int(first >> 4)
		rawElem := WireType(first & 0x0f)
		elemType, valid := normalizeWireType(rawElem)
		if !valid {
			return false, p.failAt(ErrInvalidWireType, p.abs(start), rawElem, 0,
				fmt.Sprintf("unsupported collection element type 0x%x", rawElem))
		}
		headerLen := 1
		if count == 15 {
			d := decodeVarint(p.buf, p.pos+1, 5)
			if !d.Complete {
				return false, nil
			}
			if d.Overflow {
				return false, p.failAt(ErrVarintOverflow, p.abs(p.pos+1+d.BadOffset), t, 0, "collection count varint is too long")
			}
			count = int(d.Value)
			headerLen = 1 + d.N
		}
		p.pos += headerLen

		var elemRef *TypeRef
		if ref != nil && ref.Elem != nil {
			elemRef = ref.Elem
		}
		eventType := EventListStart
		if t == WireSet {
			eventType = EventSetStart
		}
		frameKindValue := frameList
		if t == WireSet {
			frameKindValue = frameSet
		}
		typeName := ref.Qualified()
		containerEvent := p.beginEvent(eventType, start, p.pos, len(p.stack)+1)
		containerEvent.Container = ContainerInfo{
			WireType:    t,
			Count:       count,
			ElementType: elemType,
			TypeName:    typeName,
		}
		p.commitEvent()
		if pe := p.pushFrame(frame{
			kind:      frameKindValue,
			elemType:  elemType,
			elemRef:   elemRef,
			count:     count,
			remaining: count,
			typeName:  typeName,
		}); pe != nil {
			return false, pe
		}
		return true, nil

	case WireMap:
		d := decodeVarint(p.buf, p.pos, 5)
		if !d.Complete {
			return false, nil
		}
		if d.Overflow {
			return false, p.failAt(ErrVarintOverflow, p.abs(p.pos+d.BadOffset), t, 0, "map count varint is too long")
		}
		count := int(d.Value)
		headerLen := d.N
		var keyType, valueType WireType
		var keyOK, valueOK bool
		if count > 0 {
			typePos := p.pos + d.N
			if typePos >= len(p.buf) {
				return false, nil
			}
			typeByte := p.buf[typePos]
			keyType, keyOK = normalizeWireType(WireType(typeByte >> 4))
			valueType, valueOK = normalizeWireType(WireType(typeByte & 0x0f))
			if !keyOK {
				return false, p.failAt(ErrInvalidWireType, p.abs(typePos), WireType(typeByte>>4), 0, "unsupported map key type")
			}
			if !valueOK {
				return false, p.failAt(ErrInvalidWireType, p.abs(typePos), WireType(typeByte&0x0f), 0, "unsupported map value type")
			}
			headerLen++
		}
		p.pos += headerLen

		var keyRef, valueRef *TypeRef
		if ref != nil {
			keyRef = ref.Key
			valueRef = ref.Value
		}
		mapTypeName := ref.Qualified()
		keyTypeName := keyRef.Qualified()
		valueTypeName := valueRef.Qualified()
		mapEvent := p.beginEvent(EventMapStart, start, p.pos, len(p.stack)+1)
		mapEvent.Container = ContainerInfo{
			WireType:      WireMap,
			Count:         count,
			KeyType:       keyType,
			ValueType:     valueType,
			TypeName:      mapTypeName,
			KeyTypeName:   keyTypeName,
			ValueTypeName: valueTypeName,
		}
		p.commitEvent()
		if pe := p.pushFrame(frame{
			kind:      frameMap,
			keyType:   keyType,
			valueType: valueType,
			keyRef:    keyRef,
			valueRef:  valueRef,
			mapCount:  count,
		}); pe != nil {
			return false, pe
		}
		return true, nil

	default:
		return false, p.failAt(ErrInvalidWireType, p.abs(start), t, 0, "type is not a container or struct")
	}
}

func (p *Parser) closeTop(tokenStart int) *ParseError {
	f := p.topFrame()
	if f == nil {
		return p.fail(ErrParserTerminal, p.abs(p.pos), "cannot close empty parser frame stack")
	}
	switch f.kind {
	case frameStruct:
		endEvent := p.beginEvent(EventStructEnd, tokenStart, p.pos, len(p.stack))
		endEvent.Container = ContainerInfo{WireType: WireStruct, TypeName: f.typeName}
		p.commitEvent()
	case frameList:
		endEvent := p.beginEvent(EventListEnd, tokenStart, p.pos, len(p.stack))
		endEvent.Container = ContainerInfo{WireType: WireList, Count: f.count, ElementType: f.elemType, TypeName: f.typeName}
		p.commitEvent()
	case frameSet:
		endEvent := p.beginEvent(EventSetEnd, tokenStart, p.pos, len(p.stack))
		endEvent.Container = ContainerInfo{WireType: WireSet, Count: f.count, ElementType: f.elemType, TypeName: f.typeName}
		p.commitEvent()
	case frameMap:
		endEvent := p.beginEvent(EventMapEnd, tokenStart, p.pos, len(p.stack))
		endEvent.Container = ContainerInfo{WireType: WireMap, Count: f.mapCount, KeyType: f.keyType, ValueType: f.valueType}
		p.commitEvent()
	}

	p.stack = p.stack[:len(p.stack)-1]

	if len(p.stack) > 0 {
		parent := &p.stack[len(p.stack)-1]
		switch parent.kind {
		case frameStruct:
			if parent.hasActive {
				p.emitFieldEnd(parent.active.info, p.pos)
				parent.hasActive = false
			}
		case frameList, frameSet:
			if parent.childActive {
				parent.childActive = false
				parent.remaining--
				parent.index++
			}
		case frameMap:
			switch parent.mapChild {
			case mapChildKey:
				parent.mapChild = mapChildNone
				parent.mapPhase = mapValuePhase
			case mapChildValue:
				parent.mapChild = mapChildNone
				parent.mapIndex++
				parent.mapPhase = mapKeyPhase
			}
		}
		return nil
	}

	p.beginEvent(EventMessageEnd, p.pos, p.pos, 0)
	p.commitEvent()
	p.phase = phaseEnvelope
	if p.cfg.OneMessage {
		p.phase = phaseDone
		if p.pos < len(p.buf) {
			return p.failAt(ErrTrailingBytes, p.abs(p.pos), 0, 0, "unexpected bytes after the first Compact message")
		}
	}
	return nil
}

func (p *Parser) parseScalar(t WireType, role ValueRole, index int) (bool, *ParseError) {
	start := p.pos
	switch t {
	case WireBool:
		if p.pos >= len(p.buf) {
			return false, nil
		}
		raw := p.buf[p.pos]
		p.pos++
		if raw != byte(rawBoolTrue) && raw != byte(rawBoolFalse) {
			return false, p.failAt(ErrInvalidBoolean, p.abs(start), t, 0,
				fmt.Sprintf("standalone Compact boolean must be 0x01 or 0x02, got 0x%02x", raw))
		}
		p.emitValue(t, role, index, Value{Bool: raw == byte(rawBoolTrue)}, start, p.pos)
		p.afterScalar(role)
		return true, nil

	case WireByte:
		if p.pos+1 > len(p.buf) {
			return false, nil
		}
		value := int64(int8(p.buf[p.pos]))
		p.pos++
		p.emitValue(t, role, index, Value{Int: value}, start, p.pos)
		p.afterScalar(role)
		return true, nil

	case WireI16, WireI32, WireI64:
		maxBytes := 5
		if t == WireI64 {
			maxBytes = 10
		}
		d := decodeVarint(p.buf, p.pos, maxBytes)
		if !d.Complete {
			return false, nil
		}
		if d.Overflow {
			return false, p.failAt(ErrVarintOverflow, p.abs(p.pos+d.BadOffset), t, 0, "zigzag integer varint is too long")
		}
		p.pos += d.N
		var value int64
		switch t {
		case WireI16:
			value = int64(int16(zigzag32(d.Value)))
		case WireI32:
			value = int64(zigzag32(d.Value))
		case WireI64:
			value = zigzag64(d.Value)
		}
		p.emitValue(t, role, index, Value{Int: value}, start, p.pos)
		p.afterScalar(role)
		return true, nil

	case WireDouble:
		if p.pos+8 > len(p.buf) {
			return false, nil
		}
		bits := le64(p.buf[p.pos : p.pos+8])
		p.pos += 8
		p.emitValue(t, role, index, Value{Float: math.Float64frombits(bits)}, start, p.pos)
		p.afterScalar(role)
		return true, nil

	case WireUUID:
		if p.pos+16 > len(p.buf) {
			return false, nil
		}
		data := p.buf[p.pos : p.pos+16]
		p.pos += 16
		p.emitValue(t, role, index, Value{Bytes: data}, start, p.pos)
		p.afterScalar(role)
		return true, nil

	case WireBinary:
		d := decodeVarint(p.buf, p.pos, 5)
		if !d.Complete {
			return false, nil
		}
		if d.Overflow {
			return false, p.failAt(ErrVarintOverflow, p.abs(p.pos+d.BadOffset), t, 0, "binary length varint is too long")
		}
		p.pos += d.N
		length := int(d.Value)
		if length > len(p.buf)-p.pos {
			p.binaryRole = role
			p.binaryIndex = index
			p.binaryLeft = length
			p.binaryStart = p.abs(start)
			return false, nil
		}
		data := p.buf[p.pos : p.pos+length]
		p.pos += length
		p.emitValue(t, role, index, Value{Bytes: data}, start, p.pos)
		p.afterScalar(role)
		return true, nil

	default:
		return false, p.failAt(ErrInvalidWireType, p.abs(start), t, 0, "type cannot be decoded as a scalar value")
	}
}

func (p *Parser) resumeBinary() (bool, *ParseError) {
	if p.binaryLeft == 0 {
		return true, nil
	}
	length := p.binaryLeft
	if len(p.buf)-p.pos < length {
		return false, nil
	}
	data := p.buf[p.pos : p.pos+length]
	p.pos += length
	role := p.binaryRole
	index := p.binaryIndex
	p.binaryLeft = 0
	valueEvent := p.beginEventAt(EventValue, p.binaryStart, p.abs(p.pos), len(p.stack))
	valueEvent.Role = role
	valueEvent.Index = index
	valueEvent.Value = Value{Type: WireBinary, Bytes: data}
	p.commitEvent()
	p.afterScalar(role)
	return true, nil
}

func (p *Parser) afterScalar(role ValueRole) {
	switch role {
	case RoleField:
		f := p.topStruct()
		if f != nil && f.hasActive {
			p.emitFieldEnd(f.active.info, p.pos)
			f.hasActive = false
		}
	case RoleListElement, RoleSetElement:
		if len(p.stack) > 0 {
			f := &p.stack[len(p.stack)-1]
			f.remaining--
			f.index++
		}
	case RoleMapKey:
		if len(p.stack) > 0 {
			f := &p.stack[len(p.stack)-1]
			f.mapPhase = mapValuePhase
		}
	case RoleMapValue:
		if len(p.stack) > 0 {
			f := &p.stack[len(p.stack)-1]
			f.mapIndex++
			f.mapPhase = mapKeyPhase
		}
	}
}
