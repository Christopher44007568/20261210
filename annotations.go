package jclass

import "fmt"

type Annotation struct {
	Offset    int64         `json:"offset"`
	TypeIndex uint16        `json:"type_index"`
	Type      string        `json:"type"`
	Pairs     []ElementPair `json:"pairs"`
}

type ElementPair struct {
	Offset    int64        `json:"offset"`
	NameIndex uint16       `json:"name_index"`
	Name      string       `json:"name"`
	Value     ElementValue `json:"value"`
}

type ElementValue struct {
	Tag                byte           `json:"tag"`
	TagName            string         `json:"tag_name"`
	Offset             int64          `json:"offset"`
	ConstIndex         uint16         `json:"const_index,omitempty"`
	ConstValue         string         `json:"const_value,omitempty"`
	EnumTypeNameIndex  uint16         `json:"enum_type_name_index,omitempty"`
	EnumTypeName       string         `json:"enum_type_name,omitempty"`
	EnumConstNameIndex uint16         `json:"enum_const_name_index,omitempty"`
	EnumConstName      string         `json:"enum_const_name,omitempty"`
	ClassInfoIndex     uint16         `json:"class_info_index,omitempty"`
	ClassName          string         `json:"class_name,omitempty"`
	Annotation         *Annotation    `json:"annotation,omitempty"`
	Array              []ElementValue `json:"array,omitempty"`
}

type AnnotationsInfo struct {
	Annotations []Annotation `json:"annotations"`
}

type ParameterAnnotation struct {
	Annotations []Annotation `json:"annotations"`
}

type ParameterAnnotationsInfo struct {
	Parameters []ParameterAnnotation `json:"parameters"`
}

type TypePathStep struct {
	TypePathKind      byte `json:"type_path_kind"`
	TypeArgumentIndex byte `json:"type_argument_index"`
}

type LocalVariableTarget struct {
	StartPC uint16 `json:"start_pc"`
	Length  uint16 `json:"length"`
	Index   uint16 `json:"index"`
}

type TypeAnnotationTarget struct {
	Kind                 string                `json:"kind"`
	TypeParameterIndex   uint8                 `json:"type_parameter_index,omitempty"`
	BoundIndex           uint8                 `json:"bound_index,omitempty"`
	SupertypeIndex       uint16                `json:"supertype_index,omitempty"`
	FormalParameterIndex uint8                 `json:"formal_parameter_index,omitempty"`
	ThrowsIndex          uint16                `json:"throws_type_index,omitempty"`
	LocalVariables       []LocalVariableTarget `json:"local_variables,omitempty"`
	ExceptionTableIndex  uint16                `json:"exception_table_index,omitempty"`
	Offset               uint16                `json:"offset,omitempty"`
	TypeArgumentIndex    uint8                 `json:"type_argument_index,omitempty"`
}

type TypeAnnotation struct {
	TargetType byte                 `json:"target_type"`
	TargetName string               `json:"target_name"`
	Target     TypeAnnotationTarget `json:"target"`
	TypePath   []TypePathStep       `json:"type_path"`
	Annotation Annotation           `json:"annotation"`
}

type TypeAnnotationsInfo struct {
	Annotations []TypeAnnotation `json:"type_annotations"`
}

func (p *Parser) parseAnnotations(section *Section, path string) (*AnnotationsInfo, error) {
	count, err := section.u16()
	if err != nil {
		return nil, err
	}
	info := &AnnotationsInfo{Annotations: make([]Annotation, 0, count)}
	for i := 0; i < int(count); i++ {
		annotation, err := p.parseAnnotation(section, fmt.Sprintf("%s[%d]", path, i))
		if err != nil {
			return nil, err
		}
		info.Annotations = append(info.Annotations, annotation)
	}
	return info, nil
}

func (p *Parser) parseAnnotation(section *Section, path string) (Annotation, error) {
	annotation := Annotation{Pairs: []ElementPair{}}
	annotation.Offset = section.Offset()
	typeOffset := section.Offset()
	typeIndex, err := section.u16()
	if err != nil {
		return annotation, err
	}
	annotation.TypeIndex = typeIndex
	annotation.Type, err = p.resolveUTF8Reference("annotation_type", path+".type_index", typeOffset, typeIndex)
	if err != nil {
		return annotation, err
	}
	pairCount, err := section.u16()
	if err != nil {
		return annotation, err
	}
	for i := 0; i < int(pairCount); i++ {
		pair := ElementPair{Offset: section.Offset()}
		nameOffset := section.Offset()
		nameIndex, err := section.u16()
		if err != nil {
			return annotation, err
		}
		pair.NameIndex = nameIndex
		pair.Name, err = p.resolveUTF8Reference("annotation_element_name", fmt.Sprintf("%s.pairs[%d].name_index", path, i), nameOffset, nameIndex)
		if err != nil {
			return annotation, err
		}
		pair.Value, err = p.parseElementValue(section, fmt.Sprintf("%s.pairs[%d].value", path, i))
		if err != nil {
			return annotation, err
		}
		annotation.Pairs = append(annotation.Pairs, pair)
	}
	return annotation, nil
}

func (p *Parser) parseElementValue(section *Section, path string) (ElementValue, error) {
	value := ElementValue{Offset: section.Offset()}
	tag, err := section.u8()
	if err != nil {
		return value, err
	}
	value.Tag = tag
	value.TagName = string(tag)
	switch tag {
	case 'B', 'C', 'D', 'F', 'I', 'J', 'S', 'Z', 's':
		offset := section.Offset()
		index, err := section.u16()
		if err != nil {
			return value, err
		}
		value.ConstIndex = index
		entry, err := p.pool.Entry(index)
		if err != nil {
			return value, p.referenceError(offset, index, err)
		}
		value.ConstValue = entry.Value
		p.addReference("annotation_const", path+".const_value_index", offset, index, entry.Value)

	case 'e':
		typeOffset := section.Offset()
		typeIndex, err := section.u16()
		if err != nil {
			return value, err
		}
		value.EnumTypeNameIndex = typeIndex
		value.EnumTypeName, err = p.resolveUTF8Reference("annotation_enum_type", path+".enum_type_name_index", typeOffset, typeIndex)
		if err != nil {
			return value, err
		}
		nameOffset := section.Offset()
		nameIndex, err := section.u16()
		if err != nil {
			return value, err
		}
		value.EnumConstNameIndex = nameIndex
		value.EnumConstName, err = p.resolveUTF8Reference("annotation_enum_const", path+".enum_const_name_index", nameOffset, nameIndex)
		if err != nil {
			return value, err
		}

	case 'c':
		offset := section.Offset()
		index, err := section.u16()
		if err != nil {
			return value, err
		}
		value.ClassInfoIndex = index
		value.ClassName, err = p.resolveUTF8Reference("annotation_class", path+".class_info_index", offset, index)
		if err != nil {
			return value, err
		}

	case '@':
		annotation, err := p.parseAnnotation(section, path+".annotation")
		if err != nil {
			return value, err
		}
		value.Annotation = &annotation

	case '[':
		count, err := section.u16()
		if err != nil {
			return value, err
		}
		value.Array = make([]ElementValue, 0, count)
		for i := 0; i < int(count); i++ {
			element, err := p.parseElementValue(section, fmt.Sprintf("%s.array[%d]", path, i))
			if err != nil {
				return value, err
			}
			value.Array = append(value.Array, element)
		}

	default:
		return value, p.fail(ErrInvalidClassStructure, value.Offset, "unknown annotation element tag %q", tag)
	}
	return value, nil
}

func (p *Parser) parseParameterAnnotations(section *Section, path string) (*ParameterAnnotationsInfo, error) {
	parameterCount, err := section.u8()
	if err != nil {
		return nil, err
	}
	info := &ParameterAnnotationsInfo{Parameters: make([]ParameterAnnotation, 0, parameterCount)}
	for i := 0; i < int(parameterCount); i++ {
		count, err := section.u16()
		if err != nil {
			return nil, err
		}
		parameter := ParameterAnnotation{Annotations: make([]Annotation, 0, count)}
		for j := 0; j < int(count); j++ {
			annotation, err := p.parseAnnotation(section, fmt.Sprintf("%s.parameters[%d].annotations[%d]", path, i, j))
			if err != nil {
				return nil, err
			}
			parameter.Annotations = append(parameter.Annotations, annotation)
		}
		info.Parameters = append(info.Parameters, parameter)
	}
	return info, nil
}

func (p *Parser) parseTypeAnnotations(section *Section, path string) (*TypeAnnotationsInfo, error) {
	count, err := section.u16()
	if err != nil {
		return nil, err
	}
	info := &TypeAnnotationsInfo{Annotations: make([]TypeAnnotation, 0, count)}
	for i := 0; i < int(count); i++ {
		typeAnnotation, err := p.parseTypeAnnotation(section, fmt.Sprintf("%s[%d]", path, i))
		if err != nil {
			return nil, err
		}
		info.Annotations = append(info.Annotations, typeAnnotation)
	}
	return info, nil
}

func (p *Parser) parseTypeAnnotation(section *Section, path string) (TypeAnnotation, error) {
	result := TypeAnnotation{TypePath: []TypePathStep{}}
	targetOffset := section.Offset()
	targetType, err := section.u8()
	if err != nil {
		return result, err
	}
	result.TargetType = targetType
	result.TargetName = typeTargetName(targetType)
	target := TypeAnnotationTarget{Kind: result.TargetName}

	switch targetType {
	case 0x00, 0x01:
		value, err := section.u8()
		if err != nil {
			return result, err
		}
		target.TypeParameterIndex = value
	case 0x02:
		offset := section.Offset()
		index, err := section.u16()
		if err != nil {
			return result, err
		}
		target.SupertypeIndex = index
		name, err := p.resolveClassReference(path+".target.supertype_index", offset, index)
		if err != nil {
			return result, err
		}
		_ = name
	case 0x03, 0x04:
		value, err := section.u8()
		if err != nil {
			return result, err
		}
		target.TypeParameterIndex = value
		bound, err := section.u8()
		if err != nil {
			return result, err
		}
		target.BoundIndex = bound
	case 0x05, 0x06, 0x07:
		// FIELD, METHOD_RETURN and METHOD_RECEIVER have no target data.
	case 0x08:
		value, err := section.u8()
		if err != nil {
			return result, err
		}
		target.FormalParameterIndex = value
	case 0x09:
		value, err := section.u16()
		if err != nil {
			return result, err
		}
		target.ThrowsIndex = value
	case 0x0a, 0x0b:
		tableCount, err := section.u16()
		if err != nil {
			return result, err
		}
		target.LocalVariables = make([]LocalVariableTarget, 0, tableCount)
		for j := 0; j < int(tableCount); j++ {
			entry := LocalVariableTarget{}
			if entry.StartPC, err = section.u16(); err != nil {
				return result, err
			}
			if entry.Length, err = section.u16(); err != nil {
				return result, err
			}
			if entry.Index, err = section.u16(); err != nil {
				return result, err
			}
			target.LocalVariables = append(target.LocalVariables, entry)
		}
	case 0x0c:
		value, err := section.u16()
		if err != nil {
			return result, err
		}
		target.ExceptionTableIndex = value
	case 0x0d, 0x0e, 0x0f, 0x10:
		value, err := section.u16()
		if err != nil {
			return result, err
		}
		target.Offset = value
	case 0x11, 0x12, 0x13, 0x14, 0x15:
		offsetValue, err := section.u16()
		if err != nil {
			return result, err
		}
		target.Offset = offsetValue
		argument, err := section.u8()
		if err != nil {
			return result, err
		}
		target.TypeArgumentIndex = argument
	default:
		return result, p.fail(ErrInvalidClassStructure, targetOffset, "unknown type annotation target_type %d", targetType)
	}
	result.Target = target

	pathLength, err := section.u16()
	if err != nil {
		return result, err
	}
	for j := 0; j < int(pathLength); j++ {
		kind, err := section.u8()
		if err != nil {
			return result, err
		}
		argument, err := section.u8()
		if err != nil {
			return result, err
		}
		result.TypePath = append(result.TypePath, TypePathStep{TypePathKind: kind, TypeArgumentIndex: argument})
	}
	annotation, err := p.parseAnnotation(section, path+".annotation")
	if err != nil {
		return result, err
	}
	result.Annotation = annotation
	return result, nil
}

func typeTargetName(targetType byte) string {
	names := map[byte]string{
		0x00: "class_type_parameter",
		0x01: "method_type_parameter",
		0x02: "class_extends",
		0x03: "class_type_parameter_bound",
		0x04: "method_type_parameter_bound",
		0x05: "field",
		0x06: "method_return",
		0x07: "method_receiver",
		0x08: "method_formal_parameter",
		0x09: "method_throws",
		0x0a: "local_variable",
		0x0b: "resource_variable",
		0x0c: "exception_parameter",
		0x0d: "instanceof",
		0x0e: "new",
		0x0f: "constructor_reference",
		0x10: "method_reference",
		0x11: "cast",
		0x12: "constructor_invocation_type_argument",
		0x13: "method_invocation_type_argument",
		0x14: "constructor_reference_type_argument",
		0x15: "method_reference_type_argument",
	}
	if name, ok := names[targetType]; ok {
		return name
	}
	return fmt.Sprintf("unknown_target_%d", targetType)
}
