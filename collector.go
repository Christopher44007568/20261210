package thriftcompact

// NodeKind identifies a generic decoded object node.
type NodeKind int

const (
	NodeScalar NodeKind = iota
	NodeStruct
	NodeList
	NodeSet
	NodeMap
)

// FieldNode is one struct field in the generic object tree.
type FieldNode struct {
	ID       int
	Name     string
	TypeName string
	Known    bool
	Value    *Node
}

// MapEntry is one map pair.
type MapEntry struct {
	Key   *Node
	Value *Node
}

// Node is a schema-independent decoded value tree. Binary payloads are owned
// copies when built by TreeCollector.
type Node struct {
	Kind      NodeKind
	Wire      WireType
	FieldID   int
	FieldName string
	TypeName  string
	Bool      bool
	Int       int64
	Float     float64
	Bytes     []byte
	Count     int
	Fields    []*FieldNode
	Items     []*Node
	Entries   []*MapEntry
}

// MessageObject is one complete decoded Compact message.
type MessageObject struct {
	Name      string
	Type      MessageType
	SeqID     int32
	SchemaRef string
	Root      *Node
}

// TreeCollector builds the final object tree from ordered events. It does not
// expose a partially built message: callers use Result only after Feed/Finish
// returns nil.
type TreeCollector struct {
	Messages []*MessageObject
	current  *MessageObject
	stack    []*Node
	fields   []*FieldNode
	entry    *MapEntry
}

// NewTreeCollector returns an empty tree collector.
func NewTreeCollector() *TreeCollector { return &TreeCollector{} }

// OnEvent implements Handler.
func (c *TreeCollector) OnEvent(e *Event) {
	switch e.Type {
	case EventMessageBegin:
		c.current = &MessageObject{
			Name:      e.Message.Name,
			Type:      e.Message.Type,
			SeqID:     e.Message.SeqID,
			SchemaRef: e.Message.SchemaRef,
		}
		c.Messages = append(c.Messages, c.current)
		c.stack = nil
		c.fields = nil
		c.entry = nil

	case EventMessageEnd:
		c.entry = nil

	case EventFieldStart:
		field := &FieldNode{ID: e.Field.ID, Name: e.Field.Name, TypeName: e.Field.TypeName, Known: e.Field.Known}
		if len(c.stack) > 0 && c.stack[len(c.stack)-1].Kind == NodeStruct {
			parent := c.stack[len(c.stack)-1]
			parent.Fields = append(parent.Fields, field)
		}
		c.fields = append(c.fields, field)

	case EventFieldEnd:
		if len(c.fields) > 0 {
			c.fields = c.fields[:len(c.fields)-1]
		}

	case EventStructStart:
		node := &Node{Kind: NodeStruct, Wire: WireStruct, TypeName: e.Container.TypeName, Count: e.Container.Count}
		c.attachChild(node)
		if c.current != nil && c.current.Root == nil && len(c.stack) == 0 {
			c.current.Root = node
		}
		c.stack = append(c.stack, node)

	case EventListStart, EventSetStart:
		kind := NodeList
		if e.Type == EventSetStart {
			kind = NodeSet
		}
		node := &Node{Kind: kind, Wire: e.Container.WireType, TypeName: e.Container.TypeName, Count: e.Container.Count}
		c.attachChild(node)
		c.stack = append(c.stack, node)

	case EventMapStart:
		node := &Node{Kind: NodeMap, Wire: WireMap, TypeName: e.Container.TypeName, Count: e.Container.Count}
		c.attachChild(node)
		c.stack = append(c.stack, node)

	case EventStructEnd, EventListEnd, EventSetEnd, EventMapEnd:
		if len(c.stack) > 0 {
			c.stack = c.stack[:len(c.stack)-1]
		}

	case EventValue:
		node := newScalarNode(e)
		switch e.Role {
		case RoleField:
			if len(c.fields) > 0 {
				c.fields[len(c.fields)-1].Value = node
			}
		case RoleListElement, RoleSetElement:
			if len(c.stack) > 0 {
				parent := c.stack[len(c.stack)-1]
				parent.Items = append(parent.Items, node)
			}
		case RoleMapKey:
			entry := &MapEntry{Key: node}
			c.entry = entry
			if len(c.stack) > 0 {
				parent := c.stack[len(c.stack)-1]
				parent.Entries = append(parent.Entries, entry)
			}
		case RoleMapValue:
			if c.entry != nil {
				c.entry.Value = node
				c.entry = nil
			}
		}
	}
}

// Result returns the first completed message object.
func (c *TreeCollector) Result() *MessageObject {
	if len(c.Messages) == 0 {
		return nil
	}
	return c.Messages[0]
}

func (c *TreeCollector) attachChild(node *Node) {
	if len(c.fields) > 0 && c.fields[len(c.fields)-1].Value == nil {
		c.fields[len(c.fields)-1].Value = node
		return
	}
	if len(c.stack) == 0 {
		if c.current != nil && c.current.Root == nil {
			c.current.Root = node
		}
		return
	}
	parent := c.stack[len(c.stack)-1]
	switch parent.Kind {
	case NodeList, NodeSet:
		parent.Items = append(parent.Items, node)
	case NodeMap:
		if c.entry == nil {
			c.entry = &MapEntry{}
			parent.Entries = append(parent.Entries, c.entry)
		}
		if c.entry.Key == nil {
			c.entry.Key = node
		} else {
			c.entry.Value = node
			c.entry = nil
		}
	case NodeStruct:
		// A struct child normally arrives through a FieldStart. This fallback
		// keeps direct/internal event paths well-defined.
		field := &FieldNode{Value: node}
		parent.Fields = append(parent.Fields, field)
	}
}

func newScalarNode(e *Event) *Node {
	n := &Node{
		Kind:  NodeScalar,
		Wire:  e.Value.Type,
		Bool:  e.Value.Bool,
		Int:   e.Value.Int,
		Float: e.Value.Float,
	}
	if len(e.Value.Bytes) > 0 {
		n.Bytes = cloneBytes(e.Value.Bytes)
	}
	return n
}

// DecodeMessage parses one complete Compact message and builds its object tree.
func DecodeMessage(data []byte, schema *Schema) (*MessageObject, error) {
	collector := NewTreeCollector()
	p := NewParser(Config{Schema: schema, OneMessage: true, Handler: collector})
	if err := p.FeedTo(data, collector); err != nil {
		return nil, err
	}
	if err := p.Finish(); err != nil {
		return nil, err
	}
	return collector.Result(), nil
}
