use crate::error::{DotError, ErrorCode, Pos};
use crate::lexer::Lexer;
use crate::lexer::{Token, TokenKind};
use crate::model::{
    Attr, AttrTarget, AttrValue, EdgeRecord, Endpoint, Event, EventSink, Port, ScopeKind,
};

#[derive(Debug)]
enum ParseFail {
    NeedMore,
    Error(DotError),
}

impl From<DotError> for ParseFail {
    fn from(error: DotError) -> Self {
        Self::Error(error)
    }
}

type PResult<T> = Result<T, ParseFail>;

#[derive(Debug)]
struct LinkDraft {
    source: Endpoint,
    target: Endpoint,
    directed: bool,
    operator_pos: Pos,
}

#[derive(Debug)]
struct InlineBlock {
    kind: ScopeKind,
    name: Option<String>,
    pos: Pos,
    close_pos: Pos,
    units: Vec<Unit>,
}

#[derive(Debug)]
struct OperandGroup {
    endpoints: Vec<Endpoint>,
    block: Option<InlineBlock>,
}

#[derive(Debug)]
enum Unit {
    GraphHeader {
        directed: bool,
        id: Option<String>,
        pos: Pos,
    },
    ScopeOpen {
        kind: ScopeKind,
        name: Option<String>,
        pos: Pos,
    },
    ScopeClose {
        pos: Pos,
    },
    Node {
        endpoint: Endpoint,
        attrs: Vec<Attr>,
        pos: Pos,
    },
    NodeList {
        endpoints: Vec<Endpoint>,
        attrs: Vec<Attr>,
        pos: Pos,
    },
    Edge {
        links: Vec<LinkDraft>,
        attrs: Vec<Attr>,
        pos: Pos,
        blocks: Vec<InlineBlock>,
    },
    AttributeStatement {
        target: AttrTarget,
        attrs: Vec<Attr>,
        pos: Pos,
    },
    Assignment {
        key: String,
        value: AttrValue,
        pos: Pos,
    },
    Empty,
}

struct ScopeFrame {
    id: u64,
    kind: ScopeKind,
    name: Option<String>,
    start: Pos,
}

/// Incremental DOT parser driven by arbitrary byte chunks.
pub struct DotParser<S: EventSink> {
    lexer: Lexer,
    tokens: Vec<Token>,
    head: usize,
    sink: S,
    scope_stack: Vec<ScopeFrame>,
    next_scope_id: u64,
    graph_started: bool,
    graph_explicit: bool,
    graph_finished: bool,
    node_occurrences: u64,
    edge_count: u64,
    chain_count: u64,
    attr_statement_count: u64,
    assignment_count: u64,
    bytes_seen: u64,
}

impl<S: EventSink> DotParser<S> {
    pub fn new(sink: S) -> Self {
        Self {
            lexer: Lexer::new(),
            tokens: Vec::new(),
            head: 0,
            sink,
            scope_stack: vec![ScopeFrame {
                id: 0,
                kind: ScopeKind::Root,
                name: None,
                start: Pos::ZERO,
            }],
            next_scope_id: 1,
            graph_started: false,
            graph_explicit: false,
            graph_finished: false,
            node_occurrences: 0,
            edge_count: 0,
            chain_count: 0,
            attr_statement_count: 0,
            assignment_count: 0,
            bytes_seen: 0,
        }
    }

    pub fn bytes_seen(&self) -> u64 {
        self.bytes_seen
    }

    pub fn retained_token_bytes(&self) -> usize {
        self.tokens
            .iter()
            .skip(self.head)
            .map(|token| token.text.len() + std::mem::size_of::<Token>())
            .sum()
    }

    pub fn retained_state_bytes(&self) -> usize {
        let token_slots = self
            .tokens
            .capacity()
            .saturating_mul(std::mem::size_of::<Token>());
        let token_text_capacity: usize = self
            .tokens
            .iter()
            .skip(self.head)
            .map(|token| token.text.capacity())
            .sum();
        let scope_slots = self
            .scope_stack
            .capacity()
            .saturating_mul(std::mem::size_of::<ScopeFrame>());
        token_slots + token_text_capacity + scope_slots
    }

    pub fn feed(&mut self, chunk: &[u8]) -> Result<(), DotError> {
        self.bytes_seen = self.bytes_seen.saturating_add(chunk.len() as u64);
        self.lexer.feed(chunk, &mut self.tokens);
        self.process(false)
    }

    pub fn finish(mut self) -> Result<S, DotError> {
        self.lexer.finish(&mut self.tokens)?;
        self.process(true)?;

        if let Some(frame) = self.scope_stack.last() {
            if frame.id != 0 || self.graph_explicit && !self.graph_finished {
                let message = if frame.id == 0 {
                    "graph header is missing its closing `}`"
                } else {
                    "subgraph or brace block is missing its closing `}`"
                };
                return Err(DotError::new(
                    ErrorCode::UnclosedScope,
                    message,
                    frame.start,
                ));
            }
        }

        if !self.graph_started {
            self.sink.event(Event::GraphStarted {
                directed: false,
                explicit_header: false,
                id: None,
                pos: Pos::ZERO,
            });
            self.graph_started = true;
        }
        if !self.graph_finished {
            self.sink.event(Event::GraphFinished {
                pos: self.lexer.position(),
            });
            self.graph_finished = true;
        }
        Ok(self.sink)
    }

    fn process(&mut self, eof: bool) -> Result<(), DotError> {
        let eof_pos = self.lexer.position();
        loop {
            if self.head >= self.tokens.len() {
                break;
            }
            if self.head > 8192 {
                self.tokens.drain(..self.head);
                self.head = 0;
            }

            let tokens = &self.tokens[self.head..];
            let mut cursor = 0;
            let unit = match parse_unit(tokens, &mut cursor, eof, eof_pos) {
                Ok(unit) => unit,
                Err(ParseFail::NeedMore) => break,
                Err(ParseFail::Error(error)) => return Err(error),
            };
            self.head += cursor;
            self.apply(unit)?;
        }
        if self.head >= self.tokens.len() {
            self.tokens.clear();
            self.head = 0;
        }
        Ok(())
    }

    fn scope_path(&self) -> Vec<u64> {
        self.scope_stack.iter().map(|frame| frame.id).collect()
    }

    fn ensure_implicit_graph(&mut self, pos: Pos) {
        if !self.graph_started {
            self.sink.event(Event::GraphStarted {
                directed: false,
                explicit_header: false,
                id: None,
                pos,
            });
            self.graph_started = true;
        }
    }

    fn apply_inline_block(&mut self, block: InlineBlock) -> Result<(), DotError> {
        self.ensure_implicit_graph(block.pos);
        let parent = self.scope_stack.last().map(|frame| frame.id).unwrap_or(0);
        let scope_id = self.next_scope_id;
        self.next_scope_id += 1;
        self.sink.event(Event::ScopeOpened {
            scope_id,
            parent,
            kind: block.kind,
            name: block.name.clone(),
            pos: block.pos,
        });
        self.scope_stack.push(ScopeFrame {
            id: scope_id,
            kind: block.kind,
            name: block.name,
            start: block.pos,
        });
        for unit in block.units {
            self.apply(unit)?;
        }
        self.sink.event(Event::ScopeClosed {
            scope_id,
            pos: block.close_pos,
        });
        let closed = self.scope_stack.pop();
        debug_assert_eq!(closed.map(|frame| frame.id), Some(scope_id));
        Ok(())
    }

    fn apply(&mut self, unit: Unit) -> Result<(), DotError> {
        match unit {
            Unit::GraphHeader { directed, id, pos } => {
                self.sink.event(Event::GraphStarted {
                    directed,
                    explicit_header: true,
                    id: id.clone(),
                    pos,
                });
                self.graph_started = true;
                self.graph_explicit = true;
                if let Some(root) = self.scope_stack.first_mut() {
                    root.kind = ScopeKind::Root;
                    root.name = id;
                    root.start = pos;
                }
            }
            Unit::ScopeOpen { kind, name, pos } => {
                self.ensure_implicit_graph(pos);
                let parent = self.scope_stack.last().map(|frame| frame.id).unwrap_or(0);
                let id = self.next_scope_id;
                self.next_scope_id += 1;
                self.sink.event(Event::ScopeOpened {
                    scope_id: id,
                    parent,
                    kind,
                    name: name.clone(),
                    pos,
                });
                self.scope_stack.push(ScopeFrame {
                    id,
                    kind,
                    name,
                    start: pos,
                });
            }
            Unit::ScopeClose { pos } => {
                let Some(frame) = self.scope_stack.pop() else {
                    return Err(DotError::new(
                        ErrorCode::UnexpectedToken,
                        "unexpected closing brace",
                        pos,
                    ));
                };
                if frame.id == 0 && !self.graph_explicit {
                    return Err(DotError::new(
                        ErrorCode::UnexpectedToken,
                        "closing brace does not match an opening graph header",
                        pos,
                    ));
                }
                self.sink.event(Event::ScopeClosed {
                    scope_id: frame.id,
                    pos,
                });
                if frame.id == 0 {
                    self.graph_finished = true;
                    self.sink.event(Event::GraphFinished { pos });
                }
            }
            Unit::Node {
                endpoint,
                attrs,
                pos,
            } => {
                self.ensure_implicit_graph(pos);
                self.node_occurrences += 1;
                let record = crate::model::NodeRecord {
                    occurrence: self.node_occurrences,
                    scope_path: self.scope_path(),
                    endpoint,
                    attrs,
                    pos,
                };
                self.sink.event(Event::NodeDefined(record));
            }
            Unit::NodeList {
                endpoints,
                mut attrs,
                pos,
            } => {
                self.ensure_implicit_graph(pos);
                let endpoint_count = endpoints.len();
                for (index, endpoint) in endpoints.into_iter().enumerate() {
                    self.node_occurrences += 1;
                    let record = crate::model::NodeRecord {
                        occurrence: self.node_occurrences,
                        scope_path: self.scope_path(),
                        endpoint,
                        attrs: if index + 1 == endpoint_count {
                            std::mem::take(&mut attrs)
                        } else {
                            attrs.clone()
                        },
                        pos,
                    };
                    self.sink.event(Event::NodeDefined(record));
                }
            }
            Unit::Edge {
                links,
                mut attrs,
                pos,
                blocks,
            } => {
                self.ensure_implicit_graph(pos);
                for block in blocks {
                    self.apply_inline_block(block)?;
                }
                self.chain_count += 1;
                let chain = self.chain_count;
                let chain_len = links.len() as u32;
                let link_count = links.len();
                for (link_index, link) in links.into_iter().enumerate() {
                    self.edge_count += 1;
                    let record_attrs = if link_index + 1 == link_count {
                        std::mem::take(&mut attrs)
                    } else {
                        attrs.clone()
                    };
                    let record = EdgeRecord {
                        index: self.edge_count,
                        chain,
                        link: link_index as u32,
                        chain_len,
                        directed: link.directed,
                        scope_path: self.scope_path(),
                        source: link.source,
                        target: link.target,
                        attrs: record_attrs,
                        pos,
                        operator_pos: link.operator_pos,
                    };
                    self.sink.event(Event::EdgeCreated(record));
                }
            }
            Unit::AttributeStatement { target, attrs, pos } => {
                self.ensure_implicit_graph(pos);
                self.attr_statement_count += 1;
                self.sink.event(Event::AttributeStatement(
                    crate::model::AttrStatementRecord {
                        index: self.attr_statement_count,
                        scope_path: self.scope_path(),
                        target,
                        attrs,
                        pos,
                    },
                ));
            }
            Unit::Assignment { key, value, pos } => {
                self.ensure_implicit_graph(pos);
                self.assignment_count += 1;
                self.sink
                    .event(Event::Assignment(crate::model::AssignmentRecord {
                        index: self.assignment_count,
                        scope_path: self.scope_path(),
                        key,
                        value,
                        pos,
                    }));
            }
            Unit::Empty => {}
        }
        Ok(())
    }
}

fn keyword_matches(token: &Token, keyword: &str) -> bool {
    token.kind == TokenKind::Ident && token.text.eq_ignore_ascii_case(keyword)
}

fn is_compass(word: &str) -> bool {
    matches!(
        word.to_ascii_lowercase().as_str(),
        "n" | "ne" | "e" | "se" | "s" | "sw" | "w" | "nw" | "c" | "_"
    )
}

fn need_token(tokens: &[Token], cursor: usize, eof: bool, eof_pos: Pos) -> PResult<&Token> {
    match tokens.get(cursor) {
        Some(token) => Ok(token),
        None => {
            if eof {
                Err(ParseFail::Error(DotError::new(
                    ErrorCode::UnexpectedEof,
                    "incomplete DOT declaration",
                    eof_pos,
                )))
            } else {
                Err(ParseFail::NeedMore)
            }
        }
    }
}

fn parse_unit(tokens: &[Token], cursor: &mut usize, eof: bool, eof_pos: Pos) -> PResult<Unit> {
    let first = need_token(tokens, *cursor, eof, eof_pos)?;

    if first.kind == TokenKind::RBrace {
        *cursor += 1;
        return Ok(Unit::ScopeClose { pos: first.start });
    }
    if first.kind == TokenKind::Semicolon {
        *cursor += 1;
        return Ok(Unit::Empty);
    }
    if first.kind == TokenKind::LBrace {
        *cursor += 1;
        return Ok(Unit::ScopeOpen {
            kind: ScopeKind::Anonymous,
            name: None,
            pos: first.start,
        });
    }

    if matches!(first.kind, TokenKind::Ident)
        && ["strict", "graph", "digraph", "subgraph", "cluster"]
            .iter()
            .any(|keyword| keyword_matches(first, keyword))
    {
        if let Some(unit) = try_parse_header_like(tokens, cursor, eof, eof_pos)? {
            return Ok(unit);
        }
    }

    parse_statement(tokens, cursor, eof, eof_pos)
}

fn try_parse_header_like(
    tokens: &[Token],
    cursor: &mut usize,
    eof: bool,
    _eof_pos: Pos,
) -> PResult<Option<Unit>> {
    let start_cursor = *cursor;
    let first = &tokens[start_cursor];
    let mut pos = start_cursor;
    let mut directed = false;
    let mut kind: Option<ScopeKind> = None;

    if keyword_matches(first, "strict") {
        pos += 1;
        let Some(next) = tokens.get(pos) else {
            return Ok(None);
        };
        if keyword_matches(next, "graph") || keyword_matches(next, "digraph") {
            directed = keyword_matches(next, "digraph");
            pos += 1;
        } else {
            *cursor = start_cursor;
            return Ok(None);
        }
    } else if keyword_matches(first, "graph") || keyword_matches(first, "digraph") {
        directed = keyword_matches(first, "digraph");
        pos += 1;
    } else if keyword_matches(first, "subgraph") {
        kind = Some(ScopeKind::Subgraph);
        pos += 1;
    } else if keyword_matches(first, "cluster") {
        kind = Some(ScopeKind::Cluster);
        pos += 1;
    } else {
        return Ok(None);
    }

    let Some(next) = tokens.get(pos) else {
        return if eof {
            Err(ParseFail::Error(DotError::new(
                ErrorCode::InvalidGraphHeader,
                "graph or subgraph header is incomplete",
                first.start,
            )))
        } else {
            Err(ParseFail::NeedMore)
        };
    };

    // `graph [ ... ]` is an attribute statement, not a graph header.
    if next.kind == TokenKind::LBracket && kind.is_none() {
        *cursor = start_cursor;
        return Ok(None);
    }

    let mut name = None;
    let mut brace_index = pos;
    if next.is_ident_like() {
        name = Some(next.text.clone());
        brace_index += 1;
        let Some(after_name) = tokens.get(brace_index) else {
            return if eof {
                Err(ParseFail::Error(DotError::new(
                    ErrorCode::InvalidGraphHeader,
                    "missing opening brace after graph identifier",
                    next.start,
                )))
            } else {
                Err(ParseFail::NeedMore)
            };
        };
        if after_name.kind != TokenKind::LBrace {
            // Let ordinary statement parsing handle keywords used as IDs or
            // attribute targets in unusual but stream-compatible inputs.
            *cursor = start_cursor;
            return Ok(None);
        }
    } else if next.kind != TokenKind::LBrace {
        *cursor = start_cursor;
        return Ok(None);
    }

    let brace = &tokens[brace_index];
    if brace.kind != TokenKind::LBrace {
        return Err(ParseFail::Error(DotError::new(
            ErrorCode::InvalidGraphHeader,
            "expected `{` to open graph or subgraph",
            brace.start,
        )));
    }

    *cursor = brace_index + 1;
    if let Some(scope_kind) = kind {
        Ok(Some(Unit::ScopeOpen {
            kind: scope_kind,
            name,
            pos: first.start,
        }))
    } else {
        Ok(Some(Unit::GraphHeader {
            directed,
            id: name,
            pos: first.start,
        }))
    }
}

fn parse_statement(tokens: &[Token], cursor: &mut usize, eof: bool, eof_pos: Pos) -> PResult<Unit> {
    let first = need_token(tokens, *cursor, eof, eof_pos)?;

    if matches!(first.kind, TokenKind::Ident)
        && ["graph", "node", "edge"]
            .iter()
            .any(|k| keyword_matches(first, k))
    {
        if let Some(second) = tokens.get(*cursor + 1) {
            if second.kind == TokenKind::LBracket {
                return parse_attribute_statement(tokens, cursor, eof, eof_pos);
            }
        } else if !eof {
            return Err(ParseFail::NeedMore);
        }
    }

    let initial_group = parse_operand_group(tokens, cursor, eof, eof_pos)?;
    let statement_pos = initial_group
        .endpoints
        .first()
        .map(|endpoint| endpoint.pos)
        .or_else(|| initial_group.block.as_ref().map(|block| block.pos))
        .unwrap_or(eof_pos);
    let mut initial_endpoints = initial_group.endpoints;
    let mut blocks = Vec::new();
    if let Some(block) = initial_group.block {
        blocks.push(block);
    }
    let mut previous = initial_endpoints.clone();
    let mut links = Vec::new();
    let mut attrs = Vec::new();

    loop {
        let Some(token) = tokens.get(*cursor) else {
            if !eof {
                return Err(ParseFail::NeedMore);
            }
            break;
        };
        match token.kind {
            TokenKind::EdgeDirected | TokenKind::EdgeUndirected => {
                let operator_kind = token.kind;
                let operator_pos = token.start;
                *cursor += 1;
                let group = parse_operand_group(tokens, cursor, eof, eof_pos)?;
                if let Some(block) = group.block {
                    blocks.push(block);
                }
                for source in &previous {
                    for target in &group.endpoints {
                        links.push(LinkDraft {
                            source: source.clone(),
                            target: target.clone(),
                            directed: operator_kind == TokenKind::EdgeDirected,
                            operator_pos,
                        });
                    }
                }
                previous = group.endpoints;
            }
            TokenKind::LBracket => {
                attrs.extend(parse_attribute_lists(tokens, cursor, eof, eof_pos)?);
            }
            TokenKind::Eq => {
                *cursor += 1;
                let value = parse_attr_value(tokens, cursor, eof, eof_pos)?;
                consume_optional_semicolon(tokens, cursor);
                return Ok(Unit::Assignment {
                    key: initial_endpoints
                        .first()
                        .map(|endpoint| endpoint.id.clone())
                        .unwrap_or_default(),
                    value,
                    pos: statement_pos,
                });
            }
            TokenKind::Semicolon => {
                *cursor += 1;
                break;
            }
            _ => break,
        }
    }

    consume_optional_semicolon(tokens, cursor);

    if links.is_empty() {
        if initial_endpoints.len() == 1 && blocks.is_empty() {
            Ok(Unit::Node {
                endpoint: initial_endpoints.pop().expect("one endpoint"),
                attrs,
                pos: statement_pos,
            })
        } else {
            Ok(Unit::NodeList {
                endpoints: initial_endpoints,
                attrs,
                pos: statement_pos,
            })
        }
    } else {
        Ok(Unit::Edge {
            links,
            attrs,
            pos: statement_pos,
            blocks,
        })
    }
}

fn parse_operand_group(
    tokens: &[Token],
    cursor: &mut usize,
    eof: bool,
    eof_pos: Pos,
) -> PResult<OperandGroup> {
    let first = need_token(tokens, *cursor, eof, eof_pos)?;
    if first.kind == TokenKind::LBrace
        || matches!(first.kind, TokenKind::Ident)
            && ["subgraph", "cluster"]
                .iter()
                .any(|keyword| keyword_matches(first, keyword))
    {
        return parse_inline_block(tokens, cursor, eof, eof_pos);
    }

    let mut endpoints = vec![parse_endpoint(tokens, cursor, eof, eof_pos)?];
    while matches!(
        tokens.get(*cursor).map(|token| token.kind),
        Some(TokenKind::Comma)
    ) {
        *cursor += 1;
        endpoints.push(parse_endpoint(tokens, cursor, eof, eof_pos)?);
    }
    Ok(OperandGroup {
        endpoints,
        block: None,
    })
}

fn find_matching_brace(tokens: &[Token], open_index: usize) -> Option<usize> {
    let mut depth = 0usize;
    for (index, token) in tokens.iter().enumerate().skip(open_index) {
        match token.kind {
            TokenKind::LBrace => depth += 1,
            TokenKind::RBrace => {
                depth = depth.saturating_sub(1);
                if depth == 0 {
                    return Some(index);
                }
            }
            _ => {}
        }
    }
    None
}

fn parse_block_units(inner: &[Token], eof_pos: Pos) -> PResult<Vec<Unit>> {
    let mut units = Vec::new();
    let mut cursor = 0usize;
    while cursor < inner.len() {
        let unit = parse_unit(inner, &mut cursor, true, eof_pos)?;
        units.push(unit);
    }
    Ok(units)
}

fn collect_block_nodes(units: &[Unit]) -> Vec<Endpoint> {
    let mut nodes = Vec::new();
    for unit in units {
        match unit {
            Unit::Node { endpoint, .. } => nodes.push(endpoint.clone()),
            Unit::NodeList { endpoints, .. } => nodes.extend(endpoints.iter().cloned()),
            Unit::Edge { links, .. } => {
                for link in links {
                    nodes.push(link.source.clone());
                    nodes.push(link.target.clone());
                }
            }
            _ => {}
        }
    }
    nodes
}

fn parse_inline_block(
    tokens: &[Token],
    cursor: &mut usize,
    eof: bool,
    eof_pos: Pos,
) -> PResult<OperandGroup> {
    let start_cursor = *cursor;
    let first = &tokens[start_cursor];
    let mut header_index = start_cursor;
    let mut kind = ScopeKind::Anonymous;
    let mut name = None;

    if first.kind == TokenKind::Ident {
        if keyword_matches(first, "subgraph") {
            kind = ScopeKind::Subgraph;
        } else if keyword_matches(first, "cluster") {
            kind = ScopeKind::Cluster;
        }
        header_index += 1;
        if let Some(next) = tokens.get(header_index) {
            if next.is_ident_like() {
                name = Some(next.text.clone());
                header_index += 1;
            }
        } else if !eof {
            return Err(ParseFail::NeedMore);
        }
    }

    let Some(open_token) = tokens.get(header_index) else {
        return if eof {
            Err(ParseFail::Error(DotError::new(
                ErrorCode::UnclosedScope,
                "inline subgraph is missing its opening `{`",
                eof_pos,
            )))
        } else {
            Err(ParseFail::NeedMore)
        };
    };
    if open_token.kind != TokenKind::LBrace {
        return Err(ParseFail::Error(DotError::new(
            ErrorCode::UnexpectedToken,
            "expected `{` for inline subgraph",
            open_token.start,
        )));
    }
    let open_index = header_index;
    let open_pos = open_token.start;
    let Some(close_index) = find_matching_brace(tokens, open_index) else {
        return if eof {
            Err(ParseFail::Error(DotError::new(
                ErrorCode::UnclosedScope,
                "inline subgraph is missing its closing `}`",
                open_pos,
            )))
        } else {
            Err(ParseFail::NeedMore)
        };
    };
    let close_pos = tokens[close_index].start;
    let inner: Vec<Token> = tokens[open_index + 1..close_index].to_vec();
    let units = parse_block_units(&inner, eof_pos)?;
    let nodes = collect_block_nodes(&units);
    *cursor = close_index + 1;

    Ok(OperandGroup {
        endpoints: nodes,
        block: Some(InlineBlock {
            kind,
            name,
            pos: first.start,
            close_pos,
            units,
        }),
    })
}

fn consume_optional_semicolon(tokens: &[Token], cursor: &mut usize) {
    if let Some(token) = tokens.get(*cursor) {
        if token.kind == TokenKind::Semicolon {
            *cursor += 1;
        }
    }
}

fn parse_endpoint(
    tokens: &[Token],
    cursor: &mut usize,
    eof: bool,
    eof_pos: Pos,
) -> PResult<Endpoint> {
    let id_token = need_token(tokens, *cursor, eof, eof_pos)?;
    if !id_token.is_ident_like() {
        return Err(ParseFail::Error(DotError::new(
            ErrorCode::ExpectedToken,
            "expected node identifier",
            id_token.start,
        )));
    }
    let id = id_token.text.clone();
    let id_quoted = id_token.kind == TokenKind::String;
    let pos = id_token.start;
    *cursor += 1;

    let mut port_name = None;
    let mut name_quoted = false;
    let mut compass = None;
    let mut port_pos = None;
    let mut component = 0;

    while let Some(colon) = tokens.get(*cursor) {
        if colon.kind != TokenKind::Colon {
            break;
        }
        let colon_pos = colon.start;
        *cursor += 1;
        let part = need_token(tokens, *cursor, eof, eof_pos)?;
        if !part.is_ident_like() {
            return Err(ParseFail::Error(DotError::new(
                ErrorCode::InvalidPort,
                "expected port name, quoted port, or compass point after `:`",
                part.start,
            )));
        }
        if port_pos.is_none() {
            port_pos = Some(colon_pos);
        }
        let text = part.text.clone();
        let quoted = part.kind == TokenKind::String;
        if component == 0 && !quoted && is_compass(&text) {
            compass = Some(text.to_ascii_lowercase());
        } else if component == 0 {
            port_name = Some(text);
            name_quoted = quoted;
        } else if component == 1 && !quoted && is_compass(&text) {
            compass = Some(text.to_ascii_lowercase());
        } else {
            return Err(ParseFail::Error(DotError::new(
                ErrorCode::InvalidPort,
                "port may contain at most a name and one compass point",
                part.start,
            )));
        }
        *cursor += 1;
        component += 1;
    }

    let port = if port_pos.is_some() || compass.is_some() {
        Some(Port {
            name: port_name,
            name_quoted,
            compass,
            pos: port_pos.unwrap_or(pos),
        })
    } else {
        None
    };

    Ok(Endpoint {
        id,
        id_quoted,
        port,
        pos,
    })
}

fn parse_attribute_lists(
    tokens: &[Token],
    cursor: &mut usize,
    eof: bool,
    eof_pos: Pos,
) -> PResult<Vec<Attr>> {
    let mut attributes = Vec::new();
    while matches!(
        tokens.get(*cursor).map(|t| t.kind),
        Some(TokenKind::LBracket)
    ) {
        *cursor += 1;
        loop {
            let Some(token) = tokens.get(*cursor) else {
                if eof {
                    return Err(ParseFail::Error(DotError::new(
                        ErrorCode::InvalidAttribute,
                        "attribute list is missing its closing `]`",
                        eof_pos,
                    )));
                }
                return Err(ParseFail::NeedMore);
            };
            if token.kind == TokenKind::RBracket {
                *cursor += 1;
                break;
            }

            let key_text = token.text.clone();
            let key_pos = token.start;
            if !matches!(token.kind, TokenKind::Ident | TokenKind::String) {
                return Err(ParseFail::Error(DotError::new(
                    ErrorCode::InvalidAttribute,
                    "expected attribute name",
                    key_pos,
                )));
            }
            *cursor += 1;
            let eq = need_token(tokens, *cursor, eof, eof_pos)?;
            if eq.kind != TokenKind::Eq {
                return Err(ParseFail::Error(DotError::new(
                    ErrorCode::InvalidAttribute,
                    "expected `=` after attribute name",
                    eq.start,
                )));
            }
            *cursor += 1;
            let value = parse_attr_value(tokens, cursor, eof, eof_pos)?;
            attributes.push(Attr {
                key: key_text,
                value,
                key_pos,
                value_pos: tokens
                    .get(*cursor - 1)
                    .map(|token| token.start)
                    .unwrap_or(key_pos),
            });

            match tokens.get(*cursor).map(|token| &token.kind) {
                Some(TokenKind::Comma) => {
                    *cursor += 1;
                }
                Some(TokenKind::RBracket) => {
                    *cursor += 1;
                    break;
                }
                Some(TokenKind::Ident | TokenKind::String) => {
                    // DOT accepts whitespace-separated attribute pairs.
                }
                Some(TokenKind::Semicolon) => {
                    return Err(ParseFail::Error(DotError::new(
                        ErrorCode::InvalidAttribute,
                        "attribute list is missing its closing `]`",
                        tokens[*cursor].start,
                    )));
                }
                Some(kind) => {
                    return Err(ParseFail::Error(DotError::new(
                        ErrorCode::InvalidAttribute,
                        format!("unexpected token kind {kind:?} in attribute list"),
                        tokens[*cursor].start,
                    )));
                }
                None => {
                    if eof {
                        return Err(ParseFail::Error(DotError::new(
                            ErrorCode::InvalidAttribute,
                            "attribute list is missing its closing `]`",
                            eof_pos,
                        )));
                    }
                    return Err(ParseFail::NeedMore);
                }
            }
        }
    }
    Ok(attributes)
}

fn parse_attr_value(
    tokens: &[Token],
    cursor: &mut usize,
    eof: bool,
    eof_pos: Pos,
) -> PResult<AttrValue> {
    let mut combined: Option<AttrValue> = None;
    loop {
        let token = need_token(tokens, *cursor, eof, eof_pos)?;
        let value = match token.kind {
            TokenKind::String => {
                *cursor += 1;
                AttrValue::quoted(token.text.clone())
            }
            TokenKind::Html => {
                *cursor += 1;
                AttrValue::html(token.text.clone())
            }
            TokenKind::Ident => {
                *cursor += 1;
                AttrValue::bare(token.text.clone())
            }
            TokenKind::Punct(b'-') => {
                *cursor += 1;
                let number = need_token(tokens, *cursor, eof, eof_pos)?;
                if number.kind != TokenKind::Ident {
                    return Err(ParseFail::Error(DotError::new(
                        ErrorCode::InvalidAttribute,
                        "expected numeric value after `-`",
                        number.start,
                    )));
                }
                *cursor += 1;
                AttrValue::bare(format!("-{}", number.text))
            }
            _ => {
                return Err(ParseFail::Error(DotError::new(
                    ErrorCode::InvalidAttribute,
                    format!("invalid attribute value `{}`", token.text),
                    token.start,
                )))
            }
        };

        combined = Some(match combined {
            Some(previous) => AttrValue {
                kind: previous.kind,
                text: format!("{}{}", previous.text, value.text),
            },
            None => value,
        });

        if matches!(
            tokens.get(*cursor).map(|t| t.kind),
            Some(TokenKind::Punct(b'+'))
        ) {
            *cursor += 1;
            continue;
        }
        break;
    }
    Ok(combined.expect("attribute value"))
}

fn parse_attribute_statement(
    tokens: &[Token],
    cursor: &mut usize,
    eof: bool,
    eof_pos: Pos,
) -> PResult<Unit> {
    let target_token = need_token(tokens, *cursor, eof, eof_pos)?;
    let target = match target_token.text.to_ascii_lowercase().as_str() {
        "graph" => AttrTarget::Graph,
        "node" => AttrTarget::Node,
        "edge" => AttrTarget::Edge,
        _ => unreachable!("checked before calling"),
    };
    let pos = target_token.start;
    *cursor += 1;
    let attrs = parse_attribute_lists(tokens, cursor, eof, eof_pos)?;
    let mut terminated = false;
    if matches!(tokens.get(*cursor), Some(token) if token.kind == TokenKind::Semicolon) {
        *cursor += 1;
        terminated = true;
    }
    if !eof && *cursor == tokens.len() && !terminated {
        return Err(ParseFail::NeedMore);
    }
    Ok(Unit::AttributeStatement { target, attrs, pos })
}
