package thriftcompact

import "sync"

// TypeRef is a schema-declared type. Wire types are authoritative on the wire;
// Package/Name and child refs only add source-level identity for cross-package
// struct references and container element/map slot types.
type TypeRef struct {
	Package string
	Name    string
	Wire    WireType
	Elem    *TypeRef
	Key     *TypeRef
	Value   *TypeRef
	qual    string
}

// Qualified returns package.Name, or Name when no package is present.
func (r *TypeRef) Qualified() string {
	if r == nil {
		return ""
	}
	if r.qual != "" {
		return r.qual
	}
	if r.Package == "" {
		return r.Name
	}
	return r.Package + "." + r.Name
}

// FieldSchema describes one named field in a package-qualified struct.
type FieldSchema struct {
	ID   int
	Name string
	Type *TypeRef
}

// StructSchema is a Thrift struct (including exceptions and request/response
// wrappers) from one package.
type StructSchema struct {
	Package string
	Name    string
	Fields  map[int]*FieldSchema
	qual    string
}

// Qualified returns package.Name.
func (s *StructSchema) Qualified() string {
	if s == nil {
		return ""
	}
	if s.qual != "" {
		return s.qual
	}
	if s.Package == "" {
		return s.Name
	}
	return s.Package + "." + s.Name
}

// MethodSchema maps a Compact message name and envelope kind to the struct
// used by that RPC direction.
type MethodSchema struct {
	Name     string
	Type     MessageType
	Request  *TypeRef
	Response *TypeRef
}

// Schema is a small programmatic cross-package type registry. It does not affect
// wire parsing: unknown schema entries and unknown fields remain observable.
type Schema struct {
	Structs     map[string]*StructSchema
	Methods     map[string]*MethodSchema
	prepareOnce sync.Once
}

// NewSchema creates an empty registry.
func NewSchema() *Schema {
	return &Schema{Structs: make(map[string]*StructSchema), Methods: make(map[string]*MethodSchema)}
}

// Prepare precomputes package-qualified names for all registered references.
// Parsers call it automatically; it is safe to call repeatedly.
func (s *Schema) Prepare() {
	if s == nil {
		return
	}
	s.prepareOnce.Do(func() {
		for _, st := range s.Structs {
			if st.Package == "" {
				st.qual = st.Name
			} else {
				st.qual = st.Package + "." + st.Name
			}
			for _, field := range st.Fields {
				prepareTypeRefQualifiers(field.Type)
			}
		}
		for _, method := range s.Methods {
			prepareTypeRefQualifiers(method.Request)
			prepareTypeRefQualifiers(method.Response)
		}
	})
}

func prepareTypeRefQualifiers(ref *TypeRef) {
	if ref == nil {
		return
	}
	if ref.Package == "" {
		ref.qual = ref.Name
	} else {
		ref.qual = ref.Package + "." + ref.Name
	}
	prepareTypeRefQualifiers(ref.Elem)
	prepareTypeRefQualifiers(ref.Key)
	prepareTypeRefQualifiers(ref.Value)
}

// RegisterStruct adds a struct by its package-qualified name.
func (s *Schema) RegisterStruct(st *StructSchema) error {
	if s == nil || st == nil {
		return &ParseError{Code: ErrSchemaConflict, Message: "nil schema or struct"}
	}
	key := st.Qualified()
	if key == "" {
		return &ParseError{Code: ErrSchemaConflict, Message: "struct has no package-qualified name"}
	}
	if _, exists := s.Structs[key]; exists {
		return &ParseError{Code: ErrSchemaConflict, Message: "duplicate struct schema " + key}
	}
	if st.Fields == nil {
		st.Fields = make(map[int]*FieldSchema)
	}
	s.Structs[key] = st
	return nil
}

// RegisterMethod adds an RPC method descriptor.
func (s *Schema) RegisterMethod(m *MethodSchema) error {
	if s == nil || m == nil || m.Name == "" {
		return &ParseError{Code: ErrSchemaConflict, Message: "nil method or empty method name"}
	}
	if _, exists := s.Methods[m.Name]; exists {
		return &ParseError{Code: ErrSchemaConflict, Message: "duplicate method schema " + m.Name}
	}
	s.Methods[m.Name] = m
	return nil
}

// StructFor resolves a type reference to a registered struct.
func (s *Schema) StructFor(ref *TypeRef) *StructSchema {
	if s == nil || ref == nil || ref.Wire != WireStruct {
		return nil
	}
	return s.Structs[ref.Qualified()]
}

// RootForMessage resolves the request/response/exception struct for an envelope.
func (s *Schema) RootForMessage(name string, typ MessageType) *StructSchema {
	if s == nil {
		return nil
	}
	m := s.Methods[name]
	if m == nil {
		return nil
	}
	var ref *TypeRef
	switch typ {
	case MessageCall, MessageOneway:
		ref = m.Request
	case MessageReply:
		ref = m.Response
	case MessageException:
		if m.Response != nil && m.Response.Wire == WireStruct {
			ref = m.Response
		}
	}
	return s.StructFor(ref)
}

// MustRegisterStruct is a test/helper convenience that panics on duplicate.
func (s *Schema) MustRegisterStruct(st *StructSchema) *Schema {
	if err := s.RegisterStruct(st); err != nil {
		panic(err)
	}
	return s
}

// MustRegisterMethod is a test/helper convenience that panics on duplicate.
func (s *Schema) MustRegisterMethod(m *MethodSchema) *Schema {
	if err := s.RegisterMethod(m); err != nil {
		panic(err)
	}
	return s
}
