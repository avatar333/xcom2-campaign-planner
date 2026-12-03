from app.extensions import db
from app.models import CatalogObject, ContentSource
from app.services import asset_service, planning


def build_payload(campaign, object_id, *, image_url, detail_url, glyph_uri):
    index, graph = planning.requirement_graph(campaign, object_id)
    nodes = []
    for node in graph.nodes:
        if node.kind == "gate":
            nodes.append({"data": {"id": node.node_id, "kind": "gate", "label": node.name,
                                   "logic": node.logic, "satisfied": node.satisfied, "status": "gate"}})
            continue
        obj = db.session.get(CatalogObject, node.object_id)
        object_type = index.type_by_id.get(obj.type_id) if obj else None
        source = db.session.get(ContentSource, obj.source_id) if obj else None
        unavailable = index.winner_of(node.object_id) is None
        unknown = bool(object_type and object_type.slug not in ("research_project", "autopsy_project", "technology", "facility"))
        status = "missing_content" if unavailable else ("unknown" if unknown and not node.satisfied else node.status)
        label = "Missing content" if unavailable else ("Not tracked" if status == "unknown" else node.status.replace("_", " "))
        type_name = object_type.name if object_type else "Unknown type"
        image = image_url(obj.primary_asset_id) if obj and obj.primary_asset_id else glyph_uri(asset_service.fallback_glyph_for_type(object_type), "blocked") if object_type else ""
        nodes.append({"data": {"id": node.node_id, "kind": "object", "objectId": node.object_id,
            "name": node.name, "type": type_name, "status": status, "statusLabel": label,
            "label": f"{node.name}\n{type_name}\n{label}", "isTarget": node.is_target,
            "isStep": node.is_step, "satisfied": node.satisfied, "image": image,
            "url": detail_url(obj.id) if obj else "#", "source": source.name if source else "Unknown source"}})
    edges = [{"data": {"id": f"e{number}", "source": edge.source, "target": edge.target,
                       "label": f"x{edge.amount:g}" if edge.amount else "",
                       "relationship": edge.relationship or "", "cycle": edge.is_cycle, "gating": edge.gating}}
             for number, edge in enumerate(graph.edges)]
    return {"nodes": nodes, "edges": edges}, graph.cycles
