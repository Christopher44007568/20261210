package jclass

import (
	"fmt"
)

type SignatureInfo struct {
	SignatureIndex uint16 `json:"signature_index"`
	Signature      string `json:"signature"`
}

type SourceFileInfo struct {
	SourceFileIndex uint16 `json:"source_file_index"`
	SourceFile      string `json:"source_file"`
}

type SourceDebugExtensionInfo struct {
	Length int    `json:"length"`
	Text   string `json:"text"`
}

type ExceptionsInfo struct {
	Entries []ClassReference `json:"entries"`
}

type InnerClassEntry struct {
	Offset           int64    `json:"offset"`
	InnerClassIndex  uint16   `json:"inner_class_index"`
	InnerClassName   string   `json:"inner_class_name"`
	OuterClassIndex  uint16   `json:"outer_class_index"`
	OuterClassName   string   `json:"outer_class_name,omitempty"`
	InnerNameIndex   uint16   `json:"inner_name_index"`
	InnerName        string   `json:"inner_name,omitempty"`
	AccessFlags      uint16   `json:"access_flags"`
	AccessFlagsNames []string `json:"access_flags_names"`
}

type InnerClassesInfo struct {
	Entries []InnerClassEntry `json:"entries"`
}

type EnclosingMethodInfo struct {
	ClassIndex  uint16 `json:"class_index"`
	ClassName   string `json:"class_name"`
	MethodIndex uint16 `json:"method_index"`
	MethodName  string `json:"method_name,omitempty"`
	Descriptor  string `json:"descriptor,omitempty"`
}

type LineNumberEntry struct {
	StartPC    uint16 `json:"start_pc"`
	LineNumber uint16 `json:"line_number"`
	Offset     int64  `json:"offset"`
}

type LineNumberTableInfo struct {
	Entries []LineNumberEntry `json:"entries"`
}

type LocalVariableEntry struct {
	StartPC         uint16 `json:"start_pc"`
	Length          uint16 `json:"length"`
	NameIndex       uint16 `json:"name_index"`
	Name            string `json:"name"`
	DescriptorIndex uint16 `json:"descriptor_index"`
	Descriptor      string `json:"descriptor"`
	Index           uint16 `json:"index"`
}

type LocalVariableTableInfo struct {
	Entries []LocalVariableEntry `json:"entries"`
}

type LocalVariableTypeEntry struct {
	StartPC        uint16 `json:"start_pc"`
	Length         uint16 `json:"length"`
	NameIndex      uint16 `json:"name_index"`
	Name           string `json:"name"`
	SignatureIndex uint16 `json:"signature_index"`
	Signature      string `json:"signature"`
	Index          uint16 `json:"index"`
}

type LocalVariableTypeTableInfo struct {
	Entries []LocalVariableTypeEntry `json:"entries"`
}

type VerificationType struct {
	Tag        byte   `json:"tag"`
	TagName    string `json:"tag_name"`
	Offset     int64  `json:"offset"`
	ClassIndex uint16 `json:"class_index,omitempty"`
	ClassName  string `json:"class_name,omitempty"`
}

type StackMapFrame struct {
	FrameType     byte               `json:"frame_type"`
	FrameKind     string             `json:"frame_kind"`
	OffsetDelta   uint16             `json:"offset_delta"`
	RemovedLocals int                `json:"removed_locals,omitempty"`
	Offset        int64              `json:"offset"`
	Locals        []VerificationType `json:"locals,omitempty"`
	Stack         []VerificationType `json:"stack,omitempty"`
}

type StackMapTableInfo struct {
	FrameCount uint16          `json:"frame_count"`
	Frames     []StackMapFrame `json:"frames"`
}

type BootstrapArgument struct {
	Index    uint16 `json:"index"`
	Resolved string `json:"resolved"`
	Offset   int64  `json:"offset"`
}

type BootstrapMethod struct {
	MethodRefIndex uint16              `json:"bootstrap_method_ref"`
	MethodRef      string              `json:"method_ref"`
	Arguments      []BootstrapArgument `json:"arguments"`
}

type BootstrapMethodsInfo struct {
	Methods []BootstrapMethod `json:"methods"`
}

type MethodParameter struct {
	NameIndex        uint16   `json:"name_index"`
	Name             string   `json:"name"`
	AccessFlags      uint16   `json:"access_flags"`
	AccessFlagsNames []string `json:"access_flags_names"`
}

type MethodParametersInfo struct {
	Parameters []MethodParameter `json:"parameters"`
}

type RequiresEntry struct {
	Index        uint16 `json:"requires_index"`
	Name         string `json:"name"`
	Flags        uint16 `json:"flags"`
	VersionIndex uint16 `json:"version_index"`
	Version      string `json:"version,omitempty"`
}

type ExportsEntry struct {
	Index     uint16   `json:"exports_index"`
	Name      string   `json:"name"`
	Flags     uint16   `json:"flags"`
	ToIndices []uint16 `json:"exports_to_indices"`
	ToNames   []string `json:"exports_to_names"`
}

type OpensEntry struct {
	Index     uint16   `json:"opens_index"`
	Name      string   `json:"name"`
	Flags     uint16   `json:"flags"`
	ToIndices []uint16 `json:"opens_to_indices"`
	ToNames   []string `json:"opens_to_names"`
}

type ProvidesEntry struct {
	Index       uint16   `json:"provides_index"`
	Name        string   `json:"name"`
	WithIndices []uint16 `json:"provides_with_indices"`
	WithNames   []string `json:"provides_with_names"`
}

type ModuleInfo struct {
	NameIndex    uint16           `json:"module_name_index"`
	Name         string           `json:"module_name"`
	Flags        uint16           `json:"module_flags"`
	VersionIndex uint16           `json:"module_version_index"`
	Version      string           `json:"module_version,omitempty"`
	Requires     []RequiresEntry  `json:"requires"`
	Exports      []ExportsEntry   `json:"exports"`
	Opens        []OpensEntry     `json:"opens"`
	Uses         []ClassReference `json:"uses"`
	Provides     []ProvidesEntry  `json:"provides"`
}

type ModulePackagesInfo struct {
	Packages []ClassReference `json:"packages"`
}

type NestHostInfo struct {
	HostClassIndex uint16 `json:"host_class_index"`
	HostClassName  string `json:"host_class_name"`
}

type NestMembersInfo struct {
	Classes []ClassReference `json:"classes"`
}

type PermittedSubclassesInfo struct {
	Classes []ClassReference `json:"classes"`
}

type RecordComponent struct {
	NameIndex       uint16       `json:"name_index"`
	Name            string       `json:"name"`
	DescriptorIndex uint16       `json:"descriptor_index"`
	Descriptor      string       `json:"descriptor"`
	Attributes      []*Attribute `json:"attributes"`
}

type RecordInfo struct {
	Components []RecordComponent `json:"components"`
}

func (p *Parser) parseAttributes(source byteSource, path string, count int) ([]*Attribute, error) {
	p.depth++
	defer func() { p.depth-- }()
	if p.depth > p.opts.MaxAttributeDepth {
		return nil, p.fail(ErrNestingLimit, source.Offset(), "attribute nesting depth exceeds %d", p.opts.MaxAttributeDepth)
	}
	attributes := make([]*Attribute, 0, count)
	for i := 0; i < count; i++ {
		attribute, err := p.parseAttribute(source, fmt.Sprintf("%s[%d]", path, i))
		if err != nil {
			return nil, err
		}
		attributes = append(attributes, attribute)
		if p.depth >= 2 {
			p.report.Stats.NestedAttributeCount++
		}
	}
	return attributes, nil
}

func (p *Parser) parseAttribute(source byteSource, path string) (*Attribute, error) {
	start := source.Offset()
	nameOffset := start
	nameIndex, err := source.u16()
	if err != nil {
		return nil, err
	}
	lengthOffset := source.Offset()
	length, err := source.u32()
	if err != nil {
		return nil, err
	}
	payloadOffset := source.Offset()
	end := payloadOffset + int64(length)
	if end < payloadOffset {
		return nil, p.fail(ErrBadAttributeLength, lengthOffset, "attribute length overflow")
	}
	if bounded, ok := source.(*Section); ok && end > bounded.End() {
		return nil, p.fail(ErrBadAttributeLength, lengthOffset, "attribute length %d exceeds parent boundary at %d", length, bounded.End())
	}

	name, err := p.resolveUTF8Reference("attribute_name", path+".name_index", nameOffset, nameIndex)
	if err != nil {
		return nil, err
	}
	attribute := &Attribute{
		NameIndex:     nameIndex,
		Name:          name,
		Offset:        start,
		NameOffset:    nameOffset,
		Length:        length,
		PayloadOffset: payloadOffset,
		Kind:          name,
	}
	section := NewSection(p.r, end)

	switch name {
	case "ConstantValue":
		attribute.Details, err = p.parseConstantValue(section, path+".constant_value_index")
	case "Code":
		code, parseErr := p.parseCode(section, path+".code")
		if parseErr != nil {
			return nil, parseErr
		}
		attribute.Details = code
		attribute.Children = code.Attributes
	case "Exceptions":
		attribute.Details, err = p.parseExceptions(section, path+".exception_table")
	case "InnerClasses":
		attribute.Details, err = p.parseInnerClasses(section, path+".inner_classes")
	case "EnclosingMethod":
		attribute.Details, err = p.parseEnclosingMethod(section, path+".enclosing_method")
	case "Signature":
		attribute.Details, err = p.parseSignature(section, path+".signature_index")
	case "SourceFile":
		attribute.Details, err = p.parseSourceFile(section, path+".source_file_index")
	case "SourceDebugExtension":
		attribute.Details, err = p.parseSourceDebugExtension(section, length)
	case "LineNumberTable":
		attribute.Details, err = p.parseLineNumberTable(section, path+".line_number_table")
	case "LocalVariableTable":
		attribute.Details, err = p.parseLocalVariableTable(section, path+".local_variable_table")
	case "LocalVariableTypeTable":
		attribute.Details, err = p.parseLocalVariableTypeTable(section, path+".local_variable_type_table")
	case "StackMapTable":
		attribute.Details, err = p.parseStackMapTable(section, path+".stack_map_table")
	case "BootstrapMethods":
		attribute.Details, err = p.parseBootstrapMethods(section, path+".bootstrap_methods")
	case "MethodParameters":
		attribute.Details, err = p.parseMethodParameters(section, path+".method_parameters")
	case "Module":
		attribute.Details, err = p.parseModule(section, path+".module")
	case "ModulePackages":
		attribute.Details, err = p.parseModulePackages(section, path+".module_packages")
	case "NestHost":
		attribute.Details, err = p.parseNestHost(section, path+".nest_host")
	case "NestMembers":
		attribute.Details, err = p.parseNestMembers(section, path+".nest_members")
	case "Record":
		attribute.Details, err = p.parseRecord(section, path+".record")
	case "PermittedSubclasses":
		attribute.Details, err = p.parsePermittedSubclasses(section, path+".permitted_subclasses")
	case "RuntimeVisibleAnnotations", "RuntimeInvisibleAnnotations":
		attribute.Details, err = p.parseAnnotations(section, path+".annotations")
	case "RuntimeVisibleParameterAnnotations", "RuntimeInvisibleParameterAnnotations":
		attribute.Details, err = p.parseParameterAnnotations(section, path+".parameter_annotations")
	case "RuntimeVisibleTypeAnnotations", "RuntimeInvisibleTypeAnnotations":
		attribute.Details, err = p.parseTypeAnnotations(section, path+".type_annotations")
	case "AnnotationDefault":
		var value ElementValue
		value, err = p.parseElementValue(section, path+".default_value")
		if err == nil {
			attribute.Details = &AnnotationDefaultInfo{Value: value}
		}
	case "Deprecated", "Synthetic":
		if length != 0 {
			err = p.fail(ErrBadAttributeLength, payloadOffset, "%s attribute must have zero length", name)
		}
	default:
		attribute.Unknown = true
		p.report.Stats.UnknownAttributeCount++
		err = section.discard(int64(length))
	}
	if err != nil {
		return nil, err
	}

	if section.Offset() < end {
		if discardErr := section.discard(end - section.Offset()); discardErr != nil {
			return nil, discardErr
		}
	}
	if section.Offset() != end {
		return nil, p.fail(ErrInvalidClassStructure, section.Offset(), "attribute %s ended at %d but declared end is %d", name, section.Offset(), end)
	}
	return attribute, nil
}

type AnnotationDefaultInfo struct {
	Value ElementValue `json:"value"`
}

func (p *Parser) parseSignature(section *Section, path string) (*SignatureInfo, error) {
	offset := section.Offset()
	index, err := section.u16()
	if err != nil {
		return nil, err
	}
	text, err := p.resolveUTF8Reference("signature", path, offset, index)
	if err != nil {
		return nil, err
	}
	return &SignatureInfo{SignatureIndex: index, Signature: text}, nil
}

func (p *Parser) parseSourceFile(section *Section, path string) (*SourceFileInfo, error) {
	offset := section.Offset()
	index, err := section.u16()
	if err != nil {
		return nil, err
	}
	text, err := p.resolveUTF8Reference("source_file", path, offset, index)
	if err != nil {
		return nil, err
	}
	return &SourceFileInfo{SourceFileIndex: index, SourceFile: text}, nil
}

func (p *Parser) parseSourceDebugExtension(section *Section, length uint32) (*SourceDebugExtensionInfo, error) {
	raw, err := section.readBytes(int(length))
	if err != nil {
		return nil, err
	}
	return &SourceDebugExtensionInfo{Length: len(raw), Text: string(raw)}, nil
}

func (p *Parser) parseConstantValue(section *Section, path string) (*ConstantValueInfo, error) {
	offset := section.Offset()
	index, err := section.u16()
	if err != nil {
		return nil, err
	}
	entry, err := p.pool.Entry(index)
	if err != nil {
		return nil, p.referenceError(offset, index, err)
	}
	resolved := entry.Value
	p.addReference("constant_value", path, offset, index, resolved)
	return &ConstantValueInfo{Index: index, Offset: offset, Tag: cpTagName(entry.Tag), Value: resolved}, nil
}

func (p *Parser) parseExceptions(section *Section, path string) (*ExceptionsInfo, error) {
	count, err := section.u16()
	if err != nil {
		return nil, err
	}
	info := &ExceptionsInfo{Entries: make([]ClassReference, 0, count)}
	for i := 0; i < int(count); i++ {
		offset := section.Offset()
		index, err := section.u16()
		if err != nil {
			return nil, err
		}
		name, err := p.resolveClassReference(fmt.Sprintf("%s[%d].exception_index", path, i), offset, index)
		if err != nil {
			return nil, err
		}
		info.Entries = append(info.Entries, ClassReference{Index: index, Name: name, Offset: offset})
	}
	return info, nil
}

func (p *Parser) parseInnerClasses(section *Section, path string) (*InnerClassesInfo, error) {
	count, err := section.u16()
	if err != nil {
		return nil, err
	}
	info := &InnerClassesInfo{Entries: make([]InnerClassEntry, 0, count)}
	for i := 0; i < int(count); i++ {
		entry := InnerClassEntry{Offset: section.Offset()}
		innerOffset := section.Offset()
		if entry.InnerClassIndex, err = section.u16(); err != nil {
			return nil, err
		}
		entry.InnerClassName, err = p.resolveClassReference(fmt.Sprintf("%s[%d].inner_class_info_index", path, i), innerOffset, entry.InnerClassIndex)
		if err != nil {
			return nil, err
		}
		outerOffset := section.Offset()
		if entry.OuterClassIndex, err = section.u16(); err != nil {
			return nil, err
		}
		entry.OuterClassName, err = p.resolveClassReference(fmt.Sprintf("%s[%d].outer_class_info_index", path, i), outerOffset, entry.OuterClassIndex)
		if err != nil {
			return nil, err
		}
		nameOffset := section.Offset()
		if entry.InnerNameIndex, err = section.u16(); err != nil {
			return nil, err
		}
		if entry.InnerNameIndex != 0 {
			entry.InnerName, err = p.resolveUTF8Reference("inner_name", fmt.Sprintf("%s[%d].inner_name_index", path, i), nameOffset, entry.InnerNameIndex)
			if err != nil {
				return nil, err
			}
		}
		if entry.AccessFlags, err = section.u16(); err != nil {
			return nil, err
		}
		entry.AccessFlagsNames = AccessFlagNames("class", entry.AccessFlags)
		info.Entries = append(info.Entries, entry)
	}
	return info, nil
}

func (p *Parser) parseEnclosingMethod(section *Section, path string) (*EnclosingMethodInfo, error) {
	classOffset := section.Offset()
	classIndex, err := section.u16()
	if err != nil {
		return nil, err
	}
	className, err := p.resolveClassReference(path+".class_index", classOffset, classIndex)
	if err != nil {
		return nil, err
	}
	methodOffset := section.Offset()
	methodIndex, err := section.u16()
	if err != nil {
		return nil, err
	}
	info := &EnclosingMethodInfo{ClassIndex: classIndex, ClassName: className, MethodIndex: methodIndex}
	if methodIndex != 0 {
		name, descriptor, err := p.pool.NameAndType(methodIndex)
		if err != nil {
			return nil, p.referenceError(methodOffset, methodIndex, err)
		}
		p.addReference("name_and_type_reference", path+".method_index", methodOffset, methodIndex, name+descriptor)
		info.MethodName = name
		info.Descriptor = descriptor
	} else {
		p.addReference("name_and_type_reference", path+".method_index", methodOffset, 0, "<none>")
	}
	return info, nil
}

func (p *Parser) parseLineNumberTable(section *Section, path string) (*LineNumberTableInfo, error) {
	count, err := section.u16()
	if err != nil {
		return nil, err
	}
	info := &LineNumberTableInfo{Entries: make([]LineNumberEntry, 0, count)}
	for i := 0; i < int(count); i++ {
		entry := LineNumberEntry{Offset: section.Offset()}
		if entry.StartPC, err = section.u16(); err != nil {
			return nil, err
		}
		if entry.LineNumber, err = section.u16(); err != nil {
			return nil, err
		}
		info.Entries = append(info.Entries, entry)
	}
	return info, nil
}

func (p *Parser) parseLocalVariableTable(section *Section, path string) (*LocalVariableTableInfo, error) {
	count, err := section.u16()
	if err != nil {
		return nil, err
	}
	info := &LocalVariableTableInfo{Entries: make([]LocalVariableEntry, 0, count)}
	for i := 0; i < int(count); i++ {
		entry := LocalVariableEntry{}
		if entry.StartPC, err = section.u16(); err != nil {
			return nil, err
		}
		if entry.Length, err = section.u16(); err != nil {
			return nil, err
		}
		nameOffset := section.Offset()
		if entry.NameIndex, err = section.u16(); err != nil {
			return nil, err
		}
		entry.Name, err = p.resolveUTF8Reference("local_variable_name", fmt.Sprintf("%s[%d].name_index", path, i), nameOffset, entry.NameIndex)
		if err != nil {
			return nil, err
		}
		descriptorOffset := section.Offset()
		if entry.DescriptorIndex, err = section.u16(); err != nil {
			return nil, err
		}
		entry.Descriptor, err = p.resolveUTF8Reference("local_variable_descriptor", fmt.Sprintf("%s[%d].descriptor_index", path, i), descriptorOffset, entry.DescriptorIndex)
		if err != nil {
			return nil, err
		}
		if entry.Index, err = section.u16(); err != nil {
			return nil, err
		}
		info.Entries = append(info.Entries, entry)
	}
	return info, nil
}

func (p *Parser) parseLocalVariableTypeTable(section *Section, path string) (*LocalVariableTypeTableInfo, error) {
	count, err := section.u16()
	if err != nil {
		return nil, err
	}
	info := &LocalVariableTypeTableInfo{Entries: make([]LocalVariableTypeEntry, 0, count)}
	for i := 0; i < int(count); i++ {
		entry := LocalVariableTypeEntry{}
		if entry.StartPC, err = section.u16(); err != nil {
			return nil, err
		}
		if entry.Length, err = section.u16(); err != nil {
			return nil, err
		}
		nameOffset := section.Offset()
		if entry.NameIndex, err = section.u16(); err != nil {
			return nil, err
		}
		entry.Name, err = p.resolveUTF8Reference("local_variable_name", fmt.Sprintf("%s[%d].name_index", path, i), nameOffset, entry.NameIndex)
		if err != nil {
			return nil, err
		}
		signatureOffset := section.Offset()
		if entry.SignatureIndex, err = section.u16(); err != nil {
			return nil, err
		}
		entry.Signature, err = p.resolveUTF8Reference("local_variable_signature", fmt.Sprintf("%s[%d].signature_index", path, i), signatureOffset, entry.SignatureIndex)
		if err != nil {
			return nil, err
		}
		if entry.Index, err = section.u16(); err != nil {
			return nil, err
		}
		info.Entries = append(info.Entries, entry)
	}
	return info, nil
}

func (p *Parser) parseBootstrapMethods(section *Section, path string) (*BootstrapMethodsInfo, error) {
	count, err := section.u16()
	if err != nil {
		return nil, err
	}
	info := &BootstrapMethodsInfo{Methods: make([]BootstrapMethod, 0, count)}
	for i := 0; i < int(count); i++ {
		method := BootstrapMethod{}
		refOffset := section.Offset()
		if method.MethodRefIndex, err = section.u16(); err != nil {
			return nil, err
		}
		methodHandle, err := p.pool.Entry(method.MethodRefIndex)
		if err != nil {
			return nil, p.referenceError(refOffset, method.MethodRefIndex, err)
		}
		if methodHandle.Tag != CPMethodHandle {
			return nil, p.fail(ErrBadConstantKind, refOffset, "BootstrapMethods[%d] reference %d is %s, want MethodHandle", i, method.MethodRefIndex, cpTagName(methodHandle.Tag))
		}
		target, err := p.pool.MemberRef(methodHandle.ReferenceIndex)
		if err != nil {
			return nil, p.referenceError(refOffset, method.MethodRefIndex, err)
		}
		resolved := fmt.Sprintf("MethodHandle(kind=%d)->%s", methodHandle.ReferenceKind, target.Value)
		p.addReference("bootstrap_method_ref", fmt.Sprintf("%s[%d].bootstrap_method_ref", path, i), refOffset, method.MethodRefIndex, resolved)
		method.MethodRef = resolved
		argumentCount, err := section.u16()
		if err != nil {
			return nil, err
		}
		method.Arguments = make([]BootstrapArgument, 0, argumentCount)
		for j := 0; j < int(argumentCount); j++ {
			offset := section.Offset()
			index, err := section.u16()
			if err != nil {
				return nil, err
			}
			entry, err := p.pool.Entry(index)
			if err != nil {
				return nil, p.referenceError(offset, index, err)
			}
			p.addReference("bootstrap_argument", fmt.Sprintf("%s[%d].arguments[%d]", path, i, j), offset, index, entry.Value)
			method.Arguments = append(method.Arguments, BootstrapArgument{Index: index, Resolved: entry.Value, Offset: offset})
		}
		info.Methods = append(info.Methods, method)
	}
	return info, nil
}

func (p *Parser) parseMethodParameters(section *Section, path string) (*MethodParametersInfo, error) {
	countValue, err := section.u8()
	if err != nil {
		return nil, err
	}
	count := int(countValue)
	info := &MethodParametersInfo{Parameters: make([]MethodParameter, 0, count)}
	for i := 0; i < count; i++ {
		parameter := MethodParameter{}
		nameOffset := section.Offset()
		if parameter.NameIndex, err = section.u16(); err != nil {
			return nil, err
		}
		if parameter.NameIndex != 0 {
			parameter.Name, err = p.resolveUTF8Reference("parameter_name", fmt.Sprintf("%s[%d].name_index", path, i), nameOffset, parameter.NameIndex)
			if err != nil {
				return nil, err
			}
		}
		if parameter.AccessFlags, err = section.u16(); err != nil {
			return nil, err
		}
		parameter.AccessFlagsNames = AccessFlagNames("method", parameter.AccessFlags)
		info.Parameters = append(info.Parameters, parameter)
	}
	return info, nil
}

func (p *Parser) parseModule(section *Section, path string) (*ModuleInfo, error) {
	info := &ModuleInfo{
		Requires: []RequiresEntry{}, Exports: []ExportsEntry{}, Opens: []OpensEntry{},
		Uses: []ClassReference{}, Provides: []ProvidesEntry{},
	}
	var err error
	nameOffset := section.Offset()
	if info.NameIndex, err = section.u16(); err != nil {
		return nil, err
	}
	info.Name, err = p.resolveClassReference(path+".module_name_index", nameOffset, info.NameIndex)
	if err != nil {
		return nil, err
	}
	if info.Flags, err = section.u16(); err != nil {
		return nil, err
	}
	versionOffset := section.Offset()
	if info.VersionIndex, err = section.u16(); err != nil {
		return nil, err
	}
	if info.VersionIndex != 0 {
		info.Version, err = p.resolveUTF8Reference("module_version", path+".module_version_index", versionOffset, info.VersionIndex)
		if err != nil {
			return nil, err
		}
	}

	requiresCount, err := section.u16()
	if err != nil {
		return nil, err
	}
	for i := 0; i < int(requiresCount); i++ {
		entry := RequiresEntry{}
		offset := section.Offset()
		if entry.Index, err = section.u16(); err != nil {
			return nil, err
		}
		entry.Name, err = p.resolveClassReference(fmt.Sprintf("%s.requires[%d].requires_index", path, i), offset, entry.Index)
		if err != nil {
			return nil, err
		}
		if entry.Flags, err = section.u16(); err != nil {
			return nil, err
		}
		versionOffset := section.Offset()
		if entry.VersionIndex, err = section.u16(); err != nil {
			return nil, err
		}
		if entry.VersionIndex != 0 {
			entry.Version, err = p.resolveUTF8Reference("requires_version", fmt.Sprintf("%s.requires[%d].requires_version_index", path, i), versionOffset, entry.VersionIndex)
			if err != nil {
				return nil, err
			}
		}
		info.Requires = append(info.Requires, entry)
	}

	exportsCount, err := section.u16()
	if err != nil {
		return nil, err
	}
	for i := 0; i < int(exportsCount); i++ {
		entry := ExportsEntry{ToIndices: []uint16{}, ToNames: []string{}}
		offset := section.Offset()
		if entry.Index, err = section.u16(); err != nil {
			return nil, err
		}
		entry.Name, err = p.resolveClassReference(fmt.Sprintf("%s.exports[%d].exports_index", path, i), offset, entry.Index)
		if err != nil {
			return nil, err
		}
		if entry.Flags, err = section.u16(); err != nil {
			return nil, err
		}
		toCount, err := section.u16()
		if err != nil {
			return nil, err
		}
		for j := 0; j < int(toCount); j++ {
			toOffset := section.Offset()
			index, err := section.u16()
			if err != nil {
				return nil, err
			}
			name, err := p.resolveClassReference(fmt.Sprintf("%s.exports[%d].exports_to[%d]", path, i, j), toOffset, index)
			if err != nil {
				return nil, err
			}
			entry.ToIndices = append(entry.ToIndices, index)
			entry.ToNames = append(entry.ToNames, name)
		}
		info.Exports = append(info.Exports, entry)
	}

	opensCount, err := section.u16()
	if err != nil {
		return nil, err
	}
	for i := 0; i < int(opensCount); i++ {
		entry := OpensEntry{ToIndices: []uint16{}, ToNames: []string{}}
		offset := section.Offset()
		if entry.Index, err = section.u16(); err != nil {
			return nil, err
		}
		entry.Name, err = p.resolveClassReference(fmt.Sprintf("%s.opens[%d].opens_index", path, i), offset, entry.Index)
		if err != nil {
			return nil, err
		}
		if entry.Flags, err = section.u16(); err != nil {
			return nil, err
		}
		toCount, err := section.u16()
		if err != nil {
			return nil, err
		}
		for j := 0; j < int(toCount); j++ {
			toOffset := section.Offset()
			index, err := section.u16()
			if err != nil {
				return nil, err
			}
			name, err := p.resolveClassReference(fmt.Sprintf("%s.opens[%d].opens_to[%d]", path, i, j), toOffset, index)
			if err != nil {
				return nil, err
			}
			entry.ToIndices = append(entry.ToIndices, index)
			entry.ToNames = append(entry.ToNames, name)
		}
		info.Opens = append(info.Opens, entry)
	}

	usesCount, err := section.u16()
	if err != nil {
		return nil, err
	}
	for i := 0; i < int(usesCount); i++ {
		offset := section.Offset()
		index, err := section.u16()
		if err != nil {
			return nil, err
		}
		name, err := p.resolveClassReference(fmt.Sprintf("%s.uses[%d]", path, i), offset, index)
		if err != nil {
			return nil, err
		}
		info.Uses = append(info.Uses, ClassReference{Index: index, Name: name, Offset: offset})
	}

	providesCount, err := section.u16()
	if err != nil {
		return nil, err
	}
	for i := 0; i < int(providesCount); i++ {
		entry := ProvidesEntry{WithIndices: []uint16{}, WithNames: []string{}}
		offset := section.Offset()
		if entry.Index, err = section.u16(); err != nil {
			return nil, err
		}
		entry.Name, err = p.resolveClassReference(fmt.Sprintf("%s.provides[%d].provides_index", path, i), offset, entry.Index)
		if err != nil {
			return nil, err
		}
		withCount, err := section.u16()
		if err != nil {
			return nil, err
		}
		for j := 0; j < int(withCount); j++ {
			withOffset := section.Offset()
			index, err := section.u16()
			if err != nil {
				return nil, err
			}
			name, err := p.resolveClassReference(fmt.Sprintf("%s.provides[%d].provides_with[%d]", path, i, j), withOffset, index)
			if err != nil {
				return nil, err
			}
			entry.WithIndices = append(entry.WithIndices, index)
			entry.WithNames = append(entry.WithNames, name)
		}
		info.Provides = append(info.Provides, entry)
	}
	return info, nil
}

func (p *Parser) parseModulePackages(section *Section, path string) (*ModulePackagesInfo, error) {
	count, err := section.u16()
	if err != nil {
		return nil, err
	}
	info := &ModulePackagesInfo{Packages: make([]ClassReference, 0, count)}
	for i := 0; i < int(count); i++ {
		offset := section.Offset()
		index, err := section.u16()
		if err != nil {
			return nil, err
		}
		name, err := p.resolveClassReference(fmt.Sprintf("%s[%d]", path, i), offset, index)
		if err != nil {
			return nil, err
		}
		info.Packages = append(info.Packages, ClassReference{Index: index, Name: name, Offset: offset})
	}
	return info, nil
}

func (p *Parser) parseNestHost(section *Section, path string) (*NestHostInfo, error) {
	offset := section.Offset()
	index, err := section.u16()
	if err != nil {
		return nil, err
	}
	name, err := p.resolveClassReference(path, offset, index)
	if err != nil {
		return nil, err
	}
	return &NestHostInfo{HostClassIndex: index, HostClassName: name}, nil
}

func (p *Parser) parseNestMembers(section *Section, path string) (*NestMembersInfo, error) {
	count, err := section.u16()
	if err != nil {
		return nil, err
	}
	info := &NestMembersInfo{Classes: make([]ClassReference, 0, count)}
	for i := 0; i < int(count); i++ {
		offset := section.Offset()
		index, err := section.u16()
		if err != nil {
			return nil, err
		}
		name, err := p.resolveClassReference(fmt.Sprintf("%s[%d]", path, i), offset, index)
		if err != nil {
			return nil, err
		}
		info.Classes = append(info.Classes, ClassReference{Index: index, Name: name, Offset: offset})
	}
	return info, nil
}

func (p *Parser) parsePermittedSubclasses(section *Section, path string) (*PermittedSubclassesInfo, error) {
	count, err := section.u16()
	if err != nil {
		return nil, err
	}
	info := &PermittedSubclassesInfo{Classes: make([]ClassReference, 0, count)}
	for i := 0; i < int(count); i++ {
		offset := section.Offset()
		index, err := section.u16()
		if err != nil {
			return nil, err
		}
		name, err := p.resolveClassReference(fmt.Sprintf("%s[%d]", path, i), offset, index)
		if err != nil {
			return nil, err
		}
		info.Classes = append(info.Classes, ClassReference{Index: index, Name: name, Offset: offset})
	}
	return info, nil
}

func (p *Parser) parseRecord(section *Section, path string) (*RecordInfo, error) {
	count, err := section.u16()
	if err != nil {
		return nil, err
	}
	info := &RecordInfo{Components: make([]RecordComponent, 0, count)}
	for i := 0; i < int(count); i++ {
		component := RecordComponent{Attributes: []*Attribute{}}
		nameOffset := section.Offset()
		if component.NameIndex, err = section.u16(); err != nil {
			return nil, err
		}
		component.Name, err = p.resolveUTF8Reference("record_component_name", fmt.Sprintf("%s.components[%d].name_index", path, i), nameOffset, component.NameIndex)
		if err != nil {
			return nil, err
		}
		descriptorOffset := section.Offset()
		if component.DescriptorIndex, err = section.u16(); err != nil {
			return nil, err
		}
		component.Descriptor, err = p.resolveUTF8Reference("record_component_descriptor", fmt.Sprintf("%s.components[%d].descriptor_index", path, i), descriptorOffset, component.DescriptorIndex)
		if err != nil {
			return nil, err
		}
		attributeCount, err := section.u16()
		if err != nil {
			return nil, err
		}
		component.Attributes, err = p.parseAttributes(section, fmt.Sprintf("%s.components[%d].attributes", path, i), int(attributeCount))
		if err != nil {
			return nil, err
		}
		info.Components = append(info.Components, component)
	}
	return info, nil
}
