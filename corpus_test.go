package jclass_test

import (
	"os"
	"path/filepath"
	"testing"

	jclass "github.com/jclassstream/jclass"
)

// TestJDKCorpusReferenceOffsets is an optional external-corpus oracle. The
// parser itself remains one-pass and streaming; this test only reads fixture
// bytes to verify that every emitted reference points at the encoded index.
func TestJDKCorpusReferenceOffsets(t *testing.T) {
	dir := os.Getenv("JCLASS_CORPUS_DIR")
	if dir == "" {
		t.Skip("set JCLASS_CORPUS_DIR to an extracted JDK class directory")
	}
	count := 0
	err := filepath.WalkDir(dir, func(path string, entry os.DirEntry, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		if entry.IsDir() || filepath.Ext(path) != ".class" {
			return nil
		}
		data, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		report, err := jclass.ParseBytes(data)
		if err != nil {
			return err
		}
		checkReferenceOffsets(t, data, report)
		count++
		return nil
	})
	if err != nil {
		t.Fatalf("corpus check failed after %d files: %v", count, err)
	}
	if count == 0 {
		t.Fatalf("no class files under %s", dir)
	}
	t.Logf("verified reference offsets for %d class files", count)
}
