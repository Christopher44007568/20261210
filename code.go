package jclass

import (
	"fmt"
)

func (p *Parser) parseCode(section *Section, path string) (*CodeInfo, error) {
	code := &CodeInfo{ExceptionTable: []ExceptionEntry{}, Attributes: []*Attribute{}}
	var err error
	if code.MaxStack, err = section.u16(); err != nil {
		return nil, err
	}
	if code.MaxLocals, err = section.u16(); err != nil {
		return nil, err
	}
	if code.CodeLength, err = section.u32(); err != nil {
		return nil, err
	}
	code.CodeOffset = section.Offset()
	codeEnd := code.CodeOffset + int64(code.CodeLength)
	if codeEnd < code.CodeOffset || codeEnd > section.End() {
		return nil, p.fail(ErrBadArrayLength, code.CodeOffset-4, "Code length %d exceeds Code attribute", code.CodeLength)
	}

	codeSection := NewSection(p.r, codeEnd)
	if p.opts.ScanBytecode {
		count, scanErr := p.scanBytecode(codeSection, path+".bytecode")
		if scanErr != nil {
			return nil, scanErr
		}
		code.BytecodeRefCount = count
		p.report.Stats.BytecodeReferenceCount += count
	} else if err := codeSection.discard(int64(code.CodeLength)); err != nil {
		return nil, err
	}
	if codeSection.Offset() < codeEnd {
		if err := codeSection.discard(codeEnd - codeSection.Offset()); err != nil {
			return nil, err
		}
	}

	exceptionCount, err := section.u16()
	if err != nil {
		return nil, err
	}
	for i := 0; i < int(exceptionCount); i++ {
		entry := ExceptionEntry{}
		if entry.StartPC, err = section.u16(); err != nil {
			return nil, err
		}
		if entry.EndPC, err = section.u16(); err != nil {
			return nil, err
		}
		if entry.HandlerPC, err = section.u16(); err != nil {
			return nil, err
		}
		catchOffset := section.Offset()
		if entry.CatchIndex, err = section.u16(); err != nil {
			return nil, err
		}
		entry.CatchOffset = catchOffset
		if entry.CatchIndex != 0 {
			entry.CatchClass, err = p.resolveClassReference(fmt.Sprintf("%s.exception_table[%d].catch_type", path, i), catchOffset, entry.CatchIndex)
			if err != nil {
				return nil, err
			}
		} else {
			p.addReference("exception_catch_type", fmt.Sprintf("%s.exception_table[%d].catch_type", path, i), catchOffset, 0, "<none>")
		}
		code.ExceptionTable = append(code.ExceptionTable, entry)
	}

	attributeCount, err := section.u16()
	if err != nil {
		return nil, err
	}
	code.Attributes, err = p.parseAttributes(section, path+".attributes", int(attributeCount))
	if err != nil {
		return nil, err
	}
	return code, nil
}

// scanBytecode walks instruction boundaries only to recover constant-pool
// operands. It never stores code bytes. An unknown opcode stops reference
// scanning; the Code length still provides exact structural alignment.
func (p *Parser) scanBytecode(section *Section, path string) (int, error) {
	codeStart := section.Offset()
	end := section.End()
	referenceCount := 0

	addRef := func(pc int64, offset int64, index uint16, instruction string, width ...int) error {
		entry, err := p.pool.Entry(index)
		if err != nil {
			return p.referenceError(offset, index, err)
		}
		referenceWidth := 2
		if len(width) > 0 {
			referenceWidth = width[0]
		}
		p.addReference("bytecode_"+instruction, fmt.Sprintf("%s.pc_%d.%s", path, pc, instruction), offset, index, entry.Value, referenceWidth)
		referenceCount++
		return nil
	}

	for section.Offset() < end {
		opOffset := section.Offset()
		opcode, err := section.u8()
		if err != nil {
			return referenceCount, err
		}
		pc := opOffset - codeStart

		switch opcode {
		case 0x10: // bipush
			if _, err := section.u8(); err != nil {
				return referenceCount, err
			}
		case 0x11: // sipush
			if _, err := section.u16(); err != nil {
				return referenceCount, err
			}
		case 0xbc: // newarray has one primitive type operand
			if _, err := section.u8(); err != nil {
				return referenceCount, err
			}
		case 0x12: // ldc
			offset := section.Offset()
			index, err := section.u8()
			if err != nil {
				return referenceCount, err
			}
			if err := addRef(pc, offset, uint16(index), "ldc", 1); err != nil {
				return referenceCount, err
			}
		case 0x13, 0x14: // ldc_w, ldc2_w
			offset := section.Offset()
			index, err := section.u16()
			if err != nil {
				return referenceCount, err
			}
			name := "ldc_w"
			if opcode == 0x14 {
				name = "ldc2_w"
			}
			if err := addRef(pc, offset, index, name); err != nil {
				return referenceCount, err
			}
		case 0x15, 0x16, 0x17, 0x18, 0x19, // iload..aload
			0x36, 0x37, 0x38, 0x39, 0x3a, // istore..astore
			0xa9: // ret
			if _, err := section.u8(); err != nil {
				return referenceCount, err
			}
		case 0x84: // iinc
			if _, err := section.u8(); err != nil {
				return referenceCount, err
			}
			if _, err := section.u8(); err != nil {
				return referenceCount, err
			}
		case 0x99, 0x9a, 0x9b, 0x9c, 0x9d, 0x9e,
			0x9f, 0xa0, 0xa1, 0xa2, 0xa3, 0xa4, 0xa5, 0xa6,
			0xa7, 0xa8, 0xc6, 0xc7:
			if _, err := section.u16(); err != nil {
				return referenceCount, err
			}
		case 0xc8, 0xc9: // goto_w, jsr_w
			if _, err := section.u32(); err != nil {
				return referenceCount, err
			}
		case 0xaa: // tableswitch
			if err := skipSwitchPadding(section, pc); err != nil {
				return referenceCount, err
			}
			if _, err := section.u32(); err != nil { // default
				return referenceCount, err
			}
			lowBits, err := section.u32()
			if err != nil {
				return referenceCount, err
			}
			highBits, err := section.u32()
			if err != nil {
				return referenceCount, err
			}
			low := int32(lowBits)
			high := int32(highBits)
			if high < low {
				return referenceCount, p.fail(ErrBadArrayLength, opOffset, "invalid tableswitch range %d..%d", low, high)
			}
			count := int64(high) - int64(low) + 1
			if count*4 > end-section.Offset() {
				return referenceCount, p.fail(ErrBadArrayLength, opOffset, "tableswitch offsets exceed Code length")
			}
			if err := section.discard(count * 4); err != nil {
				return referenceCount, err
			}
		case 0xab: // lookupswitch
			if err := skipSwitchPadding(section, pc); err != nil {
				return referenceCount, err
			}
			if _, err := section.u32(); err != nil { // default
				return referenceCount, err
			}
			pairCount, err := section.u32()
			if err != nil {
				return referenceCount, err
			}
			if int64(pairCount)*8 > end-section.Offset() {
				return referenceCount, p.fail(ErrBadArrayLength, opOffset, "invalid lookupswitch pair count %d", pairCount)
			}
			if err := section.discard(int64(pairCount) * 8); err != nil {
				return referenceCount, err
			}
		case 0xc4: // wide
			wideOpcode, err := section.u8()
			if err != nil {
				return referenceCount, err
			}
			switch wideOpcode {
			case 0x15, 0x16, 0x17, 0x18, 0x19, 0x36, 0x37, 0x38, 0x39, 0x3a, 0xa9:
				if _, err := section.u16(); err != nil {
					return referenceCount, err
				}
			case 0x84:
				if _, err := section.u16(); err != nil {
					return referenceCount, err
				}
				if _, err := section.u16(); err != nil {
					return referenceCount, err
				}
			default:
				return referenceCount, nil
			}
		case 0xb2, 0xb3, 0xb4, 0xb5, // getstatic..putfield
			0xb6, 0xb7, 0xb8: // invokevirtual..invokestatic
			offset := section.Offset()
			index, err := section.u16()
			if err != nil {
				return referenceCount, err
			}
			names := map[byte]string{
				0xb2: "getstatic", 0xb3: "putstatic", 0xb4: "getfield", 0xb5: "putfield",
				0xb6: "invokevirtual", 0xb7: "invokespecial", 0xb8: "invokestatic",
			}
			if err := addRef(pc, offset, index, names[opcode]); err != nil {
				return referenceCount, err
			}
		case 0xb9: // invokeinterface
			offset := section.Offset()
			index, err := section.u16()
			if err != nil {
				return referenceCount, err
			}
			if err := addRef(pc, offset, index, "invokeinterface"); err != nil {
				return referenceCount, err
			}
			if _, err := section.u8(); err != nil { // count
				return referenceCount, err
			}
			if _, err := section.u8(); err != nil { // zero
				return referenceCount, err
			}
		case 0xba: // invokedynamic
			offset := section.Offset()
			index, err := section.u16()
			if err != nil {
				return referenceCount, err
			}
			if err := addRef(pc, offset, index, "invokedynamic"); err != nil {
				return referenceCount, err
			}
			if _, err := section.u16(); err != nil { // zero
				return referenceCount, err
			}
		case 0xbb, 0xbd, 0xc0, 0xc1: // new, anewarray, checkcast, instanceof
			offset := section.Offset()
			index, err := section.u16()
			if err != nil {
				return referenceCount, err
			}
			names := map[byte]string{0xbb: "new", 0xbd: "anewarray", 0xc0: "checkcast", 0xc1: "instanceof"}
			if err := addRef(pc, offset, index, names[opcode]); err != nil {
				return referenceCount, err
			}
		case 0xc5: // multianewarray
			offset := section.Offset()
			index, err := section.u16()
			if err != nil {
				return referenceCount, err
			}
			if err := addRef(pc, offset, index, "multianewarray"); err != nil {
				return referenceCount, err
			}
			if _, err := section.u8(); err != nil { // dimensions
				return referenceCount, err
			}
		default:
			// Most opcodes are zero-operand instructions and the opcode byte
			// itself has already been consumed. A genuinely unknown opcode can
			// only perturb optional reference scanning; Code length alignment
			// is still enforced by parseCode.
			continue
		}
	}
	return referenceCount, nil
}

func skipSwitchPadding(section *Section, opcodePC int64) error {
	// The first switch operand byte is at code-relative opcodePC+1. Padding
	// makes the following u4 aligned to a four-byte code boundary.
	used := opcodePC + 1
	padding := (4 - used%4) % 4
	if padding == 0 {
		return nil
	}
	return section.discard(int64(padding))
}
