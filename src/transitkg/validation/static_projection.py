"""Provisional mixed-fixture policy with the unchanged static hashing contract."""
from collections import Counter
from hashlib import sha256

from transitkg.graph import transform_static_graph as t
from transitkg.validation import verify_imported_graph as v
from .static_release import demand


def fixture_policy(tx, schema, policy):
    static_nodes = {node["label"] for node in schema["nodes"]}
    static_edges = {edge["type"]:(edge["from"],edge["to"]) for edge in schema["relationships"]}
    dynamic_nodes, dynamic_edges = policy["nodes"],policy["relationships"]
    demand(not static_nodes.intersection(dynamic_nodes) and not static_edges.keys() & dynamic_edges.keys(),
           "INTEGRITY_FAILURE","POLICY_STATIC_DYNAMIC_COLLISION")
    counts = Counter()
    for node in tx.run("MATCH (n) RETURN labels(n) AS labels,properties(n) AS props"):
        labels=node["labels"]
        demand(len(labels)==1,"INTEGRITY_FAILURE","UNDECLARED_OR_MULTIPLE_NODE_LABELS")
        label=labels[0]
        if label in static_nodes:
            counts["static_nodes"]+=1
        else:
            demand(label in dynamic_nodes,"INTEGRITY_FAILURE","UNDECLARED_DYNAMIC_NODE")
            v.typed_properties(node["props"],dynamic_nodes[label])
            counts["dynamic_nodes"]+=1
    for edge in tx.run("""MATCH (a)-[r]->(b) RETURN type(r) AS kind,labels(a) AS start_labels,
                           labels(b) AS end_labels,properties(r) AS props"""):
        kind=edge["kind"]
        start,end=edge["start_labels"],edge["end_labels"]
        if kind in static_edges:
            src,dst=static_edges[kind]
            demand(start==[src] and end==[dst],"INTEGRITY_FAILURE","STATIC_EDGE_BOUNDARY_VIOLATION")
            counts["static_relationships"]+=1
        else:
            rule=dynamic_edges.get(kind)
            demand(rule and start==[rule["from"]] and end==[rule["to"]]
                   and (rule["from"] in dynamic_nodes or rule["to"] in dynamic_nodes),
                   "INTEGRITY_FAILURE","UNDECLARED_OR_INVALID_DYNAMIC_EDGE")
            v.typed_properties(edge["props"],rule["properties"])
            counts["dynamic_relationships"]+=1
    return {"status":"passed","counts":dict(counts)}


def verify_fixture_projection(tx, db, schema, graph_ready, policy):
    """Validate the whole fixture policy first, then hash approved static partitions."""
    boundary=fixture_policy(tx,schema,policy)
    whole=sha256((t.FORMAT+"\n").encode("ascii"))
    digests={}
    counts=Counter()
    for kind,name,item in sorted(t.definitions(schema),key=lambda item:(item[0],item[1])):
        count,digests[name]=v.compare_partition(tx,db,kind,name,item,graph_ready,whole,False,True)
        counts[f"static_{kind}"]+=count
    demand(all(boundary["counts"].get(key,0)==val for key,val in counts.items()),
           "INTEGRITY_FAILURE","STATIC_PROJECTION_COUNTS_DIFFER")
    fingerprint=whole.hexdigest()
    demand(fingerprint==graph_ready["expected_static_graph_fingerprint"],
           "INTEGRITY_FAILURE","STATIC_PROJECTION_FINGERPRINT_DIFFERS")
    return {"fingerprint":fingerprint,"partition_digests":digests,"policy_validation":boundary}

