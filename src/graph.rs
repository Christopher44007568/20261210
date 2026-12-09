use crate::error::DotError;
use crate::model::{
    AssignmentRecord, AttrStatementRecord, EdgeRecord, Event, EventSink, NodeRecord, ScopeRecord,
};
use crate::parser::DotParser;

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Graph {
    pub directed: bool,
    pub explicit_header: bool,
    pub graph_id: Option<String>,
    pub scopes: Vec<ScopeRecord>,
    pub nodes: Vec<NodeRecord>,
    pub edges: Vec<EdgeRecord>,
    pub attribute_statements: Vec<AttrStatementRecord>,
    pub assignments: Vec<AssignmentRecord>,
}

impl Graph {
    pub fn node_count(&self) -> usize {
        self.nodes.len()
    }

    pub fn edge_count(&self) -> usize {
        self.edges.len()
    }

    pub fn scope_count(&self) -> usize {
        self.scopes.len()
    }
}

#[derive(Debug, Default)]
pub struct GraphCollector {
    pub graph: Graph,
}

impl EventSink for GraphCollector {
    fn event(&mut self, event: Event) {
        match event {
            Event::GraphStarted {
                directed,
                explicit_header,
                id,
                ..
            } => {
                self.graph.directed = directed;
                self.graph.explicit_header = explicit_header;
                self.graph.graph_id = id;
            }
            Event::ScopeOpened {
                scope_id,
                parent,
                kind,
                name,
                pos,
            } => self.graph.scopes.push(ScopeRecord {
                id: scope_id,
                parent: Some(parent),
                kind,
                name,
                start: pos,
                end: None,
            }),
            Event::ScopeClosed { scope_id, pos } => {
                if let Some(scope) = self.graph.scopes.iter_mut().find(|s| s.id == scope_id) {
                    scope.end = Some(pos);
                }
            }
            Event::NodeDefined(record) => self.graph.nodes.push(record),
            Event::EdgeCreated(record) => self.graph.edges.push(record),
            Event::AttributeStatement(record) => self.graph.attribute_statements.push(record),
            Event::Assignment(record) => self.graph.assignments.push(record),
            Event::GraphFinished { .. } => {}
        }
    }
}

pub fn parse_bytes(input: &[u8]) -> Result<Graph, DotError> {
    let parser = DotParser::new(GraphCollector::default());
    let mut parser = parser;
    parser.feed(input)?;
    Ok(parser.finish()?.graph)
}

pub fn parse_chunks(chunks: &[&[u8]]) -> Result<Graph, DotError> {
    let mut parser = DotParser::new(GraphCollector::default());
    for chunk in chunks {
        parser.feed(chunk)?;
    }
    Ok(parser.finish()?.graph)
}

pub fn parse_event_trace(input: &[u8]) -> Result<Vec<Event>, DotError> {
    let mut parser = DotParser::new(crate::model::VecSink(Vec::new()));
    parser.feed(input)?;
    Ok(parser.finish()?.0)
}

pub fn parse_event_chunks(chunks: &[&[u8]]) -> Result<Vec<Event>, DotError> {
    let mut parser = DotParser::new(crate::model::VecSink(Vec::new()));
    for chunk in chunks {
        parser.feed(chunk)?;
    }
    Ok(parser.finish()?.0)
}

/// Split `input` into `chunk_count` nearly equal consecutive byte chunks.
pub fn equal_chunks(input: &[u8], chunk_count: usize) -> Vec<Vec<u8>> {
    if chunk_count == 0 {
        return vec![input.to_vec()];
    }
    let mut chunks = Vec::with_capacity(chunk_count);
    let base = input.len() / chunk_count;
    let remainder = input.len() % chunk_count;
    let mut start = 0;
    for index in 0..chunk_count {
        let size = base + usize::from(index < remainder);
        let end = start + size;
        chunks.push(input[start..end].to_vec());
        start = end;
    }
    chunks
}

/// Every possible one-byte-boundary split, represented as two chunks.
pub fn all_binary_splits(input: &[u8]) -> impl Iterator<Item = Vec<Vec<u8>>> + '_ {
    (1..input.len()).map(|split| vec![input[..split].to_vec(), input[split..].to_vec()])
}
