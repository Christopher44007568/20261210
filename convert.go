package amqpframe

func asParseError(err error) *ParseError {
	if parseErr, ok := err.(*ParseError); ok {
		return parseErr
	}
	return &ParseError{Code: ErrInvalidMethod, Message: err.Error()}
}
