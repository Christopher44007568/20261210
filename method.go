package amqpframe

import (
	"encoding/binary"
	"fmt"
)

type FieldSpec struct {
	Name string
	Type ValueType
}

type MethodSpec struct {
	ClassID    uint16
	MethodID   uint16
	Name       string
	Fields     []FieldSpec
	HasContent bool
}

func field(name string, valueType ValueType) FieldSpec {
	return FieldSpec{Name: name, Type: valueType}
}

var methodSpecs = map[[2]uint16]MethodSpec{
	{10, 10}: {ClassID: 10, MethodID: 10, Name: "connection.start", Fields: []FieldSpec{
		field("version-major", ValueUint8),
		field("version-minor", ValueUint8),
		field("server-properties", ValueTable),
		field("mechanisms", ValueLongString),
		field("locales", ValueLongString),
	}},
	{10, 11}: {ClassID: 10, MethodID: 11, Name: "connection.start-ok", Fields: []FieldSpec{
		field("client-properties", ValueTable),
		field("mechanism", ValueShortString),
		field("response", ValueLongString),
		field("locale", ValueShortString),
	}},
	{10, 20}: {ClassID: 10, MethodID: 20, Name: "connection.secure", Fields: []FieldSpec{
		field("challenge", ValueLongString),
	}},
	{10, 21}: {ClassID: 10, MethodID: 21, Name: "connection.secure-ok", Fields: []FieldSpec{
		field("response", ValueLongString),
	}},
	{10, 30}: {ClassID: 10, MethodID: 30, Name: "connection.tune", Fields: []FieldSpec{
		field("channel-max", ValueUint16),
		field("frame-max", ValueUint32),
		field("heartbeat", ValueUint16),
	}},
	{10, 31}: {ClassID: 10, MethodID: 31, Name: "connection.tune-ok", Fields: []FieldSpec{
		field("channel-max", ValueUint16),
		field("frame-max", ValueUint32),
		field("heartbeat", ValueUint16),
	}},
	{10, 40}: {ClassID: 10, MethodID: 40, Name: "connection.open", Fields: []FieldSpec{
		field("virtual-host", ValueShortString),
		field("capabilities", ValueShortString),
		field("insist", ValueBoolean),
	}},
	{10, 41}: {ClassID: 10, MethodID: 41, Name: "connection.open-ok", Fields: []FieldSpec{
		field("reserved-1", ValueShortString),
	}},
	{10, 50}: {ClassID: 10, MethodID: 50, Name: "connection.close", Fields: []FieldSpec{
		field("reply-code", ValueUint16),
		field("reply-text", ValueShortString),
		field("failing-class-id", ValueUint16),
		field("failing-method-id", ValueUint16),
	}},
	{10, 51}: {ClassID: 10, MethodID: 51, Name: "connection.close-ok"},
	{10, 60}: {ClassID: 10, MethodID: 60, Name: "connection.blocked", Fields: []FieldSpec{
		field("reason", ValueShortString),
	}},

	{20, 10}: {ClassID: 20, MethodID: 10, Name: "channel.open", Fields: []FieldSpec{
		field("out-of-band", ValueShortString),
	}},
	{20, 11}: {ClassID: 20, MethodID: 11, Name: "channel.open-ok", Fields: []FieldSpec{
		field("reserved-1", ValueLongString),
	}},
	{20, 20}: {ClassID: 20, MethodID: 20, Name: "channel.flow", Fields: []FieldSpec{
		field("active", ValueBoolean),
	}},
	{20, 21}: {ClassID: 20, MethodID: 21, Name: "channel.flow-ok", Fields: []FieldSpec{
		field("active", ValueBoolean),
	}},
	{20, 40}: {ClassID: 20, MethodID: 40, Name: "channel.close", Fields: []FieldSpec{
		field("reply-code", ValueUint16),
		field("reply-text", ValueShortString),
		field("class-id", ValueUint16),
		field("method-id", ValueUint16),
	}},
	{20, 41}: {ClassID: 20, MethodID: 41, Name: "channel.close-ok"},

	{40, 10}: {ClassID: 40, MethodID: 10, Name: "exchange.declare", Fields: []FieldSpec{
		field("ticket", ValueUint16),
		field("exchange", ValueShortString),
		field("type", ValueShortString),
		field("passive", ValueBoolean),
		field("durable", ValueBoolean),
		field("auto-delete", ValueBoolean),
		field("internal", ValueBoolean),
		field("nowait", ValueBoolean),
		field("arguments", ValueTable),
	}},
	{40, 11}: {ClassID: 40, MethodID: 11, Name: "exchange.declare-ok"},
	{40, 20}: {ClassID: 40, MethodID: 20, Name: "exchange.delete", Fields: []FieldSpec{
		field("ticket", ValueUint16),
		field("exchange", ValueShortString),
		field("if-unused", ValueBoolean),
		field("nowait", ValueBoolean),
	}},
	{40, 21}: {ClassID: 40, MethodID: 21, Name: "exchange.delete-ok"},
	{40, 30}: {ClassID: 40, MethodID: 30, Name: "exchange.bind", Fields: []FieldSpec{
		field("ticket", ValueUint16),
		field("destination", ValueShortString),
		field("source", ValueShortString),
		field("routing-key", ValueShortString),
		field("nowait", ValueBoolean),
		field("arguments", ValueTable),
	}},
	{40, 31}: {ClassID: 40, MethodID: 31, Name: "exchange.bind-ok"},
	{40, 40}: {ClassID: 40, MethodID: 40, Name: "exchange.unbind", Fields: []FieldSpec{
		field("ticket", ValueUint16),
		field("destination", ValueShortString),
		field("source", ValueShortString),
		field("routing-key", ValueShortString),
		field("nowait", ValueBoolean),
		field("arguments", ValueTable),
	}},
	{40, 41}: {ClassID: 40, MethodID: 41, Name: "exchange.unbind-ok"},

	{50, 10}: {ClassID: 50, MethodID: 10, Name: "queue.declare", Fields: []FieldSpec{
		field("ticket", ValueUint16),
		field("queue", ValueShortString),
		field("passive", ValueBoolean),
		field("durable", ValueBoolean),
		field("exclusive", ValueBoolean),
		field("auto-delete", ValueBoolean),
		field("nowait", ValueBoolean),
		field("arguments", ValueTable),
	}},
	{50, 11}: {ClassID: 50, MethodID: 11, Name: "queue.declare-ok", Fields: []FieldSpec{
		field("queue", ValueShortString),
		field("message-count", ValueUint32),
		field("consumer-count", ValueUint32),
	}},
	{50, 20}: {ClassID: 50, MethodID: 20, Name: "queue.bind", Fields: []FieldSpec{
		field("ticket", ValueUint16),
		field("queue", ValueShortString),
		field("exchange", ValueShortString),
		field("routing-key", ValueShortString),
		field("nowait", ValueBoolean),
		field("arguments", ValueTable),
	}},
	{50, 21}: {ClassID: 50, MethodID: 21, Name: "queue.bind-ok"},
	{50, 30}: {ClassID: 50, MethodID: 30, Name: "queue.purge", Fields: []FieldSpec{
		field("ticket", ValueUint16),
		field("queue", ValueShortString),
		field("nowait", ValueBoolean),
	}},
	{50, 31}: {ClassID: 50, MethodID: 31, Name: "queue.purge-ok", Fields: []FieldSpec{
		field("message-count", ValueUint32),
	}},
	{50, 40}: {ClassID: 50, MethodID: 40, Name: "queue.delete", Fields: []FieldSpec{
		field("ticket", ValueUint16),
		field("queue", ValueShortString),
		field("if-unused", ValueBoolean),
		field("if-empty", ValueBoolean),
	}},
	{50, 41}: {ClassID: 50, MethodID: 41, Name: "queue.delete-ok", Fields: []FieldSpec{
		field("message-count", ValueUint32),
	}},

	{60, 10}: {ClassID: 60, MethodID: 10, Name: "basic.qos", Fields: []FieldSpec{
		field("prefetch-size", ValueUint32),
		field("prefetch-count", ValueUint16),
		field("global", ValueBoolean),
	}},
	{60, 11}: {ClassID: 60, MethodID: 11, Name: "basic.qos-ok"},
	{60, 20}: {ClassID: 60, MethodID: 20, Name: "basic.consume", Fields: []FieldSpec{
		field("ticket", ValueUint16),
		field("queue", ValueShortString),
		field("consumer-tag", ValueShortString),
		field("no-local", ValueBoolean),
		field("no-ack", ValueBoolean),
		field("exclusive", ValueBoolean),
		field("nowait", ValueBoolean),
		field("arguments", ValueTable),
	}},
	{60, 21}: {ClassID: 60, MethodID: 21, Name: "basic.consume-ok", Fields: []FieldSpec{
		field("consumer-tag", ValueShortString),
	}},
	{60, 30}: {ClassID: 60, MethodID: 30, Name: "basic.cancel", Fields: []FieldSpec{
		field("consumer-tag", ValueShortString),
		field("nowait", ValueBoolean),
	}},
	{60, 31}: {ClassID: 60, MethodID: 31, Name: "basic.cancel-ok", Fields: []FieldSpec{
		field("consumer-tag", ValueShortString),
	}},
	{60, 40}: {ClassID: 60, MethodID: 40, Name: "basic.publish", HasContent: true, Fields: []FieldSpec{
		field("ticket", ValueUint16),
		field("exchange", ValueShortString),
		field("routing-key", ValueShortString),
		field("mandatory", ValueBoolean),
		field("immediate", ValueBoolean),
	}},
	{60, 50}: {ClassID: 60, MethodID: 50, Name: "basic.return", HasContent: true, Fields: []FieldSpec{
		field("reply-code", ValueUint16),
		field("reply-text", ValueShortString),
		field("exchange", ValueShortString),
		field("routing-key", ValueShortString),
	}},
	{60, 60}: {ClassID: 60, MethodID: 60, Name: "basic.deliver", HasContent: true, Fields: []FieldSpec{
		field("consumer-tag", ValueShortString),
		field("delivery-tag", ValueUint64),
		field("redelivered", ValueBoolean),
		field("exchange", ValueShortString),
		field("routing-key", ValueShortString),
	}},
	{60, 70}: {ClassID: 60, MethodID: 70, Name: "basic.get", Fields: []FieldSpec{
		field("ticket", ValueUint16),
		field("queue", ValueShortString),
		field("no-ack", ValueBoolean),
	}},
	{60, 71}: {ClassID: 60, MethodID: 71, Name: "basic.get-ok", HasContent: true, Fields: []FieldSpec{
		field("delivery-tag", ValueUint64),
		field("redelivered", ValueBoolean),
		field("exchange", ValueShortString),
		field("routing-key", ValueShortString),
		field("message-count", ValueUint32),
	}},
	{60, 72}: {ClassID: 60, MethodID: 72, Name: "basic.get-empty", Fields: []FieldSpec{
		field("reserved-1", ValueShortString),
	}},
	{60, 80}: {ClassID: 60, MethodID: 80, Name: "basic.ack", Fields: []FieldSpec{
		field("delivery-tag", ValueUint64),
		field("multiple", ValueBoolean),
	}},
	{60, 90}: {ClassID: 60, MethodID: 90, Name: "basic.reject", Fields: []FieldSpec{
		field("delivery-tag", ValueUint64),
		field("requeue", ValueBoolean),
	}},
	{60, 100}: {ClassID: 60, MethodID: 100, Name: "basic.recover", Fields: []FieldSpec{
		field("requeue", ValueBoolean),
	}},
	{60, 101}: {ClassID: 60, MethodID: 101, Name: "basic.recover-ok"},
	{60, 110}: {ClassID: 60, MethodID: 110, Name: "basic.nack", Fields: []FieldSpec{
		field("delivery-tag", ValueUint64),
		field("multiple", ValueBoolean),
		field("requeue", ValueBoolean),
	}},

	{85, 10}: {ClassID: 85, MethodID: 10, Name: "confirm.select", Fields: []FieldSpec{
		field("nowait", ValueBoolean),
	}},
	{85, 11}: {ClassID: 85, MethodID: 11, Name: "confirm.select-ok"},

	{90, 10}: {ClassID: 90, MethodID: 10, Name: "tx.select"},
	{90, 11}: {ClassID: 90, MethodID: 11, Name: "tx.select-ok"},
	{90, 20}: {ClassID: 90, MethodID: 20, Name: "tx.commit"},
	{90, 21}: {ClassID: 90, MethodID: 21, Name: "tx.commit-ok"},
	{90, 30}: {ClassID: 90, MethodID: 30, Name: "tx.rollback"},
	{90, 31}: {ClassID: 90, MethodID: 31, Name: "tx.rollback-ok"},
}

func MethodSpecFor(classID, methodID uint16) (MethodSpec, bool) {
	spec, ok := methodSpecs[[2]uint16{classID, methodID}]
	return spec, ok
}

func MethodName(classID, methodID uint16) string {
	if spec, ok := MethodSpecFor(classID, methodID); ok {
		return spec.Name
	}
	return fmt.Sprintf("class-%d.method-%d", classID, methodID)
}

func EncodeMethodArguments(spec MethodSpec, values map[string]Value) ([]byte, error) {
	arguments := make([]byte, 0)
	for _, fieldSpec := range spec.Fields {
		value, ok := values[fieldSpec.Name]
		if !ok {
			return nil, fmt.Errorf("amqpframe: missing method argument %q", fieldSpec.Name)
		}
		if value.Type == 0 {
			value.Type = fieldSpec.Type
		}
		if value.Type != fieldSpec.Type {
			return nil, fmt.Errorf(
				"amqpframe: method argument %q has type %q, want %q",
				fieldSpec.Name, value.Type, fieldSpec.Type,
			)
		}
		arguments = append(arguments, EncodeTypedValue(fieldSpec.Type, value)...)
	}
	return arguments, nil
}

func decodeMethod(payload []byte, baseOffset int64) (*MethodFrame, error) {
	if len(payload) < 4 {
		return nil, &ParseError{
			Code:    ErrInvalidMethod,
			Offset:  baseOffset + int64(len(payload)),
			Field:   "method_header",
			Message: "method payload is shorter than class-id and method-id",
		}
	}
	classID := binary.BigEndian.Uint16(payload[0:2])
	methodID := binary.BigEndian.Uint16(payload[2:4])
	method := &MethodFrame{
		ClassID:   classID,
		MethodID:  methodID,
		Name:      MethodName(classID, methodID),
		Arguments: append([]byte(nil), payload[4:]...),
		Values:    make(map[string]Value),
	}
	spec, known := MethodSpecFor(classID, methodID)
	if !known {
		return method, nil
	}
	reader := &wireReader{
		data: payload[4:],
		base: baseOffset + 4,
		code: ErrInvalidMethod,
	}
	for _, fieldSpec := range spec.Fields {
		value, err := reader.readValue(fieldSpec.Type)
		if err != nil {
			return nil, err
		}
		method.Fields = append(method.Fields, MethodField{
			Name:  fieldSpec.Name,
			Type:  fieldSpec.Type,
			Value: value,
		})
		method.Values[fieldSpec.Name] = value
	}
	if reader.pos != len(reader.data) {
		return nil, &ParseError{
			Code:    ErrInvalidMethod,
			Offset:  reader.base + int64(reader.pos),
			Field:   "method_arguments",
			Message: fmt.Sprintf("method %s has %d trailing argument byte(s)", spec.Name, len(reader.data)-reader.pos),
		}
	}
	return method, nil
}
