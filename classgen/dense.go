package classgen

import (
	"strconv"
	"strings"
)

// DenseClass builds a class with many long Utf8 constants. It exercises the
// full constant-pool decoding/output path rather than only payload skipping.
func DenseClass(entries int) []byte {
	if entries <= 0 {
		entries = 20000
	}
	if entries > 50000 {
		entries = 50000
	}
	w := NewWriter()
	pool := w.Pool

	pattern := strings.Repeat("abcdefgh", 112) // 896 bytes
	for i := 0; i < entries; i++ {
		pool.Utf8(pattern + strconv.Itoa(i))
	}
	objectClass := pool.Class("java/lang/Object")
	thisClass := pool.Class("gen/DenseConstants")
	initName := pool.Utf8("<init>")
	voidDescriptor := pool.Utf8("()V")
	objectInit := pool.MemberRef(TagMethodref, "java/lang/Object", "<init>", "()V")
	code := []byte{0x2A, 0xB7}
	code = appendU16(code, objectInit)
	code = append(code, 0xB1)
	codeAttr := codeAttribute(w, 1, 1, code)

	w.U16(0x0021)
	w.U16(thisClass)
	w.U16(objectClass)
	w.U16(0)
	w.U16(0)
	w.U16(1)
	writeMethod(w, 0x0001, initName, voidDescriptor, codeAttr)
	w.U16(0)
	return w.Build(65)
}
