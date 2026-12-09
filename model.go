package jclass

// Constant pool tags defined by the Java Virtual Machine Specification.
const (
	CPUtf8            byte = 1
	CPInteger         byte = 3
	CPFloat           byte = 4
	CPLong            byte = 5
	CPDouble          byte = 6
	CPClass           byte = 7
	CPString          byte = 8
	CPFieldref        byte = 9
	CPMethodref       byte = 10
	CPInterfaceMethod      = 11
	CPNameAndType     byte = 12
	CPMethodHandle    byte = 15
	CPMethodType      byte = 16
	CPDynamic         byte = 17
	CPInvokeDynamic   byte = 18
	CPModule          byte = 19
	CPPackage         byte = 20
)

// Constant is one resolved constant-pool slot. Long and Double occupy two
// slots; the unused second slot is represented by OccupiesTwoSlots.
type Constant struct {
	Index            uint16 `json:"index"`
	Tag              byte   `json:"tag"`
	TagName          string `json:"tag_name"`
	Offset           int64  `json:"offset"`
	EndOffset        int64  `json:"end_offset"`
	OccupiesTwoSlots bool   `json:"occupies_two_slots,omitempty"`
	Placeholder      bool   `json:"placeholder,omitempty"`

	Text        string  `json:"text,omitempty"`
	IntValue    int32   `json:"int_value,omitempty"`
	UIntValue   uint32  `json:"uint_value,omitempty"`
	FloatValue  float32 `json:"float_value,omitempty"`
	LongValue   int64   `json:"long_value,omitempty"`
	DoubleValue float64 `json:"double_value,omitempty"`

	NameIndex                uint16 `json:"name_index,omitempty"`
	DescriptorIndex          uint16 `json:"descriptor_index,omitempty"`
	StringIndex              uint16 `json:"string_index,omitempty"`
	ClassIndex               uint16 `json:"class_index,omitempty"`
	NameAndTypeIndex         uint16 `json:"name_and_type_index,omitempty"`
	BootstrapMethodAttrIndex uint16 `json:"bootstrap_method_attr_index,omitempty"`
	ReferenceKind            uint8  `json:"reference_kind,omitempty"`
	ReferenceIndex           uint16 `json:"reference_index,omitempty"`

	Name       string `json:"name,omitempty"`
	Descriptor string `json:"descriptor,omitempty"`
	ClassName  string `json:"class_name,omitempty"`
	Value      string `json:"value,omitempty"`

	RefOffset  int64 `json:"-"`
	RefOffset2 int64 `json:"-"`
}

// Reference is one explicit constant-pool use in the class structure or a
// parsed attribute. Offset points at the index field, not the containing item.
type Reference struct {
	ID       int    `json:"id"`
	Offset   int64  `json:"offset"`
	Path     string `json:"path"`
	Kind     string `json:"kind"`
	Index    uint16 `json:"index"`
	Width    int    `json:"width,omitempty"`
	Tag      string `json:"tag,omitempty"`
	Resolved string `json:"resolved"`
}

type ClassReference struct {
	Index  uint16 `json:"index"`
	Name   string `json:"name"`
	Offset int64  `json:"offset"`
}

type TypeInfo struct {
	Descriptor string `json:"descriptor"`
	JavaType   string `json:"java_type"`
	Kind       string `json:"kind"`
	Dimensions int    `json:"dimensions"`
	ClassName  string `json:"class_name,omitempty"`
}

type MethodSignature struct {
	Parameters []TypeInfo `json:"parameters"`
	Return     TypeInfo   `json:"return"`
}

// Attribute is the common attribute envelope. Known attributes carry typed
// details; unknown attributes retain their name, offset and declared length
// so the next structure can be found by length without a second scan.
type Attribute struct {
	NameIndex     uint16       `json:"name_index"`
	Name          string       `json:"name"`
	Offset        int64        `json:"offset"`
	NameOffset    int64        `json:"name_offset"`
	Length        uint32       `json:"length"`
	PayloadOffset int64        `json:"payload_offset"`
	Kind          string       `json:"kind"`
	Unknown       bool         `json:"unknown,omitempty"`
	Details       any          `json:"details,omitempty"`
	Children      []*Attribute `json:"children,omitempty"`
}

type Member struct {
	Ordinal          int                `json:"ordinal"`
	Kind             string             `json:"kind"`
	AccessFlags      uint16             `json:"access_flags"`
	AccessFlagsNames []string           `json:"access_flags_names"`
	Offset           int64              `json:"offset"`
	NameIndex        uint16             `json:"name_index"`
	Name             string             `json:"name"`
	NameOffset       int64              `json:"name_offset"`
	DescriptorIndex  uint16             `json:"descriptor_index"`
	Descriptor       string             `json:"descriptor"`
	DescriptorOffset int64              `json:"descriptor_offset"`
	JavaSignature    string             `json:"java_signature,omitempty"`
	GenericSignature string             `json:"generic_signature,omitempty"`
	DescriptorInfo   *MethodSignature   `json:"descriptor_info,omitempty"`
	FieldType        *TypeInfo          `json:"field_type,omitempty"`
	ConstantValue    *ConstantValueInfo `json:"constant_value,omitempty"`
	Exceptions       []ClassReference   `json:"exceptions,omitempty"`
	Code             *CodeInfo          `json:"code,omitempty"`
	Attributes       []*Attribute       `json:"attributes"`
}

type ConstantValueInfo struct {
	Index  uint16 `json:"index"`
	Offset int64  `json:"offset"`
	Tag    string `json:"tag"`
	Value  string `json:"value"`
}

type ExceptionEntry struct {
	StartPC     uint16 `json:"start_pc"`
	EndPC       uint16 `json:"end_pc"`
	HandlerPC   uint16 `json:"handler_pc"`
	CatchIndex  uint16 `json:"catch_index"`
	CatchClass  string `json:"catch_class,omitempty"`
	CatchOffset int64  `json:"catch_offset"`
}

type CodeInfo struct {
	MaxStack         uint16           `json:"max_stack"`
	MaxLocals        uint16           `json:"max_locals"`
	CodeLength       uint32           `json:"code_length"`
	CodeOffset       int64            `json:"code_offset"`
	BytecodeRefCount int              `json:"bytecode_reference_count"`
	ExceptionTable   []ExceptionEntry `json:"exception_table"`
	Attributes       []*Attribute     `json:"attributes"`
}

type Stats struct {
	BytesConsumed          int64 `json:"bytes_consumed"`
	ConstantPoolCount      int   `json:"constant_pool_count"`
	ConstantEntries        int   `json:"constant_entries"`
	InterfaceCount         int   `json:"interface_count"`
	FieldCount             int   `json:"field_count"`
	MethodCount            int   `json:"method_count"`
	ClassAttributeCount    int   `json:"class_attribute_count"`
	FieldAttributeCount    int   `json:"field_attribute_count"`
	MethodAttributeCount   int   `json:"method_attribute_count"`
	NestedAttributeCount   int   `json:"nested_attribute_count"`
	UnknownAttributeCount  int   `json:"unknown_attribute_count"`
	ReferenceCount         int   `json:"reference_count"`
	BytecodeReferenceCount int   `json:"bytecode_reference_count"`
}

type Report struct {
	Magic             uint32           `json:"magic"`
	MagicHex          string           `json:"magic_hex"`
	MinorVersion      uint16           `json:"minor_version"`
	MajorVersion      uint16           `json:"major_version"`
	ConstantPoolCount uint16           `json:"constant_pool_count"`
	ConstantPool      []Constant       `json:"constant_pool"`
	AccessFlags       uint16           `json:"access_flags"`
	AccessFlagsNames  []string         `json:"access_flags_names"`
	ThisClassIndex    uint16           `json:"this_class_index"`
	ClassName         string           `json:"class_name"`
	ThisClassOffset   int64            `json:"this_class_offset"`
	SuperClassIndex   uint16           `json:"super_class_index"`
	SuperClassName    string           `json:"super_class_name,omitempty"`
	SuperClassOffset  int64            `json:"super_class_offset"`
	Interfaces        []ClassReference `json:"interfaces"`
	Fields            []*Member        `json:"fields"`
	Methods           []*Member        `json:"methods"`
	Attributes        []*Attribute     `json:"attributes"`
	GenericSignature  string           `json:"generic_signature,omitempty"`
	References        []Reference      `json:"references"`
	Stats             Stats            `json:"stats"`
	Error             *ParseError      `json:"error,omitempty"`
}

type Options struct {
	BufferSize        int
	ScanBytecode      bool
	MaxAttributeDepth int
}

func DefaultOptions() Options {
	return Options{BufferSize: defaultBufferSize, ScanBytecode: true, MaxAttributeDepth: 32}
}

// Pool is the direct-index constant pool. Index zero is unused as in class
// files.
type Pool struct {
	Entries []Constant
}
