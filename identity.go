package mimeflow

type identityDecoder struct{}

func (identityDecoder) feed(p []byte, _ int64, dst []byte) ([]byte, error) {
	return append(dst, p...), nil
}

func (identityDecoder) finish(int64) error { return nil }

func (identityDecoder) boundarySafe() bool { return false }

func (identityDecoder) headerResyncAllowed() bool { return false }
