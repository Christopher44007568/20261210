package jclass

import (
	"fmt"
	"strings"
)

func baseTypeName(code byte) (string, string, error) {
	switch code {
	case 'V':
		return "void", "void", nil
	case 'Z':
		return "boolean", "Z", nil
	case 'B':
		return "byte", "B", nil
	case 'C':
		return "char", "C", nil
	case 'S':
		return "short", "S", nil
	case 'I':
		return "int", "I", nil
	case 'J':
		return "long", "J", nil
	case 'F':
		return "float", "F", nil
	case 'D':
		return "double", "D", nil
	default:
		return "", "", fmt.Errorf("unknown base type %q", string(code))
	}
}

// parseFieldType parses one JVM field descriptor starting at index i and
// returns the type plus the index immediately after it.
func parseFieldType(descriptor string, i int) (TypeInfo, int, error) {
	dimensions := 0
	for i < len(descriptor) && descriptor[i] == '[' {
		dimensions++
		i++
		if dimensions > 255 {
			return TypeInfo{}, i, fmt.Errorf("array dimensions too large")
		}
	}
	if i >= len(descriptor) {
		return TypeInfo{}, i, fmt.Errorf("missing field type")
	}

	var info TypeInfo
	info.Dimensions = dimensions
	switch descriptor[i] {
	case 'L':
		end := strings.IndexByte(descriptor[i+1:], ';')
		if end < 0 {
			return TypeInfo{}, i, fmt.Errorf("unterminated object type")
		}
		end += i + 1
		internalName := descriptor[i+1 : end]
		if internalName == "" || strings.ContainsAny(internalName, ".;[") {
			return TypeInfo{}, end + 1, fmt.Errorf("invalid object internal name %q", internalName)
		}
		info.Kind = "class"
		info.ClassName = strings.ReplaceAll(internalName, "/", ".")
		info.JavaType = info.ClassName
		info.Descriptor = descriptor[i : end+1]
		return applyArraySuffix(info, dimensions), end + 1, nil
	default:
		javaName, jvmCode, err := baseTypeName(descriptor[i])
		if err != nil {
			return TypeInfo{}, i, err
		}
		info.Kind = "primitive"
		info.JavaType = javaName
		info.Descriptor = string(descriptor[i])
		_ = jvmCode
		return applyArraySuffix(info, dimensions), i + 1, nil
	}
}

func applyArraySuffix(info TypeInfo, dimensions int) TypeInfo {
	if dimensions == 0 {
		return info
	}
	info.Descriptor = strings.Repeat("[", dimensions) + info.Descriptor
	info.JavaType += strings.Repeat("[]", dimensions)
	return info
}

func ParseMethodDescriptor(descriptor string) (MethodSignature, error) {
	var signature MethodSignature
	if !strings.HasPrefix(descriptor, "(") {
		return signature, fmt.Errorf("method descriptor must start with '('")
	}
	i := 1
	for i < len(descriptor) && descriptor[i] != ')' {
		param, next, err := parseFieldType(descriptor, i)
		if err != nil {
			return signature, err
		}
		signature.Parameters = append(signature.Parameters, param)
		i = next
	}
	if i >= len(descriptor) || descriptor[i] != ')' {
		return signature, fmt.Errorf("missing closing ')' in method descriptor")
	}
	returnType, next, err := parseFieldType(descriptor, i+1)
	if err != nil {
		return signature, err
	}
	if next != len(descriptor) {
		return signature, fmt.Errorf("trailing bytes in method descriptor at %d", next)
	}
	signature.Return = returnType
	return signature, nil
}

func JavaMethodSignature(className, methodName, descriptor string) (string, error) {
	signature, err := ParseMethodDescriptor(descriptor)
	if err != nil {
		return "", err
	}
	params := make([]string, 0, len(signature.Parameters))
	for _, parameter := range signature.Parameters {
		params = append(params, parameter.JavaType)
	}
	displayName := methodName
	if methodName == "<init>" {
		binaryClassName := strings.ReplaceAll(className, "/", ".")
		displayName = binaryClassName
		if idx := strings.LastIndex(binaryClassName, "."); idx >= 0 {
			displayName = binaryClassName[idx+1:]
		}
	}
	return fmt.Sprintf("%s %s(%s)", signature.Return.JavaType, displayName, strings.Join(params, ", ")), nil
}
