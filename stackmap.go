package jclass

import "fmt"

func (p *Parser) parseStackMapTable(section *Section, path string) (*StackMapTableInfo, error) {
	frameCount, err := section.u16()
	if err != nil {
		return nil, err
	}
	info := &StackMapTableInfo{FrameCount: frameCount, Frames: make([]StackMapFrame, 0, frameCount)}
	for i := 0; i < int(frameCount); i++ {
		frameOffset := section.Offset()
		frameType, err := section.u8()
		if err != nil {
			return nil, err
		}
		frame := StackMapFrame{FrameType: frameType, Offset: frameOffset}

		switch {
		case frameType <= 63:
			frame.FrameKind = "same"
			frame.OffsetDelta = uint16(frameType)

		case frameType >= 64 && frameType <= 127:
			frame.FrameKind = "same_locals_1_stack_item"
			frame.OffsetDelta = uint16(frameType - 64)
			value, err := p.parseVerificationType(section, fmt.Sprintf("%s.frames[%d].stack[0]", path, i))
			if err != nil {
				return nil, err
			}
			frame.Stack = []VerificationType{value}

		case frameType == 247:
			frame.FrameKind = "same_locals_1_stack_item_extended"
			frame.OffsetDelta, err = section.u16()
			if err != nil {
				return nil, err
			}
			value, err := p.parseVerificationType(section, fmt.Sprintf("%s.frames[%d].stack[0]", path, i))
			if err != nil {
				return nil, err
			}
			frame.Stack = []VerificationType{value}

		case frameType >= 248 && frameType <= 250:
			frame.FrameKind = "chop"
			frame.RemovedLocals = int(251 - frameType)
			frame.OffsetDelta, err = section.u16()
			if err != nil {
				return nil, err
			}

		case frameType == 251:
			frame.FrameKind = "same_frame_extended"
			frame.OffsetDelta, err = section.u16()
			if err != nil {
				return nil, err
			}

		case frameType >= 252 && frameType <= 254:
			frame.FrameKind = "append"
			addedLocals := int(frameType - 251)
			frame.OffsetDelta, err = section.u16()
			if err != nil {
				return nil, err
			}
			frame.Locals = make([]VerificationType, 0, addedLocals)
			for j := 0; j < addedLocals; j++ {
				value, err := p.parseVerificationType(section, fmt.Sprintf("%s.frames[%d].locals[%d]", path, i, j))
				if err != nil {
					return nil, err
				}
				frame.Locals = append(frame.Locals, value)
			}

		case frameType == 255:
			frame.FrameKind = "full"
			frame.OffsetDelta, err = section.u16()
			if err != nil {
				return nil, err
			}
			localCount, err := section.u16()
			if err != nil {
				return nil, err
			}
			frame.Locals = make([]VerificationType, 0, localCount)
			for j := 0; j < int(localCount); j++ {
				value, err := p.parseVerificationType(section, fmt.Sprintf("%s.frames[%d].locals[%d]", path, i, j))
				if err != nil {
					return nil, err
				}
				frame.Locals = append(frame.Locals, value)
			}
			stackCount, err := section.u16()
			if err != nil {
				return nil, err
			}
			frame.Stack = make([]VerificationType, 0, stackCount)
			for j := 0; j < int(stackCount); j++ {
				value, err := p.parseVerificationType(section, fmt.Sprintf("%s.frames[%d].stack[%d]", path, i, j))
				if err != nil {
					return nil, err
				}
				frame.Stack = append(frame.Stack, value)
			}

		default:
			return nil, p.fail(ErrInvalidClassStructure, frameOffset, "unknown StackMapFrame type %d", frameType)
		}
		info.Frames = append(info.Frames, frame)
	}
	return info, nil
}

func (p *Parser) parseVerificationType(section *Section, path string) (VerificationType, error) {
	offset := section.Offset()
	tag, err := section.u8()
	if err != nil {
		return VerificationType{}, err
	}
	value := VerificationType{Tag: tag, TagName: verificationTagName(tag), Offset: offset}
	if tag == 7 {
		indexOffset := section.Offset()
		index, err := section.u16()
		if err != nil {
			return value, err
		}
		name, err := p.resolveClassReference(path+".cpool_index", indexOffset, index)
		if err != nil {
			return value, err
		}
		value.ClassIndex = index
		value.ClassName = name
	} else if tag == 8 {
		if _, err := section.u16(); err != nil {
			return value, err
		}
	}
	return value, nil
}

func verificationTagName(tag byte) string {
	switch tag {
	case 0:
		return "top"
	case 1:
		return "integer"
	case 2:
		return "float"
	case 3:
		return "double"
	case 4:
		return "long"
	case 5:
		return "null"
	case 6:
		return "uninitializedThis"
	case 7:
		return "object"
	case 8:
		return "uninitialized"
	default:
		return fmt.Sprintf("unknown(%d)", tag)
	}
}
