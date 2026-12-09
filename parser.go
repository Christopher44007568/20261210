package jclass

import (
	"bytes"
	"errors"
	"fmt"
	"io"
	"os"
)

// Parser owns one one-pass class-file parse.
type Parser struct {
	r       *Reader
	opts    Options
	report  *Report
	pool    *Pool
	refs    []Reference
	nextRef int
	err     *ParseError
	depth   int
}

// ParseReader parses a class stream from r in one pass. The returned report
// is non-nil even when a ParseError is returned, and contains everything
// successfully decoded before the first error.
func ParseReader(r io.Reader, options ...Options) (*Report, error) {
	opts := DefaultOptions()
	if len(options) > 0 {
		opts = options[0]
		if opts.BufferSize <= 0 {
			opts.BufferSize = defaultBufferSize
		}
		if opts.MaxAttributeDepth <= 0 {
			opts.MaxAttributeDepth = 32
		}
	}

	report := &Report{
		Interfaces: []ClassReference{},
		Fields:     []*Member{},
		Methods:    []*Member{},
		Attributes: []*Attribute{},
		References: []Reference{},
	}
	parser := &Parser{
		r:      NewReaderSize(r, opts.BufferSize),
		opts:   opts,
		report: report,
	}

	err := parser.parse()
	report.References = parser.refs
	report.Stats.ReferenceCount = len(parser.refs)
	report.Stats.BytesConsumed = parser.r.Offset()
	if err != nil {
		if pe, ok := AsParseError(err); ok {
			report.Error = pe
		} else {
			report.Error = parseError(ErrReadFailed, parser.r.Offset(), "%v", err)
		}
		return report, err
	}
	return report, nil
}

// ParseBytes is the convenience entry used by tests and generators.
func ParseBytes(data []byte, options ...Options) (*Report, error) {
	return ParseReader(bytes.NewReader(data), options...)
}

// ParseFile streams a class file from disk without reading the whole file.
func ParseFile(path string, options ...Options) (*Report, error) {
	file, err := os.Open(path)
	if err != nil {
		return nil, parseError(ErrReadFailed, 0, "open %s: %v", path, err)
	}
	defer file.Close()
	return ParseReader(file, options...)
}

func (p *Parser) fail(code string, offset int64, format string, args ...any) *ParseError {
	p.err = parseError(code, offset, format, args...)
	return p.err
}

func (p *Parser) addReference(kind, path string, offset int64, index uint16, resolved string, width ...int) Reference {
	p.nextRef++
	reference := Reference{
		ID:       p.nextRef,
		Offset:   offset,
		Path:     path,
		Kind:     kind,
		Index:    index,
		Width:    2,
		Resolved: resolved,
	}
	if len(width) > 0 && width[0] > 0 {
		reference.Width = width[0]
	}
	if entry, err := p.pool.Entry(index); err == nil {
		reference.Tag = cpTagName(entry.Tag)
	}
	p.refs = append(p.refs, reference)
	return reference
}

func (p *Parser) resolveClassReference(path string, offset int64, index uint16) (string, error) {
	if index == 0 {
		p.addReference("class_reference", path, offset, 0, "<none>")
		return "", nil
	}
	name, err := p.pool.ClassName(index)
	if err != nil {
		return "", p.referenceError(offset, index, err)
	}
	p.addReference("class_reference", path, offset, index, name)
	return name, nil
}

func (p *Parser) resolveUTF8Reference(kind, path string, offset int64, index uint16) (string, error) {
	text, err := p.pool.UTF8(index)
	if err != nil {
		return "", p.referenceError(offset, index, err)
	}
	p.addReference(kind, path, offset, index, text)
	return text, nil
}

func (p *Parser) parse() error {
	magicOffset := p.r.Offset()
	magic, err := p.r.u32()
	if err != nil {
		return err
	}
	p.report.Magic = magic
	p.report.MagicHex = fmt.Sprintf("0x%08X", magic)
	if magic != 0xCAFEBABE {
		return p.fail(ErrBadMagic, magicOffset, "invalid class magic %s; expected 0xCAFEBABE", p.report.MagicHex)
	}

	if p.report.MinorVersion, err = p.r.u16(); err != nil {
		return err
	}
	if p.report.MajorVersion, err = p.r.u16(); err != nil {
		return err
	}

	if err := p.parseConstantPool(); err != nil {
		return err
	}

	accessOffset := p.r.Offset()
	accessFlags, err := p.r.u16()
	if err != nil {
		return err
	}
	p.report.AccessFlags = accessFlags
	p.report.AccessFlagsNames = AccessFlagNames("class", accessFlags)
	_ = accessOffset

	thisOffset := p.r.Offset()
	thisIndex, err := p.r.u16()
	if err != nil {
		return err
	}
	p.report.ThisClassIndex = thisIndex
	p.report.ThisClassOffset = thisOffset
	className, err := p.resolveClassReference("class.this_class", thisOffset, thisIndex)
	if err != nil {
		return err
	}
	p.report.ClassName = className

	superOffset := p.r.Offset()
	superIndex, err := p.r.u16()
	if err != nil {
		return err
	}
	p.report.SuperClassIndex = superIndex
	p.report.SuperClassOffset = superOffset
	superName, err := p.resolveClassReference("class.super_class", superOffset, superIndex)
	if err != nil {
		return err
	}
	p.report.SuperClassName = superName

	interfaceCount, err := p.r.u16()
	if err != nil {
		return err
	}
	p.report.Stats.InterfaceCount = int(interfaceCount)
	for i := 0; i < int(interfaceCount); i++ {
		offset := p.r.Offset()
		index, err := p.r.u16()
		if err != nil {
			return err
		}
		name, err := p.resolveClassReference(fmt.Sprintf("class.interfaces[%d]", i), offset, index)
		if err != nil {
			return err
		}
		p.report.Interfaces = append(p.report.Interfaces, ClassReference{Index: index, Name: name, Offset: offset})
	}

	fieldCount, err := p.r.u16()
	if err != nil {
		return err
	}
	for i := 0; i < int(fieldCount); i++ {
		member, err := p.parseMember("field", i)
		if err != nil {
			return err
		}
		p.report.Fields = append(p.report.Fields, member)
		p.report.Stats.FieldCount++
	}

	methodCount, err := p.r.u16()
	if err != nil {
		return err
	}
	for i := 0; i < int(methodCount); i++ {
		member, err := p.parseMember("method", i)
		if err != nil {
			return err
		}
		p.report.Methods = append(p.report.Methods, member)
		p.report.Stats.MethodCount++
	}

	attributeCount, err := p.r.u16()
	if err != nil {
		return err
	}
	attributes, err := p.parseAttributes(p.r, "class.attributes", int(attributeCount))
	if err != nil {
		return err
	}
	p.report.Attributes = attributes
	p.report.Stats.ClassAttributeCount = len(attributes)
	for _, attribute := range attributes {
		if attribute.Name == "Signature" {
			if info, ok := attribute.Details.(*SignatureInfo); ok {
				p.report.GenericSignature = info.Signature
			}
		}
	}

	var trailing [1]byte
	if err := p.r.readFull(trailing[:]); err == nil {
		return p.fail(ErrTrailingBytes, p.r.Offset()-1, "unexpected byte after final class attribute")
	} else if !isEOF(err) {
		return truncationError(p.r.Offset(), err)
	}
	return nil
}

func isEOF(err error) bool {
	return errors.Is(err, io.EOF)
}

func (p *Parser) parseMember(kind string, ordinal int) (*Member, error) {
	start := p.r.Offset()
	accessFlags, err := p.r.u16()
	if err != nil {
		return nil, err
	}
	nameOffset := p.r.Offset()
	nameIndex, err := p.r.u16()
	if err != nil {
		return nil, err
	}
	descriptorOffset := p.r.Offset()
	descriptorIndex, err := p.r.u16()
	if err != nil {
		return nil, err
	}

	name, err := p.resolveUTF8Reference(kind+"_name", fmt.Sprintf("%s[%d].name_index", kind+"s", ordinal), nameOffset, nameIndex)
	if err != nil {
		return nil, err
	}
	descriptor, err := p.resolveUTF8Reference(kind+"_descriptor", fmt.Sprintf("%s[%d].descriptor_index", kind+"s", ordinal), descriptorOffset, descriptorIndex)
	if err != nil {
		return nil, err
	}

	member := &Member{
		Ordinal:          ordinal,
		Kind:             kind,
		AccessFlags:      accessFlags,
		AccessFlagsNames: AccessFlagNames(kind, accessFlags),
		Offset:           start,
		NameIndex:        nameIndex,
		Name:             name,
		NameOffset:       nameOffset,
		DescriptorIndex:  descriptorIndex,
		Descriptor:       descriptor,
		DescriptorOffset: descriptorOffset,
		Attributes:       []*Attribute{},
	}

	if kind == "method" {
		signature, err := ParseMethodDescriptor(descriptor)
		if err != nil {
			return nil, p.fail(ErrBadDescriptor, descriptorOffset, "%v", err)
		}
		member.DescriptorInfo = &signature
		javaSignature, err := JavaMethodSignature(p.report.ClassName, name, descriptor)
		if err != nil {
			return nil, p.fail(ErrBadDescriptor, descriptorOffset, "%v", err)
		}
		member.JavaSignature = javaSignature
	} else {
		fieldType, _, err := parseFieldType(descriptor, 0)
		if err != nil {
			return nil, p.fail(ErrBadDescriptor, descriptorOffset, "%v", err)
		}
		member.FieldType = &fieldType
	}

	attributeCount, err := p.r.u16()
	if err != nil {
		return nil, err
	}
	parentPath := fmt.Sprintf("%s[%d].attributes", kind+"s", ordinal)
	attributes, err := p.parseAttributes(p.r, parentPath, int(attributeCount))
	if err != nil {
		return nil, err
	}
	member.Attributes = attributes

	for _, attribute := range attributes {
		switch attribute.Name {
		case "Signature":
			if info, ok := attribute.Details.(*SignatureInfo); ok {
				member.GenericSignature = info.Signature
			}
		case "ConstantValue":
			if info, ok := attribute.Details.(*ConstantValueInfo); ok {
				member.ConstantValue = info
			}
		case "Exceptions":
			if info, ok := attribute.Details.(*ExceptionsInfo); ok {
				member.Exceptions = info.Entries
			}
		case "Code":
			if code, ok := attribute.Details.(*CodeInfo); ok {
				member.Code = code
			}
		}
	}
	if kind == "field" {
		p.report.Stats.FieldAttributeCount += len(attributes)
	} else {
		p.report.Stats.MethodAttributeCount += len(attributes)
	}
	return member, nil
}

func AccessFlagNames(kind string, flags uint16) []string {
	type flagName struct {
		bit  uint16
		name string
	}
	var definitions []flagName
	switch kind {
	case "class":
		definitions = []flagName{
			{0x0001, "PUBLIC"}, {0x0010, "FINAL"}, {0x0020, "SUPER"},
			{0x0200, "INTERFACE"}, {0x0400, "ABSTRACT"}, {0x1000, "SYNTHETIC"},
			{0x2000, "ANNOTATION"}, {0x4000, "ENUM"}, {0x8000, "MODULE"},
		}
	case "field":
		definitions = []flagName{
			{0x0001, "PUBLIC"}, {0x0002, "PRIVATE"}, {0x0004, "PROTECTED"},
			{0x0008, "STATIC"}, {0x0010, "FINAL"}, {0x0040, "VOLATILE"},
			{0x0080, "TRANSIENT"}, {0x1000, "SYNTHETIC"}, {0x4000, "ENUM"},
		}
	case "method":
		definitions = []flagName{
			{0x0001, "PUBLIC"}, {0x0002, "PRIVATE"}, {0x0004, "PROTECTED"},
			{0x0008, "STATIC"}, {0x0010, "FINAL"}, {0x0020, "SYNCHRONIZED"},
			{0x0040, "BRIDGE"}, {0x0080, "VARARGS"}, {0x0100, "NATIVE"},
			{0x0400, "ABSTRACT"}, {0x0800, "STRICT"}, {0x1000, "SYNTHETIC"},
		}
	}
	names := make([]string, 0)
	for _, definition := range definitions {
		if flags&definition.bit != 0 {
			names = append(names, definition.name)
		}
	}
	return names
}
