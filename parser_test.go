package jclass_test

import (
	"testing"

	jclass "github.com/jclassstream/jclass"
	"github.com/jclassstream/jclass/classgen"
)

func TestRichClassCompleteModelAndReferences(t *testing.T) {
	data := classgen.Rich()
	report, err := jclass.ParseBytes(data)
	requireParseOK(t, report, err)
	checkReferenceOffsets(t, data, report)

	if report.Magic != 0xCAFEBABE || report.MajorVersion != 65 || report.MinorVersion != 0 {
		t.Fatalf("bad header: magic=%x version=%d.%d", report.Magic, report.MinorVersion, report.MajorVersion)
	}
	if report.ClassName != "com/example/stream/RichExample" {
		t.Fatalf("class name=%q", report.ClassName)
	}
	if report.SuperClassName != "java/lang/Object" {
		t.Fatalf("super=%q", report.SuperClassName)
	}
	gotInterfaces := []string{}
	for _, item := range report.Interfaces {
		gotInterfaces = append(gotInterfaces, item.Name)
	}
	wantInterfaces := []string{"java/io/Serializable", "java/lang/Comparable"}
	if len(gotInterfaces) != len(wantInterfaces) {
		t.Fatalf("interfaces=%v", gotInterfaces)
	}
	for i := range wantInterfaces {
		if gotInterfaces[i] != wantInterfaces[i] {
			t.Fatalf("interfaces=%v want %v", gotInterfaces, wantInterfaces)
		}
	}

	if len(report.Fields) != 4 || len(report.Methods) != 4 || len(report.Attributes) != 7 {
		t.Fatalf("counts fields=%d methods=%d classAttrs=%d", len(report.Fields), len(report.Methods), len(report.Attributes))
	}

	magicField := report.Fields[0]
	if magicField.Name != "MAGIC" || magicField.ConstantValue == nil {
		t.Fatalf("MAGIC field missing constant value: %+v", magicField)
	}
	longConstant := report.ConstantPool[magicField.ConstantValue.Index]
	if longConstant.Tag != 5 || !longConstant.OccupiesTwoSlots || longConstant.LongValue != 0x123456789ABCDEF0 {
		t.Fatalf("bad Long constant: %+v", longConstant)
	}
	if next := report.ConstantPool[magicField.ConstantValue.Index+1]; !next.Placeholder {
		t.Fatalf("Long second slot was not marked placeholder: %+v", next)
	}

	tests := []struct {
		name       string
		descriptor string
		java       string
	}{
		{"<init>", "()V", "void RichExample()"},
		{"greet", "(Ljava/lang/String;I)Ljava/lang/String;", "java.lang.String greet(java.lang.String, int)"},
		{"sum", "([I)I", "int sum(int[])"},
		{"dynamicRun", "()V", "void dynamicRun()"},
	}
	for _, test := range tests {
		method := methodByName(report, test.name)
		if method == nil {
			t.Fatalf("missing method %s", test.name)
		}
		if method.Descriptor != test.descriptor {
			t.Fatalf("%s descriptor=%q want %q", test.name, method.Descriptor, test.descriptor)
		}
		if method.JavaSignature != test.java {
			t.Fatalf("%s java signature=%q want %q", test.name, method.JavaSignature, test.java)
		}
	}

	greet := methodByName(report, "greet")
	if greet.GenericSignature != "(Ljava/lang/String;I)Ljava/lang/String;" {
		t.Fatalf("greet generic signature=%q", greet.GenericSignature)
	}
	labels := report.Fields[3]
	if labels.GenericSignature != "Ljava/util/List<Ljava/lang/String;>;" {
		t.Fatalf("labels generic signature=%q", labels.GenericSignature)
	}
	if report.GenericSignature != "Lcom/example/stream/RichExample;" {
		t.Fatalf("class generic signature=%q", report.GenericSignature)
	}

	classUnknown := report.Attributes[0]
	if classUnknown.Name != "X-Cross-Package-Unknown" || !classUnknown.Unknown || classUnknown.Length != 96 {
		t.Fatalf("first class attribute should be unknown fixture: %+v", classUnknown)
	}
	if source := attributeByName(report.Attributes, "SourceFile"); source == nil || source.Details == nil {
		t.Fatal("unknown attribute before SourceFile broke later class attribute")
	}

	init := methodByName(report, "<init>")
	if init.Code == nil || len(init.Code.Attributes) != 2 {
		t.Fatalf("init code attributes=%+v", init.Code)
	}
	if init.Code.Attributes[0].Name != "X-Code-Note" || !init.Code.Attributes[0].Unknown {
		t.Fatalf("nested unknown should be first: %+v", init.Code.Attributes[0])
	}
	if init.Code.Attributes[1].Name != "LineNumberTable" {
		t.Fatalf("nested known attribute after unknown missing: %+v", init.Code.Attributes[1])
	}

	greetAnnotations := attributeByName(greet.Attributes, "RuntimeVisibleAnnotations")
	if greetAnnotations == nil {
		t.Fatal("missing greet annotations")
	}
	annotationInfo, ok := greetAnnotations.Details.(*jclass.AnnotationsInfo)
	if !ok || len(annotationInfo.Annotations) != 1 || len(annotationInfo.Annotations[0].Pairs) != 3 {
		t.Fatalf("bad annotation details: %+v", greetAnnotations.Details)
	}

	bootstrap := attributeByName(report.Attributes, "BootstrapMethods")
	if bootstrap == nil {
		t.Fatal("missing BootstrapMethods")
	}
	bootstrapInfo, ok := bootstrap.Details.(*jclass.BootstrapMethodsInfo)
	if !ok || len(bootstrapInfo.Methods) != 1 || len(bootstrapInfo.Methods[0].Arguments) != 0 {
		t.Fatalf("bad bootstrap details: %+v", bootstrap.Details)
	}

	if report.Stats.UnknownAttributeCount != 2 {
		t.Fatalf("unknown count=%d", report.Stats.UnknownAttributeCount)
	}
	if report.Stats.NestedAttributeCount != 6 {
		t.Fatalf("nested count=%d want 6", report.Stats.NestedAttributeCount)
	}
	if report.Stats.BytecodeReferenceCount != 9 {
		t.Fatalf("bytecode refs=%d", report.Stats.BytecodeReferenceCount)
	}
}
