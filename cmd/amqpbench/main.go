package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"time"

	"amqpframe"
)

const (
	throughputThresholdMiBps = 250.0
	channelMemoryLimitBytes  = 128 * 1024
)

type runReport struct {
	Run                  int     `json:"run"`
	ElapsedSeconds       float64 `json:"elapsed_seconds"`
	ThroughputMiBps      float64 `json:"throughput_mib_per_s"`
	WireBytes            int64   `json:"wire_bytes"`
	ChunkSize            int     `json:"chunk_size"`
	Methods              int64   `json:"methods"`
	ContentHeaders       int64   `json:"content_headers"`
	BodyFrames           int64   `json:"body_frames"`
	Heartbeats           int64   `json:"heartbeats"`
	Messages             int64   `json:"messages"`
	ErrorEvents          int64   `json:"error_events"`
	MaxChannelStateBytes int64   `json:"max_channel_state_bytes"`
}

type report struct {
	GeneratedAt           string         `json:"generated_at"`
	Tool                  string         `json:"tool"`
	ThroughputUnit        string         `json:"throughput_unit"`
	RequirementMiBps      float64        `json:"required_throughput_mib_per_s"`
	ChannelMemoryLimit    int64          `json:"channel_memory_limit_bytes"`
	Config                map[string]any `json:"config"`
	WireBytes             int64          `json:"wire_bytes"`
	BodyBytes             int64          `json:"body_bytes"`
	Runs                  []runReport    `json:"runs"`
	BestThroughputMiBps   float64        `json:"best_throughput_mib_per_s"`
	MedianThroughputMiBps float64        `json:"median_throughput_mib_per_s"`
	MaxChannelStateBytes  int64          `json:"max_channel_state_bytes"`
	Passed                bool           `json:"passed"`
}

type countingHandler struct {
	methods        int64
	contentHeaders int64
	bodyFrames     int64
	heartbeats     int64
	messages       int64
	errorEvents    int64
	bodyBytes      int64
}

func (h *countingHandler) HandleEvent(event amqpframe.Event) {
	switch event.Type {
	case amqpframe.EventMethod:
		h.methods++
	case amqpframe.EventContentHeader:
		h.contentHeaders++
	case amqpframe.EventBody:
		h.bodyFrames++
		h.bodyBytes += int64(len(event.Body))
	case amqpframe.EventHeartbeat:
		h.heartbeats++
	case amqpframe.EventMessageComplete:
		h.messages++
	case amqpframe.EventError:
		h.errorEvents++
	}
}

func main() {
	config := amqpframe.DefaultWorkloadConfig()
	chunkSize := flag.Int("chunk", 65536, "network chunk size used by FeedTo")
	runs := flag.Int("runs", 3, "number of measured parser runs")
	reportPath := flag.String("report", "", "write JSON report to this path")
	accept := flag.Bool("accept", false, "exit non-zero when throughput or memory gate fails")
	flag.IntVar(&config.Channels, "channels", config.Channels, "concurrent AMQP channels")
	flag.IntVar(&config.MessagesPerChannel, "messages-per-channel", config.MessagesPerChannel, "complete messages per channel")
	flag.IntVar(&config.BodySize, "body-bytes", config.BodySize, "declared body size per message")
	flag.IntVar(&config.FramePayload, "frame-payload", config.FramePayload, "maximum body frame payload")
	flag.Int64Var(&config.Seed, "seed", config.Seed, "deterministic workload seed")
	flag.Parse()

	if *runs < 1 {
		fmt.Fprintln(os.Stderr, "runs must be >= 1")
		os.Exit(2)
	}
	if err := config.Validate(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	if *chunkSize <= 0 {
		fmt.Fprintln(os.Stderr, "chunk size must be positive")
		os.Exit(2)
	}

	fmt.Fprintf(os.Stderr, "building AMQP workload: channels=%d messages/channel=%d body=%d frame=%d\n",
		config.Channels, config.MessagesPerChannel, config.BodySize, config.FramePayload)
	stream := amqpframe.BuildWorkload(config)

	results := make([]runReport, 0, *runs)
	var maxChannelMemory int64
	for run := 1; run <= *runs; run++ {
		expectedMessages := int64(config.Channels) * int64(config.MessagesPerChannel)
		segmentsPerMessage := (config.BodySize + config.FramePayload - 1) / config.FramePayload
		expectedBodyFrames := expectedMessages * int64(segmentsPerMessage)
		expectedHeartbeats := int64(config.MessagesPerChannel) * int64(segmentsPerMessage)
		result, err := runParser(stream, *chunkSize, run, expectedMessages, expectedBodyFrames, expectedHeartbeats)
		if err != nil {
			fmt.Fprintln(os.Stderr, "benchmark failed:", err)
			os.Exit(1)
		}
		results = append(results, result)
		if result.MaxChannelStateBytes > maxChannelMemory {
			maxChannelMemory = result.MaxChannelStateBytes
		}
		fmt.Printf(
			"run %d: %.2f MiB/s elapsed=%.3fs frames(method=%d header=%d body=%d heartbeat=%d) messages=%d errors=%d max-channel-state=%d bytes\n",
			run, result.ThroughputMiBps, result.ElapsedSeconds,
			result.Methods, result.ContentHeaders, result.BodyFrames, result.Heartbeats,
			result.Messages, result.ErrorEvents, result.MaxChannelStateBytes,
		)
	}

	throughputs := make([]float64, len(results))
	for i, result := range results {
		throughputs[i] = result.ThroughputMiBps
	}
	sort.Float64s(throughputs)
	best := throughputs[len(throughputs)-1]
	median := throughputs[len(throughputs)/2]
	passed := best >= throughputThresholdMiBps && maxChannelMemory <= channelMemoryLimitBytes

	output := report{
		GeneratedAt:        time.Now().UTC().Format(time.RFC3339),
		Tool:               "cmd/amqpbench",
		ThroughputUnit:     "MiB/s = wire_bytes / elapsed_seconds / 1024^2",
		RequirementMiBps:   throughputThresholdMiBps,
		ChannelMemoryLimit: channelMemoryLimitBytes,
		Config: map[string]any{
			"channels":               config.Channels,
			"messages_per_channel":   config.MessagesPerChannel,
			"body_bytes_per_message": config.BodySize,
			"frame_payload":          config.FramePayload,
			"chunk_size":             *chunkSize,
			"seed":                   config.Seed,
			"runs":                   *runs,
		},
		WireBytes:             int64(len(stream)),
		BodyBytes:             config.BodyBytes(),
		Runs:                  results,
		BestThroughputMiBps:   best,
		MedianThroughputMiBps: median,
		MaxChannelStateBytes:  maxChannelMemory,
		Passed:                passed,
	}

	if *reportPath != "" {
		if err := os.MkdirAll(filepath.Dir(*reportPath), 0o755); err != nil {
			fmt.Fprintln(os.Stderr, "cannot create report directory:", err)
			os.Exit(1)
		}
		data, err := json.MarshalIndent(output, "", "  ")
		if err != nil {
			fmt.Fprintln(os.Stderr, "cannot encode report:", err)
			os.Exit(1)
		}
		if err := os.WriteFile(*reportPath, append(data, '\n'), 0o644); err != nil {
			fmt.Fprintln(os.Stderr, "cannot write report:", err)
			os.Exit(1)
		}
		fmt.Printf("report written to %s\n", *reportPath)
	}

	fmt.Printf("best=%.2f MiB/s median=%.2f MiB/s threshold=%.0f MiB/s (>=250 MB/s) max-channel-state=%d/%d bytes passed=%t\n",
		best, median, throughputThresholdMiBps, maxChannelMemory, channelMemoryLimitBytes, passed)
	if *accept && !passed {
		os.Exit(1)
	}
}

func runParser(
	stream []byte,
	chunkSize, runNumber int,
	expectedMessages, expectedBodyFrames, expectedHeartbeats int64,
) (runReport, error) {
	parser := amqpframe.NewParser()
	handler := &countingHandler{}
	start := time.Now()
	var maxChannelMemory int64
	for offset := 0; offset < len(stream); offset += chunkSize {
		end := offset + chunkSize
		if end > len(stream) {
			end = len(stream)
		}
		parser.FeedTo(stream[offset:end], handler)
		if memory := parser.MaxChannelMemoryBytes(); memory > maxChannelMemory {
			maxChannelMemory = memory
		}
	}
	if err := parser.Finish(); err != nil {
		return runReport{}, fmt.Errorf("finish: %w", err)
	}
	elapsed := time.Since(start)
	if len(parser.Errors()) != 0 || handler.errorEvents != 0 {
		return runReport{}, fmt.Errorf("parser reported %d retained errors / %d event errors; first=%v",
			len(parser.Errors()), handler.errorEvents, parser.Errors())
	}
	if handler.messages != expectedMessages ||
		handler.bodyFrames != expectedBodyFrames ||
		handler.heartbeats != expectedHeartbeats {
		return runReport{}, fmt.Errorf(
			"workload count mismatch: messages=%d/%d bodyFrames=%d/%d heartbeats=%d/%d",
			handler.messages, expectedMessages,
			handler.bodyFrames, expectedBodyFrames,
			handler.heartbeats, expectedHeartbeats,
		)
	}
	return runReport{
		Run:                  runNumber,
		ElapsedSeconds:       elapsed.Seconds(),
		ThroughputMiBps:      float64(len(stream)) / elapsed.Seconds() / (1024 * 1024),
		WireBytes:            int64(len(stream)),
		ChunkSize:            chunkSize,
		Methods:              handler.methods,
		ContentHeaders:       handler.contentHeaders,
		BodyFrames:           handler.bodyFrames,
		Heartbeats:           handler.heartbeats,
		Messages:             handler.messages,
		ErrorEvents:          handler.errorEvents,
		MaxChannelStateBytes: maxChannelMemory,
	}, nil
}
