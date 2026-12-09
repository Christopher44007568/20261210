package amqpframe

import (
	"bytes"
	"fmt"
)

type WorkloadConfig struct {
	Channels           int
	MessagesPerChannel int
	BodySize           int
	FramePayload       int
	Seed               int64
}

func DefaultWorkloadConfig() WorkloadConfig {
	return WorkloadConfig{
		Channels:           16,
		MessagesPerChannel: 16,
		BodySize:           1 << 20,
		FramePayload:       16 << 10,
		Seed:               50113,
	}
}

func (c WorkloadConfig) Validate() error {
	if c.Channels <= 0 || c.Channels > 65535 {
		return fmt.Errorf("channels must be in [1,65535], got %d", c.Channels)
	}
	if c.MessagesPerChannel <= 0 {
		return fmt.Errorf("messages per channel must be positive, got %d", c.MessagesPerChannel)
	}
	if c.BodySize <= 0 {
		return fmt.Errorf("body size must be positive, got %d", c.BodySize)
	}
	if c.FramePayload <= 0 {
		return fmt.Errorf("frame payload must be positive, got %d", c.FramePayload)
	}
	return nil
}

func (c WorkloadConfig) BodyBytes() int64 {
	return int64(c.Channels) * int64(c.MessagesPerChannel) * int64(c.BodySize)
}

// BuildWorkload creates a valid multiplexed AMQP stream. All channels receive
// method + content-header first, then body frames are interleaved one segment
// per channel per round. Heartbeats are emitted on channel 0 after every
// body round.
func BuildWorkload(config WorkloadConfig) []byte {
	if err := config.Validate(); err != nil {
		panic(err)
	}
	var stream bytes.Buffer

	for messageIndex := 0; messageIndex < config.MessagesPerChannel; messageIndex++ {
		for channelID := 1; channelID <= config.Channels; channelID++ {
			arguments, err := EncodeMethodArguments(
				mustMethodSpec(60, 40),
				map[string]Value{
					"ticket":      {Type: ValueUint16, Uint16: 0},
					"exchange":    {Type: ValueShortString, String: "bench.exchange"},
					"routing-key": {Type: ValueShortString, String: fmt.Sprintf("channel-%d-message-%d", channelID, messageIndex)},
					"mandatory":   {Type: ValueBoolean, Bool: true},
					"immediate":   {Type: ValueBoolean, Bool: false},
				},
			)
			if err != nil {
				panic(err)
			}
			stream.Write(EncodeMethodFrame(uint16(channelID), 60, 40, arguments))

			header := ContentHeader{
				ClassID:  60,
				Weight:   0,
				BodySize: uint64(config.BodySize),
				Properties: ContentProperties{
					Present:     PropContentType | PropHeaders,
					ContentType: "application/octet-stream",
					Headers: &Table{Entries: []Field{
						{Name: "x-channel", Value: Value{Type: ValueUint16, Uint16: uint16(channelID)}},
						{Name: "x-message", Value: Value{Type: ValueUint32, Uint32: uint32(messageIndex)}},
						{Name: "x-seed", Value: Value{Type: ValueLongString, String: fmt.Sprintf("%d-%d", config.Seed, channelID)}},
					}},
				},
			}
			stream.Write(EncodeContentHeaderFrame(uint16(channelID), header))
		}

		for offset := 0; offset < config.BodySize; offset += config.FramePayload {
			segmentLength := config.FramePayload
			if remaining := config.BodySize - offset; remaining < segmentLength {
				segmentLength = remaining
			}
			for channelID := 1; channelID <= config.Channels; channelID++ {
				payload := make([]byte, segmentLength)
				base := byte(channelID*31 + messageIndex*7 + int(config.Seed)%251)
				for index := range payload {
					payload[index] = base ^ byte((offset+index)>>4) ^ byte(index*13)
				}
				stream.Write(EncodeBodyFrame(uint16(channelID), payload))
			}
			stream.Write(EncodeHeartbeat(0))
		}
	}
	return stream.Bytes()
}

func mustMethodSpec(classID, methodID uint16) MethodSpec {
	spec, ok := MethodSpecFor(classID, methodID)
	if !ok {
		panic(fmt.Sprintf("missing method spec %d/%d", classID, methodID))
	}
	return spec
}
