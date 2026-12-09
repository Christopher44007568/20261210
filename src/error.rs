use std::fmt;

/// A zero-based byte offset and one-based human-readable location.
///
/// Columns count bytes; DOT lexical tokens are byte-oriented while decoded
/// identifiers may contain UTF-8. Offset is the stable cross-chunk identity.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Pos {
    pub offset: u64,
    pub line: u32,
    pub column: u32,
}

impl Pos {
    pub const ZERO: Self = Self {
        offset: 0,
        line: 1,
        column: 1,
    };

    pub fn advance(&mut self, byte: u8) {
        self.offset += 1;
        if byte == b'\n' {
            self.line += 1;
            self.column = 1;
        } else if byte == b'\r' {
            self.column = 1;
        } else {
            self.column += 1;
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ErrorCode {
    UnexpectedEof,
    UnterminatedString,
    UnterminatedComment,
    UnterminatedHtml,
    UnexpectedToken,
    ExpectedToken,
    InvalidPort,
    UnclosedScope,
    InvalidGraphHeader,
    InvalidAttribute,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DotError {
    pub code: ErrorCode,
    pub message: String,
    pub pos: Pos,
    pub span_end: Option<Pos>,
}

impl DotError {
    pub fn new(code: ErrorCode, message: impl Into<String>, pos: Pos) -> Self {
        Self {
            code,
            message: message.into(),
            pos,
            span_end: None,
        }
    }

    pub fn with_end(mut self, end: Pos) -> Self {
        self.span_end = Some(end);
        self
    }
}

impl fmt::Display for DotError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "{} at byte {} (line {}, column {}): {}",
            self.code.label(),
            self.pos.offset,
            self.pos.line,
            self.pos.column,
            self.message
        )
    }
}

impl std::error::Error for DotError {}

impl ErrorCode {
    pub fn label(self) -> &'static str {
        match self {
            Self::UnexpectedEof => "unexpected end of input",
            Self::UnterminatedString => "unterminated quoted string",
            Self::UnterminatedComment => "unterminated block comment",
            Self::UnterminatedHtml => "unterminated HTML-like label",
            Self::UnexpectedToken => "unexpected token",
            Self::ExpectedToken => "expected token",
            Self::InvalidPort => "invalid port",
            Self::UnclosedScope => "unclosed subgraph or graph",
            Self::InvalidGraphHeader => "invalid graph header",
            Self::InvalidAttribute => "invalid attribute list",
        }
    }
}
