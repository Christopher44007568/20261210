package main

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"os"

	jclass "github.com/jclassstream/jclass"
)

func main() {
	format := flag.String("format", "json", "output format: json or text")
	flag.Usage = func() {
		fmt.Fprintf(os.Stderr, "Usage: %s [--format=json|text] <class-file>\n", os.Args[0])
	}
	flag.Parse()
	if flag.NArg() != 1 {
		flag.Usage()
		os.Exit(2)
	}

	report, err := jclass.ParseFile(flag.Arg(0))
	if report == nil {
		report = &jclass.Report{}
		var parseErr *jclass.ParseError
		if errors.As(err, &parseErr) {
			report.Error = parseErr
		} else if err != nil {
			report.Error = &jclass.ParseError{Code: jclass.ErrReadFailed, Message: err.Error()}
		}
	}

	if *format == "text" {
		printText(report)
	} else {
		encoder := json.NewEncoder(os.Stdout)
		encoder.SetIndent("", "  ")
		encoder.SetEscapeHTML(false)
		if encodeErr := encoder.Encode(report); encodeErr != nil {
			fmt.Fprintf(os.Stderr, "encode report: %v\n", encodeErr)
			os.Exit(1)
		}
	}

	if err != nil {
		var parseErr *jclass.ParseError
		if errors.As(err, &parseErr) {
			fmt.Fprintf(os.Stderr, "%s\n", parseErr)
		} else {
			fmt.Fprintf(os.Stderr, "parse failed: %v\n", err)
		}
		os.Exit(2)
	}
}

func printText(report *jclass.Report) {
	fmt.Printf("class: %s\n", report.ClassName)
	fmt.Printf("magic: %s version: %d.%d\n", report.MagicHex, report.MinorVersion, report.MajorVersion)
	if report.SuperClassName != "" {
		fmt.Printf("super: %s\n", report.SuperClassName)
	}
	if len(report.Interfaces) > 0 {
		names := make([]string, 0, len(report.Interfaces))
		for _, item := range report.Interfaces {
			names = append(names, item.Name)
		}
		fmt.Printf("interfaces: %v\n", names)
	}
	fmt.Printf("fields: %d methods: %d class_attributes: %d references: %d\n",
		len(report.Fields), len(report.Methods), len(report.Attributes), len(report.References))

	for _, field := range report.Fields {
		fmt.Printf("  field %s %s flags=%v offset=%d\n", field.Name, field.Descriptor, field.AccessFlagsNames, field.Offset)
	}
	for _, method := range report.Methods {
		signature := method.JavaSignature
		if signature == "" {
			signature = method.Descriptor
		}
		fmt.Printf("  method %s %s [%s]\n", method.Name, signature, method.AccessFlagsNames)
		if method.GenericSignature != "" {
			fmt.Printf("    generic: %s\n", method.GenericSignature)
		}
		if method.Code != nil {
			fmt.Printf("    code: length=%d refs=%d nested_attributes=%d\n",
				method.Code.CodeLength, method.Code.BytecodeRefCount, len(method.Code.Attributes))
		}
	}
	for _, attribute := range report.Attributes {
		state := "known"
		if attribute.Unknown {
			state = "unknown"
		}
		fmt.Printf("  attribute %s %s length=%d offset=%d\n", attribute.Name, state, attribute.Length, attribute.Offset)
	}
	if report.Error != nil {
		fmt.Printf("error: %s at %d: %s\n", report.Error.Code, report.Error.Offset, report.Error.Message)
	}
}
