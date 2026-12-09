use crate::error::{DotError, ErrorCode, Pos};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TokenKind {
    Ident,
    String,
    Html,
    LBrace,
    RBrace,
    LBracket,
    RBracket,
    Colon,
    Eq,
    Comma,
    Semicolon,
    EdgeDirected,
    EdgeUndirected,
    Punct(u8),
    Unknown(u8),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Token {
    pub kind: TokenKind,
    pub start: Pos,
    pub end_offset: u64,
    pub text: String,
}

impl Token {
    fn new(kind: TokenKind, start: Pos, end_offset: u64, text: impl Into<String>) -> Self {
        Self {
            kind,
            start,
            end_offset,
            text: text.into(),
        }
    }

    fn simple(kind: TokenKind, start: Pos, end_offset: u64) -> Self {
        Self {
            kind,
            start,
            end_offset,
            text: String::new(),
        }
    }

    pub fn is_ident_like(&self) -> bool {
        matches!(self.kind, TokenKind::Ident | TokenKind::String)
    }
}

#[derive(Debug)]
struct UnicodeEscape {
    count: u8,
    value: u32,
}

#[derive(Debug, Default)]
enum Mode {
    #[default]
    Normal,
    LineComment,
    BlockComment {
        start: Pos,
        star: bool,
    },
    String {
        start: Pos,
        decoded: Vec<u8>,
        escape: bool,
        line_continuation: bool,
        unicode: Option<UnicodeEscape>,
    },
    Html {
        start: Pos,
        raw: Vec<u8>,
        quote: Option<u8>,
        in_tag: bool,
        special: bool,
        closing: bool,
        self_closing: bool,
        depth: u32,
    },
    Word {
        start: Pos,
        bytes: Vec<u8>,
    },
    Dash {
        start: Pos,
    },
    Slash {
        start: Pos,
    },
}

/// Byte-at-a-time incremental DOT lexer.
///
/// The lexer never retains the complete input. A chunk boundary only changes
/// when `feed` is called; all lexical state is carried in `Mode`.
#[derive(Debug)]
pub struct Lexer {
    mode: Mode,
    pos: Pos,
    finished: bool,
}

impl Default for Lexer {
    fn default() -> Self {
        Self {
            mode: Mode::Normal,
            pos: Pos::ZERO,
            finished: false,
        }
    }
}

fn is_whitespace(byte: u8) -> bool {
    matches!(byte, b' ' | b'\t' | b'\n' | b'\r' | 0x0C | 0x0B)
}

fn is_word_start(byte: u8) -> bool {
    byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'#' | b'$') || byte >= 0x80
}

fn is_word_continue(byte: u8) -> bool {
    byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'.' | b'#' | b'$') || byte >= 0x80
}

impl Lexer {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn position(&self) -> Pos {
        self.pos
    }

    pub fn feed(&mut self, input: &[u8], tokens: &mut Vec<Token>) {
        for &byte in input {
            let here = self.pos;
            self.pos.advance(byte);
            self.step(byte, here, tokens);
        }
    }

    pub fn finish(&mut self, tokens: &mut Vec<Token>) -> Result<(), DotError> {
        self.finished = true;
        let mode = std::mem::take(&mut self.mode);
        match mode {
            Mode::Normal | Mode::LineComment => {}
            Mode::Word { start, bytes } => {
                let text = String::from_utf8(bytes)
                    .unwrap_or_else(|error| String::from_utf8_lossy(error.as_bytes()).into_owned());
                tokens.push(Token::new(TokenKind::Ident, start, self.pos.offset, text));
            }
            Mode::Dash { start } => tokens.push(Token::new(
                TokenKind::Punct(b'-'),
                start,
                self.pos.offset,
                String::new(),
            )),
            Mode::Slash { start } => tokens.push(Token::new(
                TokenKind::Punct(b'/'),
                start,
                self.pos.offset,
                String::new(),
            )),
            Mode::String { start, .. } => {
                return Err(DotError::new(
                    ErrorCode::UnterminatedString,
                    "quoted string is missing its closing double quote",
                    start,
                ))
            }
            Mode::BlockComment { start, .. } => {
                return Err(DotError::new(
                    ErrorCode::UnterminatedComment,
                    "block comment is missing its closing `*/`",
                    start,
                ))
            }
            Mode::Html { start, .. } => {
                return Err(DotError::new(
                    ErrorCode::UnterminatedHtml,
                    "HTML-like label is missing its closing `>`",
                    start,
                ))
            }
        }
        Ok(())
    }

    fn push_simple(&self, tokens: &mut Vec<Token>, kind: TokenKind, start: Pos, text: &str) {
        let _ = text;
        tokens.push(Token::simple(kind, start, self.pos.offset));
    }

    fn step(&mut self, byte: u8, here: Pos, tokens: &mut Vec<Token>) {
        match &mut self.mode {
            Mode::Normal => self.normal_byte(byte, here, tokens),
            Mode::LineComment => {
                if byte == b'\n' {
                    self.mode = Mode::Normal;
                }
            }
            Mode::BlockComment { star, .. } => {
                if *star && byte == b'/' {
                    self.mode = Mode::Normal;
                } else {
                    *star = byte == b'*';
                }
            }
            Mode::String { .. } => self.step_string(byte, here, tokens),
            Mode::Html { .. } => self.step_html(byte, here, tokens),
            Mode::Word { .. } => self.step_word(byte, here, tokens),
            Mode::Dash { start } => {
                let start = *start;
                self.step_dash(byte, here, start, tokens);
            }
            Mode::Slash { start } => {
                let start = *start;
                self.step_slash(byte, here, start, tokens);
            }
        }
    }

    fn normal_byte(&mut self, byte: u8, here: Pos, tokens: &mut Vec<Token>) {
        if is_whitespace(byte) {
            return;
        }
        match byte {
            b'/' => self.mode = Mode::Slash { start: here },
            b'-' => self.mode = Mode::Dash { start: here },
            b'"' => {
                self.mode = Mode::String {
                    start: here,
                    decoded: Vec::new(),
                    escape: false,
                    line_continuation: false,
                    unicode: None,
                };
            }
            b'<' => {
                self.mode = Mode::Html {
                    start: here,
                    raw: vec![b'<'],
                    quote: None,
                    in_tag: true,
                    special: false,
                    closing: false,
                    self_closing: false,
                    depth: 0,
                };
            }
            b'{' => self.push_simple(tokens, TokenKind::LBrace, here, "{"),
            b'}' => self.push_simple(tokens, TokenKind::RBrace, here, "}"),
            b'[' => self.push_simple(tokens, TokenKind::LBracket, here, "["),
            b']' => self.push_simple(tokens, TokenKind::RBracket, here, "]"),
            b':' => self.push_simple(tokens, TokenKind::Colon, here, ":"),
            b'=' => self.push_simple(tokens, TokenKind::Eq, here, "="),
            b',' => self.push_simple(tokens, TokenKind::Comma, here, ","),
            b';' => self.push_simple(tokens, TokenKind::Semicolon, here, ";"),
            b'#' => self.mode = Mode::LineComment,
            b'(' => self.push_simple(tokens, TokenKind::Punct(b'('), here, "("),
            b')' => self.push_simple(tokens, TokenKind::Punct(b')'), here, ")"),
            b'+' => self.push_simple(tokens, TokenKind::Punct(b'+'), here, "+"),
            _ if is_word_start(byte) => {
                self.mode = Mode::Word {
                    start: here,
                    bytes: vec![byte],
                };
            }
            _ => tokens.push(Token::new(
                TokenKind::Unknown(byte),
                here,
                self.pos.offset,
                String::from_utf8_lossy(&[byte]).into_owned(),
            )),
        }
    }

    fn step_word(&mut self, byte: u8, here: Pos, tokens: &mut Vec<Token>) {
        if let Mode::Word { bytes, .. } = &mut self.mode {
            if is_word_continue(byte) {
                bytes.push(byte);
                return;
            }
        }
        let Mode::Word { start, bytes } = std::mem::take(&mut self.mode) else {
            unreachable!("word lexer state");
        };
        let text = String::from_utf8(bytes)
            .unwrap_or_else(|error| String::from_utf8_lossy(error.as_bytes()).into_owned());
        tokens.push(Token::new(TokenKind::Ident, start, here.offset, text));
        self.normal_byte(byte, here, tokens);
    }

    fn step_dash(&mut self, byte: u8, here: Pos, start: Pos, tokens: &mut Vec<Token>) {
        match byte {
            b'>' => {
                tokens.push(Token::simple(
                    TokenKind::EdgeDirected,
                    start,
                    self.pos.offset,
                ));
                self.mode = Mode::Normal;
            }
            b'-' => {
                tokens.push(Token::simple(
                    TokenKind::EdgeUndirected,
                    start,
                    self.pos.offset,
                ));
                self.mode = Mode::Normal;
            }
            _ => {
                tokens.push(Token::simple(TokenKind::Punct(b'-'), start, here.offset));
                self.mode = Mode::Normal;
                self.normal_byte(byte, here, tokens);
            }
        }
    }

    fn step_slash(&mut self, byte: u8, here: Pos, start: Pos, tokens: &mut Vec<Token>) {
        match byte {
            b'/' => self.mode = Mode::LineComment,
            b'*' => {
                self.mode = Mode::BlockComment { start, star: false };
            }
            _ => {
                tokens.push(Token::simple(TokenKind::Punct(b'/'), start, here.offset));
                self.mode = Mode::Normal;
                self.normal_byte(byte, here, tokens);
            }
        }
    }

    fn step_string(&mut self, byte: u8, here: Pos, tokens: &mut Vec<Token>) {
        let Mode::String {
            start,
            decoded,
            escape,
            line_continuation,
            unicode,
        } = &mut self.mode
        else {
            unreachable!("string lexer state");
        };

        if let Some(escape_state) = unicode {
            if byte.is_ascii_hexdigit() {
                let digit = char::from(byte).to_digit(16).unwrap_or(0);
                escape_state.value = escape_state.value * 16 + digit;
                escape_state.count += 1;
                if escape_state.count == 4 {
                    let ch = char::from_u32(escape_state.value).unwrap_or('\u{FFFD}');
                    let mut buffer = [0u8; 4];
                    decoded.extend_from_slice(ch.encode_utf8(&mut buffer).as_bytes());
                    *unicode = None;
                    *escape = false;
                }
                return;
            }
            *unicode = None;
            *escape = false;
        }

        if *line_continuation {
            *line_continuation = false;
            if byte == b'\n' {
                return;
            }
        }

        if *escape {
            match byte {
                b'"' => decoded.push(b'"'),
                b'\n' => {}
                b'\r' => *line_continuation = true,
                other => {
                    // DOT only guarantees `\"` unescaping. Preserve every
                    // other escape pair, including `\\` and label `\n`.
                    decoded.push(b'\\');
                    decoded.push(other);
                }
            }
            *escape = false;
            return;
        }

        match byte {
            b'\\' => *escape = true,
            b'"' => {
                let text = String::from_utf8(std::mem::take(decoded))
                    .unwrap_or_else(|error| String::from_utf8_lossy(error.as_bytes()).into_owned());
                let start = *start;
                tokens.push(Token::new(TokenKind::String, start, self.pos.offset, text));
                self.mode = Mode::Normal;
            }
            _ => decoded.push(byte),
        }
        let _ = here;
    }

    fn step_html(&mut self, byte: u8, here: Pos, tokens: &mut Vec<Token>) {
        let Mode::Html {
            start,
            raw,
            quote,
            in_tag,
            special,
            closing,
            self_closing,
            depth,
        } = &mut self.mode
        else {
            unreachable!("html lexer state");
        };
        raw.push(byte);

        if let Some(quote_byte) = quote {
            if byte == *quote_byte {
                *quote = None;
            }
            return;
        }
        if *in_tag && (byte == b'"' || byte == b'\'') {
            *quote = Some(byte);
            return;
        }
        if byte == b'<' {
            *in_tag = true;
            *special = false;
            *closing = false;
            *self_closing = false;
            return;
        }
        if !*in_tag {
            return;
        }
        if byte == b'!' {
            *special = true;
            return;
        }
        if byte == b'/' {
            let starts_closing = raw.len() >= 2 && raw[raw.len() - 2] == b'<';
            if starts_closing {
                *closing = true;
            }
            *self_closing = true;
            return;
        }
        if byte != b'>' {
            return;
        }

        if *special {
            // Comments and declarations do not contribute element nesting.
        } else if *closing {
            *depth = depth.saturating_sub(1);
        } else if !*self_closing {
            *depth += 1;
        }

        let complete = *depth == 0;
        let start = *start;
        let text = String::from_utf8(std::mem::take(raw))
            .unwrap_or_else(|error| String::from_utf8_lossy(error.as_bytes()).into_owned());
        *in_tag = false;
        *special = false;
        *closing = false;
        *self_closing = false;
        if complete {
            tokens.push(Token::new(TokenKind::Html, start, self.pos.offset, text));
            self.mode = Mode::Normal;
        }
        let _ = here;
    }
}
