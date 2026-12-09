package amqpframe

import (
	"encoding/binary"
	"fmt"
	"math"
)

const (
	FrameHeaderSize      = 7
	FrameEnd        byte = 0xCE
)

type wireHeader struct {
	Type    FrameType
	Channel uint16
	Size    uint32
}

func readWireHeader(data []byte) wireHeader {
	return wireHeader{
		Type:    FrameType(data[0]),
		Channel: binary.BigEndian.Uint16(data[1:3]),
		Size:    binary.BigEndian.Uint32(data[3:7]),
	}
}

func EncodeFrame(frameType FrameType, channel uint16, payload []byte) []byte {
	if uint64(len(payload)) > uint64(^uint32(0)) {
		panic("amqpframe: frame payload exceeds uint32 length")
	}
	frame := make([]byte, FrameHeaderSize+len(payload)+1)
	frame[0] = byte(frameType)
	binary.BigEndian.PutUint16(frame[1:3], channel)
	binary.BigEndian.PutUint32(frame[3:7], uint32(len(payload)))
	copy(frame[FrameHeaderSize:FrameHeaderSize+len(payload)], payload)
	frame[FrameHeaderSize+len(payload)] = FrameEnd
	return frame
}

func EncodeMethodFrame(channel, classID, methodID uint16, arguments []byte) []byte {
	payload := make([]byte, 4+len(arguments))
	binary.BigEndian.PutUint16(payload[0:2], classID)
	binary.BigEndian.PutUint16(payload[2:4], methodID)
	copy(payload[4:], arguments)
	return EncodeFrame(FrameMethod, channel, payload)
}

func EncodeContentHeaderFrame(channel uint16, header ContentHeader) []byte {
	payload := make([]byte, 0, 12)
	payload = appendUint16(payload, header.ClassID)
	payload = appendUint16(payload, header.Weight)
	payload = appendUint64(payload, header.BodySize)
	payload = appendUint16(payload, header.Properties.Present)
	payload = appendProperties(payload, header.Properties)
	return EncodeFrame(FrameContentHeader, channel, payload)
}

func EncodeBodyFrame(channel uint16, payload []byte) []byte {
	return EncodeFrame(FrameBody, channel, payload)
}

func EncodeHeartbeat(channel uint16) []byte {
	return EncodeFrame(FrameHeartbeat, channel, nil)
}

func appendUint8(dst []byte, value uint8) []byte {
	return append(dst, value)
}

func appendUint16(dst []byte, value uint16) []byte {
	var buffer [2]byte
	binary.BigEndian.PutUint16(buffer[:], value)
	return append(dst, buffer[:]...)
}

func appendUint32(dst []byte, value uint32) []byte {
	var buffer [4]byte
	binary.BigEndian.PutUint32(buffer[:], value)
	return append(dst, buffer[:]...)
}

func appendUint64(dst []byte, value uint64) []byte {
	var buffer [8]byte
	binary.BigEndian.PutUint64(buffer[:], value)
	return append(dst, buffer[:]...)
}

func EncodeShortString(value string) []byte {
	if len(value) > 255 {
		panic("amqpframe: short string exceeds 255 bytes")
	}
	result := make([]byte, 1+len(value))
	result[0] = byte(len(value))
	copy(result[1:], value)
	return result
}

func EncodeLongString(value string) []byte {
	result := make([]byte, 4+len(value))
	binary.BigEndian.PutUint32(result[0:4], uint32(len(value)))
	copy(result[4:], value)
	return result
}

func appendProperties(dst []byte, properties ContentProperties) []byte {
	flags := properties.Present
	if flags&PropContentType != 0 {
		dst = append(dst, EncodeShortString(properties.ContentType)...)
	}
	if flags&PropContentEncoding != 0 {
		dst = append(dst, EncodeShortString(properties.ContentEncoding)...)
	}
	if flags&PropHeaders != 0 {
		dst = append(dst, EncodeTable(properties.Headers)...)
	}
	if flags&PropDeliveryMode != 0 {
		dst = appendUint8(dst, properties.DeliveryMode)
	}
	if flags&PropPriority != 0 {
		dst = appendUint8(dst, properties.Priority)
	}
	if flags&PropCorrelationID != 0 {
		dst = append(dst, EncodeShortString(properties.CorrelationID)...)
	}
	if flags&PropReplyTo != 0 {
		dst = append(dst, EncodeShortString(properties.ReplyTo)...)
	}
	if flags&PropExpiration != 0 {
		dst = append(dst, EncodeShortString(properties.Expiration)...)
	}
	if flags&PropMessageID != 0 {
		dst = append(dst, EncodeShortString(properties.MessageID)...)
	}
	if flags&PropTimestamp != 0 {
		dst = appendUint64(dst, properties.Timestamp)
	}
	if flags&PropType != 0 {
		dst = append(dst, EncodeShortString(properties.Type)...)
	}
	if flags&PropUserID != 0 {
		dst = append(dst, EncodeShortString(properties.UserID)...)
	}
	if flags&PropAppID != 0 {
		dst = append(dst, EncodeShortString(properties.AppID)...)
	}
	if flags&PropClusterID != 0 {
		dst = append(dst, EncodeShortString(properties.ClusterID)...)
	}
	return dst
}

func EncodeTable(table *Table) []byte {
	body := make([]byte, 0)
	if table != nil {
		for _, field := range table.Entries {
			body = append(body, EncodeShortString(field.Name)...)
			body = append(body, EncodeValue(field.Value)...)
		}
	}
	result := make([]byte, 4+len(body))
	binary.BigEndian.PutUint32(result[0:4], uint32(len(body)))
	copy(result[4:], body)
	return result
}

func EncodeArray(values []Value) []byte {
	body := make([]byte, 0)
	for _, value := range values {
		body = append(body, EncodeValue(value)...)
	}
	result := make([]byte, 4+len(body))
	binary.BigEndian.PutUint32(result[0:4], uint32(len(body)))
	copy(result[4:], body)
	return result
}

// EncodeValue emits the AMQP field type tag followed by its encoded value.
func EncodeValue(value Value) []byte {
	payload := EncodeTypedValue(value.Type, value)
	return append([]byte{byte(value.Type)}, payload...)
}

// EncodeTypedValue encodes a value using the layout implied by type. Method
// arguments use fixed positional types and therefore do not include tags.
func EncodeTypedValue(valueType ValueType, value Value) []byte {
	switch valueType {
	case ValueBoolean:
		if value.Bool {
			return []byte{1}
		}
		return []byte{0}
	case ValueInt8:
		return []byte{byte(value.Int8)}
	case ValueUint8:
		return []byte{value.Uint8}
	case ValueInt16:
		return appendUint16(nil, uint16(value.Int16))
	case ValueUint16:
		return appendUint16(nil, value.Uint16)
	case ValueInt32:
		return appendUint32(nil, uint32(value.Int32))
	case ValueUint32:
		return appendUint32(nil, value.Uint32)
	case ValueInt64:
		return appendUint64(nil, uint64(value.Int64))
	case ValueUint64, ValueTimestamp:
		return appendUint64(nil, value.Uint64)
	case ValueFloat32:
		return appendUint32(nil, math.Float32bits(value.Float32))
	case ValueFloat64:
		return appendUint64(nil, math.Float64bits(value.Float64))
	case ValueDecimal:
		return append(appendUint8(nil, value.Decimal.Scale), appendUint32(nil, uint32(value.Decimal.Value))...)
	case ValueShortString:
		return EncodeShortString(value.String)
	case ValueLongString:
		return EncodeLongString(value.String)
	case ValueTable:
		return EncodeTable(value.Table)
	case ValueArray:
		return EncodeArray(value.Array)
	case ValueVoid:
		return nil
	default:
		panic(fmt.Sprintf("amqpframe: cannot encode unsupported value type 0x%02x", uint8(valueType)))
	}
}
