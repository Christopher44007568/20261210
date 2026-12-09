use crate::error::Pos;
use crate::graph::Graph;
use crate::model::{
    AssignmentRecord, Attr, AttrStatementRecord, AttrTarget, AttrValue, EdgeRecord, Endpoint,
    Event, NodeRecord, Port, ScopeKind,
};

pub fn json_string(value: &str) -> String {
    let mut out = String::with_capacity(value.len() + 2);
    out.push('"');
    for ch in value.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0C}' => out.push_str("\\f"),
            ch if (ch as u32) < 0x20 => {
                out.push_str(&format!("\\u{:04x}", ch as u32));
            }
            ch => out.push(ch),
        }
    }
    out.push('"');
    out
}

fn pos_json(pos: Pos) -> String {
    format!(
        "{{\"offset\":{},\"line\":{},\"column\":{}}}",
        pos.offset, pos.line, pos.column
    )
}

fn optional_string(value: &Option<String>) -> String {
    match value {
        Some(text) => json_string(text),
        None => "null".to_string(),
    }
}

fn scope_path_json(path: &[u64]) -> String {
    let items: Vec<String> = path.iter().map(|id| id.to_string()).collect();
    format!("[{}]", items.join(","))
}

fn value_json(value: &AttrValue) -> String {
    format!(
        "{{\"kind\":{},\"text\":{}}}",
        json_string(value.kind.as_str()),
        json_string(&value.text)
    )
}

fn attr_json(attr: &Attr) -> String {
    format!(
        "{{\"key\":{},\"value\":{},\"key_pos\":{},\"value_pos\":{}}}",
        json_string(&attr.key),
        value_json(&attr.value),
        pos_json(attr.key_pos),
        pos_json(attr.value_pos)
    )
}

fn attrs_json(attrs: &[Attr]) -> String {
    let items: Vec<String> = attrs.iter().map(attr_json).collect();
    format!("[{}]", items.join(","))
}

fn port_json(port: &Port) -> String {
    format!(
        "{{\"name\":{},\"name_quoted\":{},\"compass\":{},\"pos\":{}}}",
        optional_string(&port.name),
        port.name_quoted,
        optional_string(&port.compass),
        pos_json(port.pos)
    )
}

fn endpoint_json(endpoint: &Endpoint) -> String {
    let port = endpoint
        .port
        .as_ref()
        .map(port_json)
        .unwrap_or_else(|| "null".to_string());
    format!(
        "{{\"id\":{},\"id_quoted\":{},\"port\":{},\"pos\":{}}}",
        json_string(&endpoint.id),
        endpoint.id_quoted,
        port,
        pos_json(endpoint.pos)
    )
}

fn node_json(record: &NodeRecord) -> String {
    format!(
        "{{\"occurrence\":{},\"scope_path\":{},\"endpoint\":{},\"attrs\":{},\"pos\":{}}}",
        record.occurrence,
        scope_path_json(&record.scope_path),
        endpoint_json(&record.endpoint),
        attrs_json(&record.attrs),
        pos_json(record.pos)
    )
}

fn edge_json(record: &EdgeRecord) -> String {
    format!(
        "{{\"index\":{},\"chain\":{},\"link\":{},\"chain_len\":{},\"directed\":{},\"scope_path\":{},\"source\":{},\"target\":{},\"attrs\":{},\"pos\":{},\"operator_pos\":{}}}",
        record.index,
        record.chain,
        record.link,
        record.chain_len,
        record.directed,
        scope_path_json(&record.scope_path),
        endpoint_json(&record.source),
        endpoint_json(&record.target),
        attrs_json(&record.attrs),
        pos_json(record.pos),
        pos_json(record.operator_pos)
    )
}

fn attr_statement_json(record: &AttrStatementRecord) -> String {
    format!(
        "{{\"index\":{},\"scope_path\":{},\"target\":{},\"attrs\":{},\"pos\":{}}}",
        record.index,
        scope_path_json(&record.scope_path),
        json_string(record.target.as_str()),
        attrs_json(&record.attrs),
        pos_json(record.pos)
    )
}

fn assignment_json(record: &AssignmentRecord) -> String {
    format!(
        "{{\"index\":{},\"scope_path\":{},\"key\":{},\"value\":{},\"pos\":{}}}",
        record.index,
        scope_path_json(&record.scope_path),
        json_string(&record.key),
        value_json(&record.value),
        pos_json(record.pos)
    )
}

fn scope_json(scope: &crate::model::ScopeRecord) -> String {
    format!(
        "{{\"id\":{},\"parent\":{},\"kind\":{},\"name\":{},\"start\":{},\"end\":{}}}",
        scope.id,
        scope
            .parent
            .map(|id| id.to_string())
            .unwrap_or_else(|| "null".into()),
        json_string(scope.kind.as_str()),
        optional_string(&scope.name),
        pos_json(scope.start),
        scope.end.map(pos_json).unwrap_or_else(|| "null".into())
    )
}

pub fn graph_json(graph: &Graph) -> String {
    let scopes: Vec<String> = graph.scopes.iter().map(scope_json).collect();
    let nodes: Vec<String> = graph.nodes.iter().map(node_json).collect();
    let edges: Vec<String> = graph.edges.iter().map(edge_json).collect();
    let attr_stmts: Vec<String> = graph
        .attribute_statements
        .iter()
        .map(attr_statement_json)
        .collect();
    let assignments: Vec<String> = graph.assignments.iter().map(assignment_json).collect();
    format!(
        "{{\"format\":\"dotstream-graph\",\"version\":1,\"directed\":{},\"explicit_header\":{},\"graph_id\":{},\"counts\":{{\"scopes\":{},\"nodes\":{},\"edges\":{},\"attribute_statements\":{},\"assignments\":{}}},\"scopes\":[{}],\"nodes\":[{}],\"edges\":[{}],\"attribute_statements\":[{}],\"assignments\":[{}]}}",
        graph.directed,
        graph.explicit_header,
        optional_string(&graph.graph_id),
        graph.scopes.len(),
        graph.nodes.len(),
        graph.edges.len(),
        graph.attribute_statements.len(),
        graph.assignments.len(),
        scopes.join(","),
        nodes.join(","),
        edges.join(","),
        attr_stmts.join(","),
        assignments.join(",")
    )
}

pub fn event_json(event: &Event) -> String {
    match event {
        Event::GraphStarted {
            directed,
            explicit_header,
            id,
            pos,
        } => format!(
            "{{\"type\":\"graph_started\",\"directed\":{},\"explicit_header\":{},\"id\":{},\"pos\":{}}}",
            directed, explicit_header, optional_string(id), pos_json(*pos)
        ),
        Event::ScopeOpened {
            scope_id,
            parent,
            kind,
            name,
            pos,
        } => format!(
            "{{\"type\":\"scope_opened\",\"scope_id\":{},\"parent\":{},\"kind\":{},\"name\":{},\"pos\":{}}}",
            scope_id,
            parent,
            json_string(kind.as_str()),
            optional_string(name),
            pos_json(*pos)
        ),
        Event::ScopeClosed { scope_id, pos } => format!(
            "{{\"type\":\"scope_closed\",\"scope_id\":{},\"pos\":{}}}",
            scope_id,
            pos_json(*pos)
        ),
        Event::NodeDefined(record) => {
            format!("{{\"type\":\"node_defined\",\"record\":{}}}", node_json(record))
        }
        Event::EdgeCreated(record) => {
            format!("{{\"type\":\"edge_created\",\"record\":{}}}", edge_json(record))
        }
        Event::AttributeStatement(record) => format!(
            "{{\"type\":\"attribute_statement\",\"record\":{}}}",
            attr_statement_json(record)
        ),
        Event::Assignment(record) => {
            format!("{{\"type\":\"assignment\",\"record\":{}}}", assignment_json(record))
        }
        Event::GraphFinished { pos } => format!(
            "{{\"type\":\"graph_finished\",\"pos\":{}}}",
            pos_json(*pos)
        ),
    }
}

pub fn events_json(events: &[Event]) -> String {
    let items: Vec<String> = events.iter().map(event_json).collect();
    format!("[{}]", items.join(","))
}

pub fn error_json(error: &crate::error::DotError) -> String {
    format!(
        "{{\"ok\":false,\"error\":{{\"code\":{},\"message\":{},\"pos\":{}}}}}",
        json_string(&format!("{:?}", error.code)),
        json_string(&error.message),
        pos_json(error.pos)
    )
}

// Keep AttrTarget import used for future schema extensions.
const _: fn() = || {
    let _ = AttrTarget::Graph;
    let _ = ScopeKind::Root;
};
