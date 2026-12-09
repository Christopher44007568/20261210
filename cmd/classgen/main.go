package main

import (
	"flag"
	"fmt"
	"os"

	"github.com/jclassstream/jclass/classgen"
)

func main() {
	if len(os.Args) < 2 {
		fmt.Fprintln(os.Stderr, "usage: classgen rich -out FILE | large -out FILE -bytes N")
		os.Exit(2)
	}
	command := os.Args[1]
	flags := flag.NewFlagSet(command, flag.ExitOnError)
	out := flags.String("out", "generated.class", "output class file")
	size := flags.Int("bytes", 1<<20, "unknown-attribute payload size for large")
	entries := flags.Int("entries", 20000, "Utf8 entries for dense command")
	if err := flags.Parse(os.Args[2:]); err != nil {
		os.Exit(2)
	}

	var data []byte
	switch command {
	case "rich":
		data = classgen.Rich()
	case "large":
		if *size < 0 || *size > 1<<31 {
			fmt.Fprintln(os.Stderr, "bytes must be in [0, 2147483648)")
			os.Exit(2)
		}
		data = classgen.LargeUnknownClass(*size)
	case "dense":
		data = classgen.DenseClass(*entries)
	default:
		fmt.Fprintf(os.Stderr, "unknown command %q\n", command)
		os.Exit(2)
	}
	if err := os.WriteFile(*out, data, 0o644); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	fmt.Printf("wrote %s (%d bytes)\n", *out, len(data))
}
