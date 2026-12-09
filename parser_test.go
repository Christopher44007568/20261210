package thriftcompact

import (
	"strings"
	"testing"
)

func fieldNode(t *testing.T, node *Node, id int) *FieldNode {
	t.Helper()
	if node == nil {
		t.Fatalf("expected non-nil node before field %d", id)
	}
	for _, field := range node.Fields {
		if field.ID == id {
			return field
		}
	}
	t.Fatalf("field %d not found in node %s (fields=%d)", id, node.TypeName, len(node.Fields))
	return nil
}

func scalarNode(t *testing.T, node *Node, id int) *Node {
	t.Helper()
	field := fieldNode(t, node, id)
	if field.Value == nil {
		t.Fatalf("field %d has no value", id)
	}
	return field.Value
}

func TestRichMessageObjectTreeAndCrossPackageSchema(t *testing.T) {
	schema := RichSchema()
	message, err := DecodeMessage(BuildRichMessage(), schema)
	if err != nil {
		t.Fatalf("DecodeMessage: %v", err)
	}
	if message.Name != "CreateOrder" || message.Type != MessageCall || message.SeqID != 42 {
		t.Fatalf("unexpected envelope: %+v", message)
	}
	if message.SchemaRef != "order.CreateOrderRequest" {
		t.Fatalf("schema root=%q", message.SchemaRef)
	}
	if message.Root == nil || message.Root.Kind != NodeStruct {
		t.Fatalf("root missing: %+v", message.Root)
	}

	order := fieldNode(t, message.Root, 1).Value
	if order == nil || order.TypeName != "order.Order" {
		t.Fatalf("order node=%+v", order)
	}
	if got := scalarNode(t, order, 1).Int; got != 1000000000001 {
		t.Fatalf("order_id=%d", got)
	}
	if !scalarNode(t, order, 6).Bool {
		t.Fatal("paid should be true")
	}
	if got := scalarNode(t, order, 8).Float; got != 0.125 {
		t.Fatalf("discount=%v", got)
	}
	if note := scalarNode(t, order, 7); !strings.Contains(string(note.Bytes), "deliver on weekdays") {
		t.Fatalf("note=%q", note.Bytes)
	}

	buyer := fieldNode(t, order, 2).Value
	if buyer.TypeName != "user.User" {
		t.Fatalf("buyer type=%q", buyer.TypeName)
	}
	if got := scalarNode(t, buyer, 1).Int; got != 9001001 {
		t.Fatalf("user_id=%d", got)
	}
	if name := scalarNode(t, buyer, 2); string(name.Bytes) != "Alice 阿丽" {
		t.Fatalf("display_name=%q", name.Bytes)
	}
	if !scalarNode(t, buyer, 4).Bool {
		t.Fatal("user active should be true")
	}

	address := fieldNode(t, buyer, 3).Value
	if address.TypeName != "common.Address" {
		t.Fatalf("address type=%q", address.TypeName)
	}
	if city := scalarNode(t, address, 1); !strings.Contains(string(city.Bytes), "Shanghai") {
		t.Fatalf("city=%q", city.Bytes)
	}
	if zip := scalarNode(t, address, 2); zip.Int != 200000 {
		t.Fatalf("zip=%d", zip.Int)
	}
	coords := scalarNode(t, address, 3)
	if coords.Kind != NodeList || len(coords.Items) != 2 || coords.Items[0].Float != 31.2304 || coords.Items[1].Float != 121.4737 {
		t.Fatalf("coords=%+v", coords)
	}

	roles := scalarNode(t, buyer, 5)
	if roles.Kind != NodeList || len(roles.Items) != 2 || string(roles.Items[1].Bytes) != "buyer" {
		t.Fatalf("roles=%+v", roles)
	}
	scores := scalarNode(t, buyer, 6)
	if scores.Kind != NodeMap || len(scores.Entries) != 2 ||
		string(scores.Entries[0].Key.Bytes) != "login_count" || scores.Entries[0].Value.Int != 17 ||
		string(scores.Entries[1].Key.Bytes) != "risk_score" || scores.Entries[1].Value.Int != 7 {
		t.Fatalf("scores=%+v", scores.Entries)
	}

	items := scalarNode(t, order, 3)
	if items.Kind != NodeList || len(items.Items) != 2 {
		t.Fatalf("items count=%d", len(items.Items))
	}
	first := items.Items[0]
	if first.TypeName != "order.Item" || scalarNode(t, first, 1).Int != 5001 {
		t.Fatalf("first item=%+v", first)
	}
	product := fieldNode(t, first, 5).Value
	if product.TypeName != "catalog.Product" {
		t.Fatalf("product type=%q", product.TypeName)
	}
	if title := scalarNode(t, product, 2); !strings.Contains(string(title.Bytes), "红色键盘 product") {
		t.Fatalf("product title=%q", title.Bytes)
	}
	if labels := scalarNode(t, first, 6); len(labels.Items) != 2 {
		t.Fatalf("labels=%+v", labels)
	}
	second := items.Items[1]
	if scalarNode(t, second, 4).Float != 129.9 {
		t.Fatalf("second price=%v", scalarNode(t, second, 4).Float)
	}

	tags := scalarNode(t, order, 4)
	if tags.Kind != NodeSet || len(tags.Items) != 3 || string(tags.Items[2].Bytes) != "gift-wrap" {
		t.Fatalf("tags=%+v", tags)
	}
	attributes := scalarNode(t, order, 5)
	if attributes.Kind != NodeMap || len(attributes.Entries) != 2 ||
		string(attributes.Entries[1].Key.Bytes) != "currency" || string(attributes.Entries[1].Value.Bytes) != "CNY" {
		t.Fatalf("attributes=%+v", attributes.Entries)
	}

	legacy := fieldNode(t, order, 99)
	if !legacy.Known || legacy.Value == nil || legacy.Value.Kind != NodeStruct {
		t.Fatalf("schema-declared legacy reference was not traversed: %+v", legacy)
	}
	if scalarNode(t, legacy.Value, 1).Int != 777 || scalarNode(t, legacy.Value, 2).Bool {
		t.Fatalf("legacy extension values wrong: %+v", legacy.Value.Fields)
	}
	unknown := fieldNode(t, order, 100)
	if unknown.Known || unknown.Name != "" || unknown.Value == nil || unknown.Value.Int != 4242 {
		t.Fatalf("true unknown field 100 was skipped or misdecoded: %+v", unknown)
	}
}

func TestFeedEventSequenceIsCompleteAndOrdered(t *testing.T) {
	parser := NewParser(Config{Schema: RichSchema()})
	events, err := parser.Feed(BuildRichMessage())
	if err != nil {
		t.Fatal(err)
	}
	if err := parser.Finish(); err != nil {
		t.Fatal(err)
	}
	if len(events) < 150 {
		t.Fatalf("only %d events", len(events))
	}

	var containers []EventType
	var fields []int
	for index, event := range events {
		if event.Seq != uint64(index) {
			t.Fatalf("event %d has seq %d (duplicate/gap)", index, event.Seq)
		}
		switch event.Type {
		case EventStructStart, EventListStart, EventSetStart, EventMapStart:
			containers = append(containers, event.Type)
		case EventStructEnd:
			if len(containers) == 0 || containers[len(containers)-1] != EventStructStart {
				t.Fatalf("unbalanced struct end at %d", index)
			}
			containers = containers[:len(containers)-1]
		case EventListEnd:
			if len(containers) == 0 || containers[len(containers)-1] != EventListStart {
				t.Fatalf("unbalanced list end at %d", index)
			}
			containers = containers[:len(containers)-1]
		case EventSetEnd:
			if len(containers) == 0 || containers[len(containers)-1] != EventSetStart {
				t.Fatalf("unbalanced set end at %d", index)
			}
			containers = containers[:len(containers)-1]
		case EventMapEnd:
			if len(containers) == 0 || containers[len(containers)-1] != EventMapStart {
				t.Fatalf("unbalanced map end at %d", index)
			}
			containers = containers[:len(containers)-1]
		case EventFieldStart:
			fields = append(fields, event.FieldID)
		case EventFieldEnd:
			if len(fields) == 0 || fields[len(fields)-1] != event.FieldID {
				t.Fatalf("field end mismatch at %d: id=%d stack=%v", index, event.FieldID, fields)
			}
			fields = fields[:len(fields)-1]
		}
	}
	if len(containers) != 0 || len(fields) != 0 {
		t.Fatalf("unclosed frames containers=%v fields=%v", containers, fields)
	}

	binaryValues := 0
	for _, event := range events {
		if event.Type == EventValue && event.Value.Type == WireBinary && len(event.Value.Bytes) > 0 {
			binaryValues++
		}
	}
	if binaryValues < 10 {
		t.Fatalf("expected many binary values, got %d", binaryValues)
	}
}
