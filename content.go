package amqpframe

import (
	"encoding/binary"
	"fmt"
)

func decodeContentHeader(payload []byte, baseOffset int64) (*ContentHeader, error) {
	if len(payload) < 14 {
		return nil, &ParseError{
			Code:    ErrInvalidContent,
			Offset:  baseOffset + int64(len(payload)),
			Field:   "content_header",
			Message: "content header payload is shorter than class, weight, body-size, flags and properties",
		}
	}
	header := &ContentHeader{
		ClassID:  binary.BigEndian.Uint16(payload[0:2]),
		Weight:   binary.BigEndian.Uint16(payload[2:4]),
		BodySize: binary.BigEndian.Uint64(payload[4:12]),
		Flags:    binary.BigEndian.Uint16(payload[12:14]),
	}
	header.Properties.Present = header.Flags
	reader := &wireReader{
		data: payload[14:],
		base: baseOffset + 14,
		code: ErrInvalidContent,
	}
	properties := &header.Properties
	flags := header.Flags
	var err error

	if flags&PropContentType != 0 {
		if properties.ContentType, err = reader.readShortString("content-type"); err != nil {
			return nil, err
		}
	}
	if flags&PropContentEncoding != 0 {
		if properties.ContentEncoding, err = reader.readShortString("content-encoding"); err != nil {
			return nil, err
		}
	}
	if flags&PropHeaders != 0 {
		if properties.Headers, err = reader.readTable(); err != nil {
			return nil, err
		}
	}
	if flags&PropDeliveryMode != 0 {
		if properties.DeliveryMode, err = reader.readUint8("delivery-mode"); err != nil {
			return nil, err
		}
	}
	if flags&PropPriority != 0 {
		if properties.Priority, err = reader.readUint8("priority"); err != nil {
			return nil, err
		}
	}
	if flags&PropCorrelationID != 0 {
		if properties.CorrelationID, err = reader.readShortString("correlation-id"); err != nil {
			return nil, err
		}
	}
	if flags&PropReplyTo != 0 {
		if properties.ReplyTo, err = reader.readShortString("reply-to"); err != nil {
			return nil, err
		}
	}
	if flags&PropExpiration != 0 {
		if properties.Expiration, err = reader.readShortString("expiration"); err != nil {
			return nil, err
		}
	}
	if flags&PropMessageID != 0 {
		if properties.MessageID, err = reader.readShortString("message-id"); err != nil {
			return nil, err
		}
	}
	if flags&PropTimestamp != 0 {
		if properties.Timestamp, err = reader.readUint64("timestamp"); err != nil {
			return nil, err
		}
	}
	if flags&PropType != 0 {
		if properties.Type, err = reader.readShortString("type"); err != nil {
			return nil, err
		}
	}
	if flags&PropUserID != 0 {
		if properties.UserID, err = reader.readShortString("user-id"); err != nil {
			return nil, err
		}
	}
	if flags&PropAppID != 0 {
		if properties.AppID, err = reader.readShortString("app-id"); err != nil {
			return nil, err
		}
	}
	if flags&PropClusterID != 0 {
		if properties.ClusterID, err = reader.readShortString("cluster-id"); err != nil {
			return nil, err
		}
	}
	if reader.pos < len(reader.data) {
		return nil, &ParseError{
			Code:    ErrInvalidContent,
			Offset:  reader.base + int64(reader.pos),
			Field:   "content_properties",
			Message: fmt.Sprintf("content property list has %d unparsed byte(s)", len(reader.data)-reader.pos),
		}
	}
	return header, nil
}
