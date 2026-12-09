package amqpframe_test

import (
	"testing"
	"time"

	"amqpframe"
)

func TestChannelStateStaysUnder128KiB(t *testing.T) {
	config := amqpframe.WorkloadConfig{
		Channels:           8,
		MessagesPerChannel: 2,
		BodySize:           256 * 1024,
		FramePayload:       4096,
		Seed:               113,
	}
	data := amqpframe.BuildWorkload(config)
	parser := amqpframe.NewParser()
	collector := amqpframe.NewMessageCollector()
	var maxChannelMemory int64

	const chunkSize = 4096
	for offset := 0; offset < len(data); offset += chunkSize {
		end := min(offset+chunkSize, len(data))
		parser.FeedTo(data[offset:end], collector)
		if memory := parser.MaxChannelMemoryBytes(); memory > maxChannelMemory {
			maxChannelMemory = memory
		}
	}
	if err := parser.Finish(); err != nil {
		t.Fatalf("finish: %v", err)
	}
	if maxChannelMemory > 128*1024 {
		t.Fatalf("max channel state=%d bytes exceeds 128 KiB", maxChannelMemory)
	}
	wantMessages := config.Channels * config.MessagesPerChannel
	if len(collector.Messages) != wantMessages {
		t.Fatalf("messages=%d want %d", len(collector.Messages), wantMessages)
	}
	for _, message := range collector.Messages {
		if len(message.Body) != config.BodySize {
			t.Fatalf("channel %d body=%d want %d", message.Channel, len(message.Body), config.BodySize)
		}
	}
	t.Logf("max parser accounting per channel=%d bytes", maxChannelMemory)
}

func TestThroughputGate250MBps(t *testing.T) {
	if testing.Short() {
		t.Skip("short mode skips throughput gate")
	}
	config := amqpframe.WorkloadConfig{
		Channels:           8,
		MessagesPerChannel: 8,
		BodySize:           1 << 20,
		FramePayload:       16 << 10,
		Seed:               20261210,
	}
	data := amqpframe.BuildWorkload(config)
	parser := amqpframe.NewParser()
	handler := &countingHandler{}
	const chunkSize = 64 * 1024

	start := time.Now()
	for offset := 0; offset < len(data); offset += chunkSize {
		end := min(offset+chunkSize, len(data))
		parser.FeedTo(data[offset:end], handler)
	}
	if err := parser.Finish(); err != nil {
		t.Fatalf("finish: %v", err)
	}
	elapsed := time.Since(start)
	throughput := float64(len(data)) / elapsed.Seconds() / (1024 * 1024)
	t.Logf("wire=%d bytes elapsed=%s throughput=%.1f MiB/s events bodies=%d heartbeats=%d",
		len(data), elapsed, throughput, handler.bodies, handler.heartbeats)
	if handler.errors != 0 || len(parser.Errors()) != 0 {
		t.Fatalf("parser errors: %v", parser.Errors())
	}
	if throughput < 250 {
		t.Fatalf("throughput %.1f MB/s below 250 MB/s", throughput)
	}
}

func BenchmarkMultiplexedWorkload(b *testing.B) {
	config := amqpframe.WorkloadConfig{
		Channels:           16,
		MessagesPerChannel: 4,
		BodySize:           1 << 16,
		FramePayload:       4096,
		Seed:               113,
	}
	data := amqpframe.BuildWorkload(config)
	b.SetBytes(int64(len(data)))
	b.ReportAllocs()

	b.ResetTimer()
	for iteration := 0; iteration < b.N; iteration++ {
		parser := amqpframe.NewParser()
		handler := &countingHandler{}
		for offset := 0; offset < len(data); offset += 65536 {
			end := min(offset+65536, len(data))
			parser.FeedTo(data[offset:end], handler)
		}
		if err := parser.Finish(); err != nil {
			b.Fatal(err)
		}
		if handler.messages != config.Channels*config.MessagesPerChannel {
			b.Fatalf("messages=%d", handler.messages)
		}
	}
}
