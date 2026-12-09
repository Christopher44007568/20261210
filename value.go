package amqpframe

import (
	"encoding/binary"
	"fmt"
	"math"
)

type wireReader struct {
	data []byte
	pos  int
	base int64
	code ErrorCode
}

func (r *wireReader) errorAt(offset int64, field, message string) error {
	return &ParseError{
		Code:    r.code,
		Offset:  offset,
		Field:   field,
		Message: message,
	}
}

func (r *wireReader) truncated(field string) error {
	return r.errorAt(
		r.base+int64(r.pos),
		field,
		fmt.Sprintf("truncated %s at byte %d", field, r.pos),
	)
}

func (r *wireReader) need(count int, field string) error {
	if r.pos+count > len(r.data) {
		return r.truncated(field)
	}
	return nil
}

func (r *wireReader) readUint8(field string) (uint8, error) {
	if err := r.need(1, field); err != nil {
		return 0, err
	}
	value := r.data[r.pos]
	r.pos++
	return value, nil
}

func (r *wireReader) readUint16(field string) (uint16, error) {
	if err := r.need(2, field); err != nil {
		return 0, err
	}
	value := binary.BigEndian.Uint16(r.data[r.pos : r.pos+2])
	r.pos += 2
	return value, nil
}

func (r *wireReader) readUint32(field string) (uint32, error) {
	if err := r.need(4, field); err != nil {
		return 0, err
	}
	value := binary.BigEndian.Uint32(r.data[r.pos : r.pos+4])
	r.pos += 4
	return value, nil
}

func (r *wireReader) readUint64(field string) (uint64, error) {
	if err := r.need(8, field); err != nil {
		return 0, err
	}
	value := binary.BigEndian.Uint64(r.data[r.pos : r.pos+8])
	r.pos += 8
	return value, nil
}

func (r *wireReader) readShortString(field string) (string, error) {
	length, err := r.readUint8(field + "_length")
	if err != nil {
		return "", err
	}
	if err := r.need(int(length), field); err != nil {
		return "", err
	}
	value := string(r.data[r.pos : r.pos+int(length)])
	r.pos += int(length)
	return value, nil
}

func (r *wireReader) readLongString(field string) (string, error) {
	length, err := r.readUint32(field + "_length")
	if err != nil {
		return "", err
	}
	if uint64(r.pos)+uint64(length) > uint64(len(r.data)) {
		return "", r.truncated(field)
	}
	value := string(r.data[r.pos : r.pos+int(length)])
	r.pos += int(length)
	return value, nil
}

func (r *wireReader) readValue(valueType ValueType) (Value, error) {
	switch valueType {
	case ValueBoolean:
		value, err := r.readUint8("boolean")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Bool: value != 0}, nil
	case ValueInt8:
		value, err := r.readUint8("int8")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Int8: int8(value)}, nil
	case ValueUint8:
		value, err := r.readUint8("uint8")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Uint8: value}, nil
	case ValueInt16:
		value, err := r.readUint16("int16")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Int16: int16(value)}, nil
	case ValueUint16:
		value, err := r.readUint16("uint16")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Uint16: value}, nil
	case ValueInt32:
		value, err := r.readUint32("int32")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Int32: int32(value)}, nil
	case ValueUint32:
		value, err := r.readUint32("uint32")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Uint32: value}, nil
	case ValueInt64:
		value, err := r.readUint64("int64")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Int64: int64(value)}, nil
	case ValueUint64:
		value, err := r.readUint64("uint64")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Uint64: value}, nil
	case ValueFloat32:
		value, err := r.readUint32("float32")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Float32: math.Float32frombits(value)}, nil
	case ValueFloat64:
		value, err := r.readUint64("float64")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Float64: math.Float64frombits(value)}, nil
	case ValueDecimal:
		scale, err := r.readUint8("decimal_scale")
		if err != nil {
			return Value{}, err
		}
		raw, err := r.readUint32("decimal_value")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Decimal: Decimal{Scale: scale, Value: int32(raw)}}, nil
	case ValueShortString:
		value, err := r.readShortString("short_string")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, String: value}, nil
	case ValueLongString:
		value, err := r.readLongString("long_string")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, String: value}, nil
	case ValueTimestamp:
		value, err := r.readUint64("timestamp")
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Uint64: value}, nil
	case ValueTable:
		table, err := r.readTable()
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Table: table}, nil
	case ValueArray:
		array, err := r.readArray()
		if err != nil {
			return Value{}, err
		}
		return Value{Type: valueType, Array: array}, nil
	case ValueVoid:
		return Value{Type: valueType}, nil
	default:
		return Value{}, r.errorAt(
			r.base+int64(r.pos),
			"value_type",
			fmt.Sprintf("unsupported AMQP field type 0x%02x", uint8(valueType)),
		)
	}
}

func (r *wireReader) readTable() (*Table, error) {
	lengthPosition := r.pos
	length, err := r.readUint32("table_length")
	if err != nil {
		return nil, err
	}
	contentStart := r.pos
	if uint64(contentStart)+uint64(length) > uint64(len(r.data)) {
		return nil, r.errorAt(
			r.base+int64(lengthPosition),
			"table_length",
			fmt.Sprintf("table length %d exceeds remaining %d bytes", length, len(r.data)-contentStart),
		)
	}
	content := r.data[contentStart : contentStart+int(length)]
	subReader := &wireReader{data: content, base: r.base + int64(contentStart), code: r.code}
	table := &Table{}
	for subReader.pos < len(content) {
		name, err := subReader.readShortString("table_field_name")
		if err != nil {
			return nil, err
		}
		typeTag, err := subReader.readUint8("table_value_type")
		if err != nil {
			return nil, err
		}
		value, err := subReader.readValue(ValueType(typeTag))
		if err != nil {
			return nil, err
		}
		table.Entries = append(table.Entries, Field{Name: name, Value: value})
	}
	r.pos = contentStart + int(length)
	return table, nil
}

func (r *wireReader) readArray() ([]Value, error) {
	lengthPosition := r.pos
	length, err := r.readUint32("array_length")
	if err != nil {
		return nil, err
	}
	contentStart := r.pos
	if uint64(contentStart)+uint64(length) > uint64(len(r.data)) {
		return nil, r.errorAt(
			r.base+int64(lengthPosition),
			"array_length",
			fmt.Sprintf("array length %d exceeds remaining %d bytes", length, len(r.data)-contentStart),
		)
	}
	content := r.data[contentStart : contentStart+int(length)]
	subReader := &wireReader{data: content, base: r.base + int64(contentStart), code: r.code}
	array := make([]Value, 0)
	for subReader.pos < len(content) {
		typeTag, err := subReader.readUint8("array_value_type")
		if err != nil {
			return nil, err
		}
		value, err := subReader.readValue(ValueType(typeTag))
		if err != nil {
			return nil, err
		}
		array = append(array, value)
	}
	r.pos = contentStart + int(length)
	return array, nil
}
