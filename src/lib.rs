pub mod bench;
pub mod error;
pub mod graph;
pub mod json;
pub mod lexer;
pub mod model;
pub mod parser;

pub use error::{DotError, ErrorCode, Pos};
pub use graph::{
    parse_bytes, parse_chunks, parse_event_chunks, parse_event_trace, Graph, GraphCollector,
};
pub use lexer::{Lexer, Token, TokenKind};
pub use model::{CountSink, Event, EventSink, VecSink};
pub use parser::DotParser;
