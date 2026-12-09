use crate::error::Pos;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ScopeKind {
    Root,
    Subgraph,
    Cluster,
    Anonymous,
}

impl ScopeKind {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Root => "root",
            Self::Subgraph => "subgraph",
            Self::Cluster => "cluster",
            Self::Anonymous => "anonymous",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ValueKind {
    Bare,
    Quoted,
    Html,
}

impl ValueKind {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Bare => "bare",
            Self::Quoted => "quoted",
            Self::Html => "html",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AttrValue {
    pub kind: ValueKind,
    pub text: String,
}

impl AttrValue {
    pub fn bare(text: impl Into<String>) -> Self {
        Self {
            kind: ValueKind::Bare,
            text: text.into(),
        }
    }

    pub fn quoted(text: impl Into<String>) -> Self {
        Self {
            kind: ValueKind::Quoted,
            text: text.into(),
        }
    }

    pub fn html(text: impl Into<String>) -> Self {
        Self {
            kind: ValueKind::Html,
            text: text.into(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Attr {
    pub key: String,
    pub value: AttrValue,
    pub key_pos: Pos,
    pub value_pos: Pos,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Port {
    /// Port name. A bare compass word such as `e` is kept in `compass`;
    /// a quoted `"e"` remains an explicit port name.
    pub name: Option<String>,
    pub name_quoted: bool,
    pub compass: Option<String>,
    pub pos: Pos,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Endpoint {
    pub id: String,
    pub id_quoted: bool,
    pub port: Option<Port>,
    pub pos: Pos,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AttrTarget {
    Graph,
    Node,
    Edge,
}

impl AttrTarget {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Graph => "graph",
            Self::Node => "node",
            Self::Edge => "edge",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NodeRecord {
    /// Monotonic occurrence number, including repeated definitions.
    pub occurrence: u64,
    pub scope_path: Vec<u64>,
    pub endpoint: Endpoint,
    pub attrs: Vec<Attr>,
    pub pos: Pos,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EdgeRecord {
    /// Monotonic edge number. Each adjacent pair in a chain gets one record.
    pub index: u64,
    /// Number of the edge chain statement; all links share it.
    pub chain: u64,
    /// Zero-based link position inside the chain.
    pub link: u32,
    pub chain_len: u32,
    pub directed: bool,
    pub scope_path: Vec<u64>,
    pub source: Endpoint,
    pub target: Endpoint,
    pub attrs: Vec<Attr>,
    pub pos: Pos,
    pub operator_pos: Pos,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AttrStatementRecord {
    pub index: u64,
    pub scope_path: Vec<u64>,
    pub target: AttrTarget,
    pub attrs: Vec<Attr>,
    pub pos: Pos,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AssignmentRecord {
    pub index: u64,
    pub scope_path: Vec<u64>,
    pub key: String,
    pub value: AttrValue,
    pub pos: Pos,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ScopeRecord {
    pub id: u64,
    pub parent: Option<u64>,
    pub kind: ScopeKind,
    pub name: Option<String>,
    pub start: Pos,
    pub end: Option<Pos>,
}

/// The canonical event trace emitted by the incremental parser.
///
/// Events are published only after a complete parser unit is available.
/// Chunk boundaries never change event order, offsets, or field values.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Event {
    GraphStarted {
        directed: bool,
        explicit_header: bool,
        id: Option<String>,
        pos: Pos,
    },
    ScopeOpened {
        scope_id: u64,
        parent: u64,
        kind: ScopeKind,
        name: Option<String>,
        pos: Pos,
    },
    ScopeClosed {
        scope_id: u64,
        pos: Pos,
    },
    NodeDefined(NodeRecord),
    EdgeCreated(EdgeRecord),
    AttributeStatement(AttrStatementRecord),
    Assignment(AssignmentRecord),
    GraphFinished {
        pos: Pos,
    },
}

pub trait EventSink {
    fn event(&mut self, event: Event);
}

#[derive(Debug, Default, Clone)]
pub struct VecSink(pub Vec<Event>);

impl EventSink for VecSink {
    fn event(&mut self, event: Event) {
        self.0.push(event);
    }
}

#[derive(Debug, Default, Clone)]
pub struct CountSink {
    pub events: u64,
    pub nodes: u64,
    pub edges: u64,
    pub attribute_statements: u64,
    pub assignments: u64,
    pub scopes_opened: u64,
    pub bytes_seen: u64,
}

impl EventSink for CountSink {
    fn event(&mut self, event: Event) {
        self.events += 1;
        match event {
            Event::NodeDefined(_) => self.nodes += 1,
            Event::EdgeCreated(_) => self.edges += 1,
            Event::AttributeStatement(_) => self.attribute_statements += 1,
            Event::Assignment(_) => self.assignments += 1,
            Event::ScopeOpened { .. } => self.scopes_opened += 1,
            _ => {}
        }
    }
}
