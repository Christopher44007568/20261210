package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"time"

	jclass "github.com/jclassstream/jclass"
)

type fileError struct {
	Path    string `json:"path"`
	Code    string `json:"code"`
	Offset  int64  `json:"offset"`
	Message string `json:"message"`
}

type report struct {
	Directory     string      `json:"directory"`
	Files         int         `json:"files"`
	Bytes         int64       `json:"bytes"`
	OK            int         `json:"ok"`
	Failed        int         `json:"failed"`
	Panics        int         `json:"panics"`
	DurationMS    float64     `json:"duration_ms"`
	MBPerSecond   float64     `json:"mb_per_second"`
	Errors        []fileError `json:"errors,omitempty"`
	PanicExamples []string    `json:"panic_examples,omitempty"`
}

func main() {
	dir := flag.String("dir", "", "directory containing .class files")
	out := flag.String("out", "", "optional JSON report path")
	maxErrors := flag.Int("max-errors", 50, "maximum error examples")
	flag.Parse()
	if *dir == "" {
		fmt.Fprintln(os.Stderr, "missing -dir")
		os.Exit(2)
	}

	result := report{Directory: *dir, Errors: []fileError{}, PanicExamples: []string{}}
	start := time.Now()
	_ = filepath.WalkDir(*dir, func(path string, entry os.DirEntry, walkErr error) error {
		if walkErr != nil {
			result.Errors = append(result.Errors, fileError{Path: path, Code: "walk_error", Message: walkErr.Error()})
			return nil
		}
		if entry.IsDir() || filepath.Ext(path) != ".class" {
			return nil
		}
		info, err := entry.Info()
		if err == nil {
			result.Bytes += info.Size()
		}
		result.Files++

		var parseErr error
		func() {
			defer func() {
				if recovered := recover(); recovered != nil {
					result.Panics++
					if len(result.PanicExamples) < *maxErrors {
						result.PanicExamples = append(result.PanicExamples, fmt.Sprintf("%s: %v", path, recovered))
					}
					parseErr = fmt.Errorf("panic: %v", recovered)
				}
			}()
			_, parseErr = jclass.ParseFile(path)
		}()

		if parseErr != nil {
			result.Failed++
			if len(result.Errors) < *maxErrors {
				item := fileError{Path: path, Code: "unknown", Message: parseErr.Error()}
				if pe, ok := jclass.AsParseError(parseErr); ok {
					item.Code = pe.Code
					item.Offset = pe.Offset
					item.Message = pe.Message
				}
				result.Errors = append(result.Errors, item)
			}
		} else {
			result.OK++
		}
		return nil
	})
	result.DurationMS = float64(time.Since(start).Microseconds()) / 1000
	result.MBPerSecond = float64(result.Bytes) / result.DurationMS / 1000

	sort.Slice(result.Errors, func(i, j int) bool { return result.Errors[i].Path < result.Errors[j].Path })
	encoder := json.NewEncoder(os.Stdout)
	encoder.SetIndent("", "  ")
	_ = encoder.Encode(result)
	if *out != "" {
		data, _ := json.MarshalIndent(result, "", "  ")
		if err := os.WriteFile(*out, data, 0o644); err != nil {
			fmt.Fprintln(os.Stderr, "write report:", err)
			os.Exit(1)
		}
	}
	if result.Failed != 0 || result.Panics != 0 {
		os.Exit(1)
	}
}
