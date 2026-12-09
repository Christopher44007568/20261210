package classgen

import "bytes"

const (
	TagFieldref        byte = 9
	TagMethodref       byte = 10
	TagInterfaceMethod byte = 11
)

func markerAnnotation(w *Writer) []byte {
	pool := w.Pool
	typeIndex := pool.Utf8("Lcom/example/stream/Marker;")
	payload := NewPayload()
	payload.U16(typeIndex)
	payload.U16(3)

	valueName := pool.Utf8("value")
	valueString := pool.String("greeted-✅")
	payload.U16(valueName)
	payload.U8('s')
	payload.U16(valueString)

	timesName := pool.Utf8("times")
	timesValue := pool.Integer(7)
	payload.U16(timesName)
	payload.U8('I')
	payload.U16(timesValue)

	nestedName := pool.Utf8("nested")
	nestedType := pool.Utf8("Lcom/example/stream/Marker;")
	payload.U16(nestedName)
	payload.U8('@')
	payload.U16(nestedType)
	payload.U16(0)
	return payload.Bytes()
}

func annotationAttribute(w *Writer, name string) []byte {
	annotation := markerAnnotation(w)
	payload := NewPayload()
	payload.U16(1)
	payload.Raw(annotation)
	return w.AttributeBytes(name, payload.Bytes())
}

func lineNumberAttribute(w *Writer, entries int) []byte {
	payload := NewPayload()
	payload.U16(uint16(entries))
	for i := 0; i < entries; i++ {
		payload.U16(uint16(i % 250))
		payload.U16(uint16(100 + i))
	}
	return w.AttributeBytes("LineNumberTable", payload.Bytes())
}

func codeAttribute(w *Writer, maxStack, maxLocals uint16, code []byte, nested ...[]byte) []byte {
	payload := NewPayload()
	payload.U16(maxStack)
	payload.U16(maxLocals)
	payload.U32(uint32(len(code)))
	payload.Raw(code)
	payload.U16(0) // exception table length
	payload.U16(uint16(len(nested)))
	for _, attribute := range nested {
		payload.Raw(attribute)
	}
	return w.AttributeBytes("Code", payload.Bytes())
}

// Rich returns a broad fixture exercising cross-package names, Long/Double
// pool slots, descriptors, generic signatures, annotations, nested Code
// attributes, BootstrapMethods/InvokeDynamic, and an unknown attribute.
func Rich() []byte {
	w := NewWriter()
	p := w.Pool

	objectClass := p.Class("java/lang/Object")
	serializableClass := p.Class("java/io/Serializable")
	comparableClass := p.Class("java/lang/Comparable")
	richClass := p.Class("com/example/stream/RichExample")
	builderClass := p.Class("com/example/stream/RichExample$Builder")
	markerDescriptor := p.Utf8("Lcom/example/stream/Marker;")
	_ = markerDescriptor

	objectInit := p.MemberRef(TagMethodref, "java/lang/Object", "<init>", "()V")
	stringBuilderClass := p.Class("java/lang/StringBuilder")
	sbInit := p.MemberRef(TagMethodref, "java/lang/StringBuilder", "<init>", "()V")
	sbAppendString := p.MemberRef(TagMethodref, "java/lang/StringBuilder", "append", "(Ljava/lang/String;)Ljava/lang/StringBuilder;")
	sbAppendInt := p.MemberRef(TagMethodref, "java/lang/StringBuilder", "append", "(I)Ljava/lang/StringBuilder;")
	sbToString := p.MemberRef(TagMethodref, "java/lang/StringBuilder", "toString", "()Ljava/lang/String;")
	helloConstant := p.String("hello ")
	ioExceptionClass := p.Class("java/io/IOException")
	runtimeClass := p.Class("java/lang/Runtime")
	_ = runtimeClass
	runtimeGetRuntime := p.MemberRef(TagMethodref, "java/lang/Runtime", "getRuntime", "()Ljava/lang/Runtime;")
	bootstrapHandle := p.MethodHandle(6, runtimeGetRuntime)
	indyRun := p.InvokeDynamic(0, "run", "()V")

	magicName := p.Utf8("MAGIC")
	longDescriptor := p.Utf8("J")
	magicConstant := p.Long(0x123456789ABCDEF0)
	magicValuePayload := NewPayload()
	magicValuePayload.U16(magicConstant)
	magicConstantAttr := w.AttributeBytes("ConstantValue", magicValuePayload.Bytes())

	nameFieldName := p.Utf8("name")
	stringDescriptor := p.Utf8("Ljava/lang/String;")
	countsFieldName := p.Utf8("counts")
	intArrayDescriptor := p.Utf8("[I")
	labelsFieldName := p.Utf8("labels")
	listDescriptor := p.Utf8("Ljava/util/List;")
	listSignature := p.Utf8("Ljava/util/List<Ljava/lang/String;>;")
	listSignaturePayload := NewPayload()
	listSignaturePayload.U16(listSignature)
	listSignatureAttr := w.AttributeBytes("Signature", listSignaturePayload.Bytes())

	initName := p.Utf8("<init>")
	voidDescriptor := p.Utf8("()V")
	initCode := []byte{0x2A, 0xB7}
	initCode = appendU16(initCode, objectInit)
	initCode = append(initCode, 0xB1)
	initLine := lineNumberAttribute(w, 1)
	unknownCodePayload := []byte{0x00, 0x01, 0xCA, 0xFE, 0x10, 0x20}
	unknownCodeAttr := w.AttributeBytes("X-Code-Note", unknownCodePayload)
	initCodeAttr := codeAttribute(w, 1, 1, initCode, unknownCodeAttr, initLine)

	greetName := p.Utf8("greet")
	greetDescriptor := p.Utf8("(Ljava/lang/String;I)Ljava/lang/String;")
	var greetCode []byte
	greetCode = append(greetCode, 0xBB)
	greetCode = appendU16(greetCode, stringBuilderClass)
	greetCode = append(greetCode, 0x59)
	greetCode = append(greetCode, 0xB7)
	greetCode = appendU16(greetCode, sbInit)
	greetCode = append(greetCode, 0x12, byte(helloConstant))
	greetCode = append(greetCode, 0xB6)
	greetCode = appendU16(greetCode, sbAppendString)
	greetCode = append(greetCode, 0x2A)
	greetCode = append(greetCode, 0xB6)
	greetCode = appendU16(greetCode, sbAppendString)
	greetCode = append(greetCode, 0x1B)
	greetCode = append(greetCode, 0xB6)
	greetCode = appendU16(greetCode, sbAppendInt)
	greetCode = append(greetCode, 0xB6)
	greetCode = appendU16(greetCode, sbToString)
	greetCode = append(greetCode, 0xB0)
	greetLine := lineNumberAttribute(w, 8)
	greetCodeAttr := codeAttribute(w, 4, 2, greetCode, greetLine)
	greetAnnotations := annotationAttribute(w, "RuntimeVisibleAnnotations")
	greetSignatureText := p.Utf8("(Ljava/lang/String;I)Ljava/lang/String;")
	greetSignaturePayload := NewPayload()
	greetSignaturePayload.U16(greetSignatureText)
	greetSignatureAttr := w.AttributeBytes("Signature", greetSignaturePayload.Bytes())
	exceptionsPayload := NewPayload()
	exceptionsPayload.U16(1)
	exceptionsPayload.U16(ioExceptionClass)
	greetExceptionsAttr := w.AttributeBytes("Exceptions", exceptionsPayload.Bytes())

	sumName := p.Utf8("sum")
	sumDescriptor := p.Utf8("([I)I")
	sumCode := []byte{0x03, 0x3C, 0x03, 0x1B, 0x2A, 0x2E, 0x60, 0x3C, 0x1B, 0x99, 0x00, 0x05, 0xAC}
	sumLine := lineNumberAttribute(w, 256)
	valuesName := p.Utf8("values")
	iName := p.Utf8("i")
	intDescriptor := p.Utf8("I")
	localTable := NewPayload()
	localTable.U16(2)
	localTable.U16(0)
	localTable.U16(4)
	localTable.U16(valuesName)
	localTable.U16(intArrayDescriptor)
	localTable.U16(0)
	localTable.U16(4)
	localTable.U16(4)
	localTable.U16(iName)
	localTable.U16(intDescriptor)
	localTable.U16(1)
	sumLocalAttr := w.AttributeBytes("LocalVariableTable", localTable.Bytes())
	sumCodeAttr := codeAttribute(w, 2, 2, sumCode, sumLine, sumLocalAttr)
	paramsPayload := NewPayload()
	paramsPayload.U8(1)
	paramsPayload.U16(valuesName)
	paramsPayload.U16(0)
	sumParamsAttr := w.AttributeBytes("MethodParameters", paramsPayload.Bytes())

	dynamicName := p.Utf8("dynamicRun")
	dynamicDescriptor := voidDescriptor
	dynamicCode := []byte{0xBA}
	dynamicCode = appendU16(dynamicCode, indyRun)
	dynamicCode = appendU16(dynamicCode, 0)
	dynamicCode = append(dynamicCode, 0xB1)
	dynamicLine := lineNumberAttribute(w, 2)
	dynamicCodeAttr := codeAttribute(w, 1, 1, dynamicCode, dynamicLine)

	sourceFileText := p.Utf8("RichExample.java")
	sourceFilePayload := NewPayload()
	sourceFilePayload.U16(sourceFileText)
	sourceFileAttr := w.AttributeBytes("SourceFile", sourceFilePayload.Bytes())
	classSignatureText := p.Utf8("Lcom/example/stream/RichExample;")
	classSignaturePayload := NewPayload()
	classSignaturePayload.U16(classSignatureText)
	classSignatureAttr := w.AttributeBytes("Signature", classSignaturePayload.Bytes())

	innerClassesPayload := NewPayload()
	innerClassesPayload.U16(1)
	innerClassesPayload.U16(builderClass)
	innerClassesPayload.U16(richClass)
	builderName := p.Utf8("Builder")
	innerClassesPayload.U16(builderName)
	innerClassesPayload.U16(0x0009)
	innerClassesAttr := w.AttributeBytes("InnerClasses", innerClassesPayload.Bytes())

	nestPayload := NewPayload()
	nestPayload.U16(2)
	nestPayload.U16(richClass)
	nestPayload.U16(builderClass)
	nestAttr := w.AttributeBytes("NestMembers", nestPayload.Bytes())

	classAnnotations := annotationAttribute(w, "RuntimeVisibleAnnotations")

	bootstrapPayload := NewPayload()
	bootstrapPayload.U16(1)
	bootstrapPayload.U16(bootstrapHandle)
	bootstrapPayload.U16(0)
	bootstrapAttr := w.AttributeBytes("BootstrapMethods", bootstrapPayload.Bytes())

	unknownPayload := make([]byte, 96)
	for i := range unknownPayload {
		unknownPayload[i] = byte(i * 7)
	}
	unknownPayload[0] = 0xCA
	unknownPayload[1] = 0xFE
	unknownClassAttr := w.AttributeBytes("X-Cross-Package-Unknown", unknownPayload)

	// ClassFile header and members in exact file order.
	w.U16(0x0021) // ACC_PUBLIC | ACC_SUPER
	w.U16(richClass)
	w.U16(objectClass)
	w.U16(2)
	w.U16(serializableClass)
	w.U16(comparableClass)

	w.U16(4)
	writeField(w, 0x0019, magicName, longDescriptor, magicConstantAttr) // PRIVATE STATIC FINAL
	writeField(w, 0x0002, nameFieldName, stringDescriptor)
	writeField(w, 0x0001, countsFieldName, intArrayDescriptor)
	writeField(w, 0x0001, labelsFieldName, listDescriptor, listSignatureAttr)

	w.U16(4)
	writeMethod(w, 0x0001, initName, voidDescriptor, initCodeAttr)
	writeMethod(w, 0x0009, greetName, greetDescriptor, greetCodeAttr, greetAnnotations, greetSignatureAttr, greetExceptionsAttr)
	writeMethod(w, 0x0009, sumName, sumDescriptor, sumCodeAttr, sumParamsAttr)
	writeMethod(w, 0x0009, dynamicName, dynamicDescriptor, dynamicCodeAttr)

	classAttributes := [][]byte{
		unknownClassAttr, sourceFileAttr, classSignatureAttr, innerClassesAttr,
		nestAttr, classAnnotations, bootstrapAttr,
	}
	w.U16(uint16(len(classAttributes)))
	for _, attribute := range classAttributes {
		w.Raw(attribute)
	}
	return w.Build(65)
}

func writeField(w *Writer, access, nameIndex, descriptorIndex uint16, attributes ...[]byte) {
	w.U16(access)
	w.U16(nameIndex)
	w.U16(descriptorIndex)
	w.U16(uint16(len(attributes)))
	for _, attribute := range attributes {
		w.Raw(attribute)
	}
}

func writeMethod(w *Writer, access, nameIndex, descriptorIndex uint16, attributes ...[]byte) {
	w.U16(access)
	w.U16(nameIndex)
	w.U16(descriptorIndex)
	w.U16(uint16(len(attributes)))
	for _, attribute := range attributes {
		w.Raw(attribute)
	}
}

// LargeUnknownClass produces a class dominated by one unknown attribute whose
// declared payload is payloadSize bytes. The parser must skip it by length.
func LargeUnknownClass(payloadSize int) []byte {
	w := NewWriter()
	p := w.Pool
	objectClass := p.Class("java/lang/Object")
	thisClass := p.Class("gen/LargeUnknown")
	initName := p.Utf8("<init>")
	voidDescriptor := p.Utf8("()V")
	objectInit := p.MemberRef(TagMethodref, "java/lang/Object", "<init>", "()V")
	code := []byte{0x2A, 0xB7}
	code = appendU16(code, objectInit)
	code = append(code, 0xB1)
	codeAttr := codeAttribute(w, 1, 1, code)

	payload := bytes.Repeat([]byte{0x5A}, payloadSize)
	unknownAttr := w.AttributeBytes("X-Large-Payload", payload)

	w.U16(0x0021)
	w.U16(thisClass)
	w.U16(objectClass)
	w.U16(0)
	w.U16(0)
	w.U16(1)
	writeMethod(w, 0x0001, initName, voidDescriptor, codeAttr)
	w.U16(1)
	w.Raw(unknownAttr)
	return w.Build(65)
}
