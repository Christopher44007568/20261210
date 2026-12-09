package jclass

import (
	"errors"
	"fmt"
	"math"
)

var (
	errCPIndex = errors.New("constant pool index out of range")
	errCPKind  = errors.New("constant pool entry has unexpected tag")
)

func cpTagName(tag byte) string {
	switch tag {
	case CPUtf8:
		return "Utf8"
	case CPInteger:
		return "Integer"
	case CPFloat:
		return "Float"
	case CPLong:
		return "Long"
	case CPDouble:
		return "Double"
	case CPClass:
		return "Class"
	case CPString:
		return "String"
	case CPFieldref:
		return "Fieldref"
	case CPMethodref:
		return "Methodref"
	case CPInterfaceMethod:
		return "InterfaceMethodref"
	case CPNameAndType:
		return "NameAndType"
	case CPMethodHandle:
		return "MethodHandle"
	case CPMethodType:
		return "MethodType"
	case CPDynamic:
		return "Dynamic"
	case CPInvokeDynamic:
		return "InvokeDynamic"
	case CPModule:
		return "Module"
	case CPPackage:
		return "Package"
	default:
		return fmt.Sprintf("Unknown(%d)", tag)
	}
}

func (p *Parser) parseConstantPool() error {
	count, err := p.r.u16()
	if err != nil {
		return err
	}
	p.report.ConstantPoolCount = count
	pool := &Pool{Entries: make([]Constant, int(count))}
	p.pool = pool

	for index := 1; index < int(count); {
		tagOffset := p.r.Offset()
		tag, err := p.r.u8()
		if err != nil {
			return err
		}
		constant := Constant{
			Index:   uint16(index),
			Tag:     tag,
			TagName: cpTagName(tag),
			Offset:  tagOffset,
		}

		switch tag {
		case CPUtf8:
			length, err := p.r.u16()
			if err != nil {
				return err
			}
			payloadOffset := p.r.Offset()
			raw, err := p.r.readBytes(int(length))
			if err != nil {
				return err
			}
			text, badOffset, decodeErr := decodeModifiedUTF8(raw)
			if decodeErr != nil {
				return p.fail(ErrBadModifiedUTF8, payloadOffset+int64(badOffset), "%v", decodeErr)
			}
			constant.Text = text
			constant.Value = text

		case CPInteger:
			value, err := p.r.u32()
			if err != nil {
				return err
			}
			constant.UIntValue = value
			constant.IntValue = int32(value)
			constant.Value = fmt.Sprintf("%d", int32(value))

		case CPFloat:
			value, err := p.r.u32()
			if err != nil {
				return err
			}
			constant.UIntValue = value
			constant.FloatValue = math.Float32frombits(value)
			constant.Value = fmt.Sprintf("%v", constant.FloatValue)

		case CPLong:
			high, err := p.r.u32()
			if err != nil {
				return err
			}
			low, err := p.r.u32()
			if err != nil {
				return err
			}
			bits := uint64(high)<<32 | uint64(low)
			constant.UIntValue = high
			constant.LongValue = int64(bits)
			constant.OccupiesTwoSlots = true
			constant.Value = fmt.Sprintf("%d", constant.LongValue)

		case CPDouble:
			high, err := p.r.u32()
			if err != nil {
				return err
			}
			low, err := p.r.u32()
			if err != nil {
				return err
			}
			bits := uint64(high)<<32 | uint64(low)
			constant.UIntValue = high
			constant.DoubleValue = math.Float64frombits(bits)
			constant.OccupiesTwoSlots = true
			constant.Value = fmt.Sprintf("%v", constant.DoubleValue)

		case CPClass, CPModule, CPPackage:
			fieldOffset := p.r.Offset()
			nameIndex, err := p.r.u16()
			if err != nil {
				return err
			}
			constant.NameIndex = nameIndex
			constant.RefOffset = fieldOffset

		case CPString:
			fieldOffset := p.r.Offset()
			stringIndex, err := p.r.u16()
			if err != nil {
				return err
			}
			constant.StringIndex = stringIndex
			constant.RefOffset = fieldOffset

		case CPNameAndType, CPDynamic, CPInvokeDynamic:
			firstOffset := p.r.Offset()
			first, err := p.r.u16()
			if err != nil {
				return err
			}
			secondOffset := p.r.Offset()
			second, err := p.r.u16()
			if err != nil {
				return err
			}
			constant.RefOffset = firstOffset
			constant.RefOffset2 = secondOffset
			if tag == CPNameAndType {
				constant.NameIndex = first
				constant.DescriptorIndex = second
			} else {
				constant.BootstrapMethodAttrIndex = first
				constant.NameAndTypeIndex = second
			}

		case CPFieldref, CPMethodref, CPInterfaceMethod:
			classOffset := p.r.Offset()
			classIndex, err := p.r.u16()
			if err != nil {
				return err
			}
			natOffset := p.r.Offset()
			nameAndTypeIndex, err := p.r.u16()
			if err != nil {
				return err
			}
			constant.ClassIndex = classIndex
			constant.NameAndTypeIndex = nameAndTypeIndex
			constant.RefOffset = classOffset
			constant.RefOffset2 = natOffset

		case CPMethodHandle:
			kindOffset := p.r.Offset()
			kind, err := p.r.u8()
			if err != nil {
				return err
			}
			refOffset := p.r.Offset()
			referenceIndex, err := p.r.u16()
			if err != nil {
				return err
			}
			constant.ReferenceKind = kind
			constant.ReferenceIndex = referenceIndex
			constant.RefOffset = kindOffset
			constant.RefOffset2 = refOffset

		case CPMethodType:
			fieldOffset := p.r.Offset()
			descriptorIndex, err := p.r.u16()
			if err != nil {
				return err
			}
			constant.DescriptorIndex = descriptorIndex
			constant.RefOffset = fieldOffset

		default:
			return p.fail(ErrBadConstantTag, tagOffset, "unsupported constant pool tag %d at index %d", tag, index)
		}

		constant.EndOffset = p.r.Offset()
		pool.Entries[index] = constant

		if tag == CPLong || tag == CPDouble {
			if index+1 >= int(count) {
				return p.fail(ErrBadConstantIndex, constant.EndOffset-1, "long/double constant at %d needs two pool slots", index)
			}
			pool.Entries[index+1] = Constant{
				Index:       uint16(index + 1),
				Tag:         tag,
				TagName:     cpTagName(tag),
				Offset:      constant.EndOffset,
				Placeholder: true,
			}
			index += 2
		} else {
			index++
		}
	}

	p.report.ConstantPool = pool.Entries
	if err := p.addPoolReferences(); err != nil {
		return err
	}
	p.report.Stats.ConstantPoolCount = int(count)
	for _, entry := range pool.Entries {
		if !entry.Placeholder {
			p.report.Stats.ConstantEntries++
		}
	}
	return nil
}

func (p *Parser) addPoolReferences() error {
	for index := 1; index < len(p.pool.Entries); index++ {
		constant := &p.pool.Entries[index]
		path := fmt.Sprintf("constant_pool[%d]", index)
		switch constant.Tag {
		case CPClass, CPModule, CPPackage:
			name, err := p.pool.UTF8(constant.NameIndex)
			if err != nil {
				return p.referenceError(constant.RefOffset, constant.NameIndex, err)
			}
			constant.Name = name
			constant.Value = name
			p.addReference("constant_pool_edge", path+".name_index", constant.RefOffset, constant.NameIndex, name)

		case CPString:
			text, err := p.pool.UTF8(constant.StringIndex)
			if err != nil {
				return p.referenceError(constant.RefOffset, constant.StringIndex, err)
			}
			constant.Text = text
			constant.Value = text
			p.addReference("constant_pool_edge", path+".string_index", constant.RefOffset, constant.StringIndex, text)

		case CPMethodType:
			descriptor, err := p.pool.UTF8(constant.DescriptorIndex)
			if err != nil {
				return p.referenceError(constant.RefOffset, constant.DescriptorIndex, err)
			}
			constant.Descriptor = descriptor
			constant.Value = descriptor
			p.addReference("constant_pool_edge", path+".descriptor_index", constant.RefOffset, constant.DescriptorIndex, descriptor)

		case CPNameAndType:
			name, descriptor, err := p.pool.NameAndType(constant.Index)
			if err != nil {
				return p.referenceError(constant.RefOffset, constant.NameIndex, err)
			}
			constant.Name = name
			constant.Descriptor = descriptor
			constant.Value = name + descriptor
			p.addReference("constant_pool_edge", path+".name_index", constant.RefOffset, constant.NameIndex, name)
			p.addReference("constant_pool_edge", path+".descriptor_index", constant.RefOffset2, constant.DescriptorIndex, descriptor)

		case CPFieldref, CPMethodref, CPInterfaceMethod:
			ref, err := p.pool.MemberRef(constant.Index)
			if err != nil {
				return p.referenceError(constant.RefOffset, constant.ClassIndex, err)
			}
			constant.ClassName = ref.ClassName
			constant.Name = ref.Name
			constant.Descriptor = ref.Descriptor
			constant.Value = ref.ClassName + "." + ref.Name + ref.Descriptor
			p.addReference("constant_pool_edge", path+".class_index", constant.RefOffset, constant.ClassIndex, ref.ClassName)
			p.addReference("constant_pool_edge", path+".name_and_type_index", constant.RefOffset2, constant.NameAndTypeIndex, ref.Name+ref.Descriptor)

		case CPMethodHandle:
			resolved, err := p.pool.MemberRef(constant.ReferenceIndex)
			if err != nil {
				return p.referenceError(constant.RefOffset2, constant.ReferenceIndex, err)
			}
			constant.ClassName = resolved.ClassName
			constant.Name = resolved.Name
			constant.Descriptor = resolved.Descriptor
			constant.Value = fmt.Sprintf("kind=%d %s", constant.ReferenceKind, resolved.Value)
			p.addReference("constant_pool_edge", path+".reference_index", constant.RefOffset2, constant.ReferenceIndex, resolved.Value)

		case CPDynamic, CPInvokeDynamic:
			name, descriptor, err := p.pool.NameAndType(constant.NameAndTypeIndex)
			if err != nil {
				return p.referenceError(constant.RefOffset2, constant.NameAndTypeIndex, err)
			}
			constant.Name = name
			constant.Descriptor = descriptor
			constant.Value = name + descriptor
			p.addReference("constant_pool_edge", path+".name_and_type_index", constant.RefOffset2, constant.NameAndTypeIndex, name+descriptor)
		}
	}
	return nil
}

func (p *Parser) referenceError(offset int64, index uint16, err error) error {
	if errors.Is(err, errCPIndex) {
		return p.fail(ErrBadConstantIndex, offset, "constant pool index %d is out of range", index)
	}
	return p.fail(ErrBadConstantKind, offset, "constant pool index %d has incompatible tag: %v", index, err)
}

func (pool *Pool) Entry(index uint16) (*Constant, error) {
	if index == 0 || int(index) >= len(pool.Entries) {
		return nil, errCPIndex
	}
	entry := &pool.Entries[index]
	if entry.Placeholder {
		return nil, errCPIndex
	}
	return entry, nil
}

func (pool *Pool) UTF8(index uint16) (string, error) {
	entry, err := pool.Entry(index)
	if err != nil {
		return "", err
	}
	if entry.Tag != CPUtf8 {
		return "", fmt.Errorf("%w: index %d is %s", errCPKind, index, cpTagName(entry.Tag))
	}
	return entry.Text, nil
}

func (pool *Pool) ClassName(index uint16) (string, error) {
	entry, err := pool.Entry(index)
	if err != nil {
		return "", err
	}
	if entry.Tag != CPClass && entry.Tag != CPModule && entry.Tag != CPPackage {
		return "", fmt.Errorf("%w: index %d is %s", errCPKind, index, cpTagName(entry.Tag))
	}
	return pool.UTF8(entry.NameIndex)
}

type MemberRef struct {
	ClassIndex uint16
	ClassName  string
	Name       string
	Descriptor string
	Value      string
}

func (pool *Pool) NameAndType(index uint16) (string, string, error) {
	entry, err := pool.Entry(index)
	if err != nil {
		return "", "", err
	}
	if entry.Tag != CPNameAndType {
		return "", "", fmt.Errorf("%w: index %d is %s", errCPKind, index, cpTagName(entry.Tag))
	}
	name, err := pool.UTF8(entry.NameIndex)
	if err != nil {
		return "", "", err
	}
	descriptor, err := pool.UTF8(entry.DescriptorIndex)
	if err != nil {
		return "", "", err
	}
	return name, descriptor, nil
}

func (pool *Pool) MemberRef(index uint16) (*MemberRef, error) {
	entry, err := pool.Entry(index)
	if err != nil {
		return nil, err
	}
	if entry.Tag != CPFieldref && entry.Tag != CPMethodref && entry.Tag != CPInterfaceMethod {
		return nil, fmt.Errorf("%w: index %d is %s", errCPKind, index, cpTagName(entry.Tag))
	}
	className, err := pool.ClassName(entry.ClassIndex)
	if err != nil {
		return nil, err
	}
	name, descriptor, err := pool.NameAndType(entry.NameAndTypeIndex)
	if err != nil {
		return nil, err
	}
	return &MemberRef{
		ClassIndex: entry.ClassIndex,
		ClassName:  className,
		Name:       name,
		Descriptor: descriptor,
		Value:      className + "." + name + descriptor,
	}, nil
}
