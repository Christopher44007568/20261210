use dotstream::parse_bytes;
use dotstream::Graph;

fn graph(input: &str) -> Graph {
    parse_bytes(input.as_bytes()).expect("valid DOT")
}

fn edge(graph: &Graph, index: u64) -> &dotstream::model::EdgeRecord {
    graph
        .edges
        .iter()
        .find(|edge| edge.index == index)
        .unwrap_or_else(|| panic!("edge {index} missing; have {:?}", graph.edges))
}

#[test]
fn parses_basic_chains_directions_and_duplicate_nodes() {
    let graph = graph(
        r#"
        digraph G {
          a -> b;
          b -- c;
          a -> d -> e [label="chain"];
          a [label="first"];
          a [color=red];
        }
        "#,
    );

    assert!(graph.directed);
    assert_eq!(graph.graph_id.as_deref(), Some("G"));
    assert_eq!(
        graph.nodes.len(),
        2,
        "both duplicate node definitions are kept"
    );
    assert_eq!(graph.nodes[0].endpoint.id, "a");
    assert_eq!(graph.nodes[0].attrs[0].key, "label");
    assert_eq!(graph.nodes[0].attrs[0].value.text, "first");
    assert_eq!(graph.nodes[1].occurrence, 2);
    assert_eq!(graph.nodes[1].attrs[0].key, "color");
    assert_eq!(graph.nodes[1].attrs[0].value.text, "red");

    assert_eq!(graph.edges.len(), 4);
    assert_eq!(
        (
            edge(&graph, 1).source.id.as_str(),
            edge(&graph, 1).target.id.as_str()
        ),
        ("a", "b")
    );
    assert!(edge(&graph, 1).directed);

    assert_eq!(
        (
            edge(&graph, 2).source.id.as_str(),
            edge(&graph, 2).target.id.as_str()
        ),
        ("b", "c")
    );
    assert!(!edge(&graph, 2).directed);

    let first_chain = edge(&graph, 3);
    let second_link = edge(&graph, 4);
    assert_eq!(first_chain.chain, second_link.chain);
    assert_eq!(first_chain.link, 0);
    assert_eq!(second_link.link, 1);
    assert_eq!(first_chain.chain_len, 2);
    assert_eq!(
        (
            first_chain.source.id.as_str(),
            first_chain.target.id.as_str()
        ),
        ("a", "d")
    );
    assert_eq!(
        (
            second_link.source.id.as_str(),
            second_link.target.id.as_str()
        ),
        ("d", "e")
    );
    assert_eq!(first_chain.attrs.len(), 1);
    assert_eq!(second_link.attrs[0].value.text, "chain");
}

#[test]
fn comments_and_brackets_inside_comments_or_strings_are_inert() {
    let graph = graph(
        r#"
        graph {
          // line comment { [ ( ) "
          /* block comment } ] ) ( */
          # hash comment { [ ( )
          a [label="string { [ ( ) // not comment \"quote\""];
          b -> c [label="edge } ] { ("];
        }
        "#,
    );

    assert_eq!(graph.nodes.len(), 1);
    assert_eq!(graph.nodes[0].endpoint.id, "a");
    let label = &graph.nodes[0].attrs[0].value;
    assert_eq!(label.kind, dotstream::model::ValueKind::Quoted);
    assert!(label.text.contains("string { [ ( ) // not comment"));
    assert!(label.text.contains("\"quote\""));

    assert_eq!(graph.edges.len(), 1);
    let edge = &graph.edges[0];
    assert_eq!(edge.source.id, "b");
    assert_eq!(edge.target.id, "c");
    assert_eq!(edge.attrs[0].value.text, "edge } ] { (");
}

#[test]
fn quoted_escaping_only_decodes_guaranteed_quote_escape() {
    let decoded = graph(r#"a [label="say \"hi\"", raw="a\nb", quoted_id="A\"B"];"#);
    let attrs = &decoded.nodes[0].attrs;
    assert_eq!(attrs[0].key, "label");
    assert_eq!(attrs[0].value.text, "say \"hi\"");
    assert_eq!(attrs[1].key, "raw");
    assert_eq!(attrs[1].value.text, r"a\nb");
    assert_eq!(decoded.nodes[0].endpoint.id, "a");

    let quoted_graph = graph(r#""A\"B" [label="x"];"#);
    assert_eq!(quoted_graph.nodes[0].endpoint.id, "A\"B");
    assert!(quoted_graph.nodes[0].endpoint.id_quoted);
}

#[test]
fn attribute_lists_support_adjacent_lists_and_separators() {
    let graph = graph(
        r#"
        node [shape=box, color=red];
        a [label="A"] [color=blue penwidth=2];
        graph [rankdir=LR];
        edge [style=dashed];
        "#,
    );

    assert_eq!(graph.attribute_statements.len(), 3);
    assert_eq!(
        graph.attribute_statements[0].target,
        dotstream::model::AttrTarget::Node
    );
    assert_eq!(
        graph.attribute_statements[1].target,
        dotstream::model::AttrTarget::Graph
    );
    assert_eq!(
        graph.attribute_statements[2].target,
        dotstream::model::AttrTarget::Edge
    );

    let node_a = &graph.nodes[0];
    let keys: Vec<&str> = node_a.attrs.iter().map(|attr| attr.key.as_str()).collect();
    assert_eq!(keys, vec!["label", "color", "penwidth"]);
    assert_eq!(node_a.attrs[1].value.text, "blue");
    assert_eq!(node_a.attrs[2].value.text, "2");
}

#[test]
fn subgraph_ownership_ports_and_nested_scopes() {
    let graph = graph(
        r#"
        digraph G {
          outer -> inner;
          subgraph cluster_x {
            c [label="C"];
            c -> d:port:nw [color=blue];
            {
              e [rank=same];
              e -> c;
            }
          }
          outer -> c;
        }
        "#,
    );

    assert_eq!(graph.scopes.len(), 2);
    assert_eq!(graph.scopes[0].id, 1);
    assert_eq!(graph.scopes[0].parent, Some(0));
    assert_eq!(graph.scopes[0].kind, dotstream::model::ScopeKind::Subgraph);
    assert_eq!(graph.scopes[0].name.as_deref(), Some("cluster_x"));
    assert_eq!(graph.scopes[1].id, 2);
    assert_eq!(graph.scopes[1].parent, Some(1));
    assert_eq!(graph.scopes[1].kind, dotstream::model::ScopeKind::Anonymous);

    let c = graph
        .nodes
        .iter()
        .find(|node| node.endpoint.id == "c")
        .unwrap();
    assert_eq!(c.scope_path, vec![0, 1]);
    let e = graph
        .nodes
        .iter()
        .find(|node| node.endpoint.id == "e")
        .unwrap();
    assert_eq!(e.scope_path, vec![0, 1, 2]);

    let port_edge = graph
        .edges
        .iter()
        .find(|edge| edge.target.id == "d")
        .unwrap();
    assert_eq!(port_edge.scope_path, vec![0, 1]);
    let port = port_edge.target.port.as_ref().expect("port");
    assert_eq!(port.name.as_deref(), Some("port"));
    assert_eq!(port.compass.as_deref(), Some("nw"));
    assert_eq!(port_edge.attrs[0].key, "color");

    let nested_edge = graph
        .edges
        .iter()
        .find(|edge| edge.source.id == "e")
        .unwrap();
    assert_eq!(nested_edge.scope_path, vec![0, 1, 2]);
    assert_eq!(nested_edge.target.id, "c");

    let outer_edges: Vec<&dotstream::model::EdgeRecord> = graph
        .edges
        .iter()
        .filter(|edge| edge.scope_path == vec![0])
        .collect();
    assert_eq!(outer_edges.len(), 2);
}

#[test]
fn comma_lists_and_anonymous_subgraph_endpoints_expand_correctly() {
    let graph = graph(
        r#"
        digraph G {
          A -> {B C};
          X,Y -> P,Q;
          A -> { subgraph cluster_z { M N; } };
        }
        "#,
    );

    assert_eq!(graph.scopes.len(), 3);
    assert_eq!(graph.scopes[0].kind, dotstream::model::ScopeKind::Anonymous);
    assert_eq!(graph.scopes[2].kind, dotstream::model::ScopeKind::Subgraph);
    assert_eq!(graph.scopes[2].name.as_deref(), Some("cluster_z"));

    let pairs: Vec<(String, String)> = graph
        .edges
        .iter()
        .map(|edge| (edge.source.id.clone(), edge.target.id.clone()))
        .collect();
    assert_eq!(
        pairs,
        vec![
            ("A".to_string(), "B".to_string()),
            ("A".to_string(), "C".to_string()),
            ("X".to_string(), "P".to_string()),
            ("X".to_string(), "Q".to_string()),
            ("Y".to_string(), "P".to_string()),
            ("Y".to_string(), "Q".to_string()),
            ("A".to_string(), "M".to_string()),
            ("A".to_string(), "N".to_string()),
        ]
    );

    let block_nodes: Vec<&str> = graph
        .nodes
        .iter()
        .filter(|node| node.scope_path.len() > 1)
        .map(|node| node.endpoint.id.as_str())
        .collect();
    assert_eq!(block_nodes, vec!["B", "C", "M", "N"]);
}

#[test]
fn accepts_case_insensitive_keywords_and_quoted_keywords() {
    let graph =
        graph(r#"STRICT DIGRAPH "G" { NODE [shape=box]; graph [label="x"]; "graph" -> "node"; }"#);
    assert!(graph.directed);
    assert_eq!(graph.graph_id.as_deref(), Some("G"));
    assert_eq!(graph.attribute_statements.len(), 2);
    assert_eq!(graph.edges.len(), 1);
    assert_eq!(graph.edges[0].source.id, "graph");
    assert_eq!(graph.edges[0].target.id, "node");
}
