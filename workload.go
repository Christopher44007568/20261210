package thriftcompact

import "time"

// RichSchema builds the package-qualified schema used by tests and benchmarks.
// It intentionally spans common/user/catalog/order packages and includes struct
// references, containers, booleans, strings and maps.
func RichSchema() *Schema {
	schema := NewSchema()

	mustRegister := func(st *StructSchema) {
		if err := schema.RegisterStruct(st); err != nil {
			panic(err)
		}
	}

	mustRegister(&StructSchema{
		Package: "common",
		Name:    "Address",
		Fields: map[int]*FieldSchema{
			1: {ID: 1, Name: "city", Type: &TypeRef{Package: "", Name: "string", Wire: WireBinary}},
			2: {ID: 2, Name: "zip", Type: &TypeRef{Package: "", Name: "i32", Wire: WireI32}},
			3: {ID: 3, Name: "coordinates", Type: &TypeRef{
				Package: "", Name: "list<double>", Wire: WireList,
				Elem: &TypeRef{Package: "", Name: "double", Wire: WireDouble},
			}},
		},
	})

	mustRegister(&StructSchema{
		Package: "user",
		Name:    "User",
		Fields: map[int]*FieldSchema{
			1: {ID: 1, Name: "user_id", Type: &TypeRef{Package: "", Name: "i64", Wire: WireI64}},
			2: {ID: 2, Name: "display_name", Type: &TypeRef{Package: "", Name: "string", Wire: WireBinary}},
			3: {ID: 3, Name: "address", Type: &TypeRef{Package: "common", Name: "Address", Wire: WireStruct}},
			4: {ID: 4, Name: "active", Type: &TypeRef{Package: "", Name: "bool", Wire: WireBool}},
			5: {ID: 5, Name: "roles", Type: &TypeRef{
				Package: "", Name: "list<string>", Wire: WireList,
				Elem: &TypeRef{Package: "", Name: "string", Wire: WireBinary},
			}},
			6: {ID: 6, Name: "scores", Type: &TypeRef{
				Package: "", Name: "map<string,i32>", Wire: WireMap,
				Key:   &TypeRef{Package: "", Name: "string", Wire: WireBinary},
				Value: &TypeRef{Package: "", Name: "i32", Wire: WireI32},
			}},
		},
	})

	mustRegister(&StructSchema{
		Package: "catalog",
		Name:    "Product",
		Fields: map[int]*FieldSchema{
			1: {ID: 1, Name: "sku", Type: &TypeRef{Package: "", Name: "string", Wire: WireBinary}},
			2: {ID: 2, Name: "title", Type: &TypeRef{Package: "", Name: "string", Wire: WireBinary}},
			3: {ID: 3, Name: "weight_kg", Type: &TypeRef{Package: "", Name: "double", Wire: WireDouble}},
			4: {ID: 4, Name: "tags", Type: &TypeRef{
				Package: "", Name: "map<string,string>", Wire: WireMap,
				Key:   &TypeRef{Package: "", Name: "string", Wire: WireBinary},
				Value: &TypeRef{Package: "", Name: "string", Wire: WireBinary},
			}},
		},
	})

	mustRegister(&StructSchema{
		Package: "order",
		Name:    "Item",
		Fields: map[int]*FieldSchema{
			1: {ID: 1, Name: "item_id", Type: &TypeRef{Package: "", Name: "i64", Wire: WireI64}},
			2: {ID: 2, Name: "sku", Type: &TypeRef{Package: "", Name: "string", Wire: WireBinary}},
			3: {ID: 3, Name: "quantity", Type: &TypeRef{Package: "", Name: "i32", Wire: WireI32}},
			4: {ID: 4, Name: "unit_price", Type: &TypeRef{Package: "", Name: "double", Wire: WireDouble}},
			5: {ID: 5, Name: "product", Type: &TypeRef{Package: "catalog", Name: "Product", Wire: WireStruct}},
			6: {ID: 6, Name: "labels", Type: &TypeRef{
				Package: "", Name: "list<string>", Wire: WireList,
				Elem: &TypeRef{Package: "", Name: "string", Wire: WireBinary},
			}},
		},
	})

	mustRegister(&StructSchema{
		Package: "order",
		Name:    "Order",
		Fields: map[int]*FieldSchema{
			1: {ID: 1, Name: "order_id", Type: &TypeRef{Package: "", Name: "i64", Wire: WireI64}},
			2: {ID: 2, Name: "buyer", Type: &TypeRef{Package: "user", Name: "User", Wire: WireStruct}},
			3: {ID: 3, Name: "items", Type: &TypeRef{
				Package: "", Name: "list<Item>", Wire: WireList,
				Elem: &TypeRef{Package: "order", Name: "Item", Wire: WireStruct},
			}},
			4: {ID: 4, Name: "tags", Type: &TypeRef{
				Package: "", Name: "set<string>", Wire: WireSet,
				Elem: &TypeRef{Package: "", Name: "string", Wire: WireBinary},
			}},
			5: {ID: 5, Name: "attributes", Type: &TypeRef{
				Package: "", Name: "map<string,string>", Wire: WireMap,
				Key:   &TypeRef{Package: "", Name: "string", Wire: WireBinary},
				Value: &TypeRef{Package: "", Name: "string", Wire: WireBinary},
			}},
			6: {ID: 6, Name: "paid", Type: &TypeRef{Package: "", Name: "bool", Wire: WireBool}},
			7: {ID: 7, Name: "note", Type: &TypeRef{Package: "", Name: "string", Wire: WireBinary}},
			8: {ID: 8, Name: "discount", Type: &TypeRef{Package: "", Name: "double", Wire: WireDouble}},
			99: {ID: 99, Name: "legacy_extension", Type: &TypeRef{
				Package: "legacy", Name: "UnknownExtension", Wire: WireStruct,
			}},
		},
	})

	mustRegister(&StructSchema{
		Package: "order",
		Name:    "CreateOrderRequest",
		Fields: map[int]*FieldSchema{
			1: {ID: 1, Name: "order", Type: &TypeRef{Package: "order", Name: "Order", Wire: WireStruct}},
		},
	})

	if err := schema.RegisterMethod(&MethodSchema{
		Name:     "CreateOrder",
		Type:     MessageCall,
		Request:  &TypeRef{Package: "order", Name: "CreateOrderRequest", Wire: WireStruct},
		Response: &TypeRef{Package: "order", Name: "Order", Wire: WireStruct},
	}); err != nil {
		panic(err)
	}
	schema.Prepare()
	return schema
}

// BuildRichMessage encodes one deterministic cross-package message.
func BuildRichMessage() []byte {
	w := NewWireWriter()
	w.MessageBegin("CreateOrder", MessageCall, 42)
	_ = w.FieldHeader(1, WireStruct, 0)
	encodeOrder(w)
	w.Stop() // CreateOrderRequest
	return w.Bytes()
}

func encodeAddress(w *WireWriter) {
	last := 0
	last = w.FieldHeader(1, WireBinary, last)
	w.String("Shanghai / 上海")
	last = w.FieldHeader(2, WireI32, last)
	w.I32(200000)
	last = w.FieldHeader(3, WireList, last)
	w.ListBegin(WireDouble, 2)
	w.Double(31.2304)
	w.Double(121.4737)
	w.Stop() // common.Address
}

func encodeUser(w *WireWriter) {
	last := 0
	last = w.FieldHeader(1, WireI64, last)
	w.I64(9001001)
	last = w.FieldHeader(2, WireBinary, last)
	w.String("Alice 阿丽")
	last = w.FieldHeader(3, WireStruct, last)
	encodeAddress(w)
	last = w.BoolField(4, true, last)
	last = w.FieldHeader(5, WireList, last)
	w.ListBegin(WireBinary, 2)
	w.String("admin")
	w.String("buyer")
	last = w.FieldHeader(6, WireMap, last)
	w.MapBegin(WireBinary, WireI32, 2)
	w.String("login_count")
	w.I32(17)
	w.String("risk_score")
	w.I32(7)
	w.Stop() // user.User
}

func encodeProduct(w *WireWriter, sku, title string, weight float64) {
	last := 0
	last = w.FieldHeader(1, WireBinary, last)
	w.String(sku)
	last = w.FieldHeader(2, WireBinary, last)
	w.String(title)
	last = w.FieldHeader(3, WireDouble, last)
	w.Double(weight)
	last = w.FieldHeader(4, WireMap, last)
	w.MapBegin(WireBinary, WireBinary, 2)
	w.String("category")
	w.String("catalog")
	w.String("warranty")
	w.String("24m")
	w.Stop() // catalog.Product
}

func encodeItem(w *WireWriter, id int64, sku, title string, qty int32, price float64) {
	last := 0
	last = w.FieldHeader(1, WireI64, last)
	w.I64(id)
	last = w.FieldHeader(2, WireBinary, last)
	w.String(sku)
	last = w.FieldHeader(3, WireI32, last)
	w.I32(qty)
	last = w.FieldHeader(4, WireDouble, last)
	w.Double(price)
	last = w.FieldHeader(5, WireStruct, last)
	encodeProduct(w, sku+"-P", title+" product", price/100)
	last = w.FieldHeader(6, WireList, last)
	w.ListBegin(WireBinary, 2)
	w.String("new")
	w.String("gift")
	w.Stop() // order.Item
}

func encodeOrder(w *WireWriter) {
	last := 0
	last = w.FieldHeader(1, WireI64, last)
	w.I64(1000000000001)
	last = w.FieldHeader(2, WireStruct, last)
	encodeUser(w)
	last = w.FieldHeader(3, WireList, last)
	w.ListBegin(WireStruct, 2)
	encodeItem(w, 5001, "SKU-RED", "红色键盘", 2, 399.5)
	encodeItem(w, 5002, "SKU-BLUE", "蓝色鼠标", 1, 129.9)
	last = w.FieldHeader(4, WireSet, last)
	w.SetBegin(WireBinary, 3)
	w.String("priority")
	w.String("insured")
	w.String("gift-wrap")
	last = w.FieldHeader(5, WireMap, last)
	w.MapBegin(WireBinary, WireBinary, 2)
	w.String("channel")
	w.String("mobile")
	w.String("currency")
	w.String("CNY")
	last = w.BoolField(6, true, last)
	last = w.FieldHeader(7, WireBinary, last)
	w.String("请在工作日送达 / deliver on weekdays")
	last = w.FieldHeader(8, WireDouble, last)
	w.Double(0.125)

	// Schema does not know field 99. The parser must still emit and traverse it.
	last = w.FieldHeader(99, WireStruct, last)
	extLast := 0
	extLast = w.FieldHeader(1, WireI32, extLast)
	w.I32(777)
	extLast = w.BoolField(2, false, extLast)
	w.Stop() // unknown legacy extension

	// Field 100 is intentionally absent from RichSchema: it is a true unknown
	// field and must still be decoded and present in the object tree/events.
	last = w.FieldHeader(100, WireI32, last)
	w.I32(4242)

	w.Stop() // order.Order
}

// BuildRepeatedStream concatenates complete rich messages until at least
// targetBytes are present. It never truncates a message.
func BuildRepeatedStream(targetBytes int) ([]byte, int) {
	message := BuildRichMessage()
	if targetBytes <= 0 || len(message) >= targetBytes {
		return append([]byte(nil), message...), 1
	}
	count := (targetBytes + len(message) - 1) / len(message)
	stream := make([]byte, 0, count*len(message))
	for i := 0; i < count; i++ {
		stream = append(stream, message...)
	}
	return stream, count
}

// CountHandler counts semantic events without retaining them.
type CountHandler struct {
	Events     int64
	Messages   int64
	Fields     int64
	Containers int64
	Values     int64
}

// OnEvent implements Handler.
func (h *CountHandler) OnEvent(e *Event) {
	h.Events++
	switch e.Type {
	case EventMessageBegin:
		h.Messages++
	case EventFieldStart:
		h.Fields++
	case EventStructStart, EventListStart, EventSetStart, EventMapStart:
		h.Containers++
	case EventValue:
		h.Values++
	}
}

// BenchmarkRun is one measured parser pass.
type BenchmarkRun struct {
	Seconds         float64 `json:"seconds"`
	ThroughputMBps  float64 `json:"throughput_mbps"`
	Events          int64   `json:"events"`
	MemoryHighWater int64   `json:"parser_memory_high_water_bytes"`
}

// BenchmarkReport is the machine-readable performance gate evidence.
type BenchmarkReport struct {
	GeneratedAt      time.Time      `json:"generated_at"`
	Workload         string         `json:"workload"`
	GoVersion        string         `json:"go_version"`
	CPUs             int            `json:"cpus"`
	StreamBytes      int            `json:"stream_bytes"`
	MessageBytes     int            `json:"message_bytes"`
	Messages         int            `json:"messages"`
	BlockSize        int            `json:"block_size"`
	Runs             []BenchmarkRun `json:"runs"`
	ThroughputBest   float64        `json:"throughput_mbps_best"`
	ThroughputMedian float64        `json:"throughput_mbps_median"`
	MemoryHighWater  int64          `json:"memory_high_water_bytes"`
	MemoryLimitBytes int64          `json:"memory_limit_bytes"`
	ThroughputLimit  float64        `json:"throughput_limit_mbps"`
	Passed           bool           `json:"passed"`
	Error            string         `json:"error,omitempty"`
}

const MemoryLimit128KiB int64 = 128 * 1024
const ThroughputGate250MBps = 250.0
