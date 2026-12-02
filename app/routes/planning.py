from flask import Blueprint, abort, redirect, render_template, request, url_for

from app.extensions import db
from app.models import (
    CampaignBuild,
    CampaignPlan,
    CampaignPlanItem,
    CampaignSoldier,
    CatalogObject,
    CatalogObjectType,
    ContentSource,
)
from app.services import planning
from app.services.campaign_context import get_active_campaign
from app.services.dependency_index import DependencyIndex

planning_bp = Blueprint("planning", __name__, url_prefix="/planning")


def _campaign():
    campaign = get_active_campaign()
    if campaign is None:
        abort(400, "Select an active campaign first.")
    return campaign


def _plan(campaign, plan_id):
    plan = CampaignPlan.query.filter_by(id=plan_id, campaign_id=campaign.id).first()
    if plan is None:
        abort(404)
    return plan


def _item(campaign, plan_id, item_id):
    _plan(campaign, plan_id)
    item = CampaignPlanItem.query.filter_by(id=item_id, plan_id=plan_id, campaign_id=campaign.id).first()
    if item is None:
        abort(404)
    return item


def _redirect(error=None):
    return redirect(url_for("planning.index", error=error))


@planning_bp.route("/")
def index():
    campaign = get_active_campaign()
    if campaign is None:
        return render_template("planning/index.html", campaign=None)
    views = planning.plan_views(campaign)
    suggestions = {plan.id: planning.suggest_order(campaign, plan) for plan, items in views}
    order_warnings = {
        plan.id: [item.id for item in suggestion[0]] != [value.item.id for value in items]
        for (plan, items), suggestion in ((entry, suggestions[entry[0].id]) for entry in views)
    }
    evaluations = [value for plan, items in views if plan.status == "active" for value in items if value.item.intent_state != "cancelled"]
    pending = [value for value in evaluations if value.item.intent_state != "completed" and value.readiness != "satisfied"]
    counts = {state: sum(value.readiness == state for value in pending) for state in ("ready", "blocked", "missing_content", "unknown")}
    counts["completed"] = sum(value.item.intent_state == "completed" or value.readiness == "satisfied" for value in evaluations)
    counts["active"] = len(pending)
    ready = sorted((value for value in pending if value.readiness == "ready" or value.actions), key=lambda value: (-planning.PRIORITIES.get(value.item.plan.priority, 1), -value.item.priority, value.item.sort_order, value.item.id))
    blockers = [value for value in pending if value.blockers]
    objects = (db.session.query(CatalogObject, CatalogObjectType, ContentSource)
               .join(CatalogObjectType, CatalogObject.type_id == CatalogObjectType.id)
               .join(ContentSource, CatalogObject.source_id == ContentSource.id)
               .filter(CatalogObject.is_retired.is_(False)).order_by(CatalogObject.name, CatalogObject.id).all())
    index = DependencyIndex(campaign)
    object_info = {obj.id: (obj, type, source) for obj, type, source in objects}
    return render_template("planning/index.html", campaign=campaign, views=views, counts=counts, ready=ready, blockers=blockers,
                           objects=objects, object_info=object_info, index=index, builds=CampaignBuild.query.order_by(CampaignBuild.name).all(),
                           soldiers=CampaignSoldier.query.filter_by(campaign_id=campaign.id).order_by(CampaignSoldier.name).all(),
                           priorities=planning.PRIORITIES, order_warnings=order_warnings, error=request.args.get("error"))


@planning_bp.route("/plans/save", methods=["POST"])
@planning_bp.route("/plans/<int:plan_id>/save", methods=["POST"])
def save_plan(plan_id=None):
    campaign = _campaign()
    plan = _plan(campaign, plan_id) if plan_id else None
    try:
        planning.save_plan(campaign, plan, name=request.form.get("name"), description=request.form.get("description"),
                           notes=request.form.get("notes"), priority=request.form.get("priority", "normal"),
                           status=request.form.get("status", "active"), target_date=request.form.get("target_date"))
    except planning.PlanningError as error:
        return _redirect(str(error))
    if plan is None and request.form.get("target_type") in ("catalog", "build", "soldier"):
        return redirect(url_for("planning.index", target_type=request.form.get("target_type"),
                                object_id=request.form.get("object_id"), build_id=request.form.get("build_id"),
                                soldier_id=request.form.get("soldier_id")))
    return _redirect()


@planning_bp.route("/plans/<int:plan_id>/suggest")
def suggest(plan_id):
    campaign = _campaign()
    plan = _plan(campaign, plan_id)
    order, alternatives = planning.suggest_order(campaign, plan)
    labels = {item.id: planning.evaluate_item(campaign, item).label for item in order}
    has_cycle = any(message.startswith("A dependency cycle") for message in alternatives)
    return render_template("planning/suggestion.html", campaign=campaign, plan=plan, order=order, labels=labels, alternatives=alternatives, has_cycle=has_cycle)


@planning_bp.route("/plans/<int:plan_id>/apply-order", methods=["POST"])
def apply_order(plan_id):
    campaign = _campaign()
    try:
        planning.apply_order(campaign, _plan(campaign, plan_id), [int(value) for value in request.form.getlist("order")])
    except (planning.PlanningError, ValueError) as error:
        return _redirect(str(error))
    return _redirect()


@planning_bp.route("/plans/<int:plan_id>/delete", methods=["POST"])
def delete_plan(plan_id):
    campaign = _campaign()
    db.session.delete(_plan(campaign, plan_id))
    db.session.commit()
    return _redirect()


@planning_bp.route("/plans/<int:plan_id>/items", methods=["POST"])
def add_item(plan_id):
    campaign = _campaign()
    try:
        planning.add_item(campaign, _plan(campaign, plan_id), target_type=request.form.get("target_type"),
                          object_id=request.form.get("object_id", type=int), build_id=request.form.get("build_id", type=int),
                          soldier_id=request.form.get("soldier_id", type=int), description=request.form.get("description"),
                          priority=request.form.get("priority", "normal"), notes=request.form.get("notes"))
    except planning.PlanningError as error:
        return _redirect(str(error))
    return _redirect()


@planning_bp.route("/plans/<int:plan_id>/items/<int:item_id>/requirements/<int:object_id>")
def requirements(plan_id, item_id, object_id):
    from app.routes.research import _glyph_uri
    from app.services import asset_service

    campaign = _campaign()
    item = _item(campaign, plan_id, item_id)
    evaluation = planning.evaluate_item(campaign, item)
    if object_id not in evaluation.object_ids:
        abort(404)
    try:
        index, graph = planning.requirement_graph(campaign, object_id)
    except planning.PlanningError:
        abort(404)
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
        status_label = "Missing content" if unavailable else ("Not tracked" if status == "unknown" else node.status.replace("_", " "))
        type_name = object_type.name if object_type else "Unknown type"
        image = url_for("catalog.serve_asset", asset_id=obj.primary_asset_id) if obj and obj.primary_asset_id else _glyph_uri(asset_service.fallback_glyph_for_type(object_type), "blocked") if object_type else ""
        detail = url_for("catalog.detail", object_id=obj.id) if obj else "#"
        nodes.append({"data": {"id": node.node_id, "kind": "object", "objectId": node.object_id,
            "name": node.name, "type": type_name, "status": status, "statusLabel": status_label,
            "label": f"{node.name}\n{type_name}\n{status_label}", "isTarget": node.is_target,
            "isStep": node.is_step, "satisfied": node.satisfied, "image": image, "url": detail,
            "source": source.name if source else "Unknown source"}})
    edges = [{"data": {"id": f"e{number}", "source": edge.source, "target": edge.target,
                       "label": f"x{edge.amount:g}" if edge.amount else "",
                       "relationship": edge.relationship or "", "cycle": edge.is_cycle, "gating": edge.gating}}
             for number, edge in enumerate(graph.edges)]
    return render_template("planning/requirements.html", campaign=campaign, evaluation=evaluation,
                           graph={"nodes": nodes, "edges": edges}, cycles=graph.cycles)


@planning_bp.route("/plans/<int:plan_id>/items/<int:item_id>/save", methods=["POST"])
def save_item(plan_id, item_id):
    campaign = _campaign()
    try:
        planning.update_item(campaign, _item(campaign, plan_id, item_id), intent_state=request.form.get("intent_state"),
                             priority=request.form.get("priority"), description=request.form.get("description"), notes=request.form.get("notes"))
    except planning.PlanningError as error:
        return _redirect(str(error))
    return _redirect()


@planning_bp.route("/plans/<int:plan_id>/items/<int:item_id>/move", methods=["POST"])
def move_item(plan_id, item_id):
    campaign = _campaign()
    direction = request.form.get("direction")
    if direction not in ("up", "down"):
        abort(400)
    planning.move_item(campaign, _item(campaign, plan_id, item_id), -1 if direction == "up" else 1)
    return _redirect()


@planning_bp.route("/plans/<int:plan_id>/items/<int:item_id>/delete", methods=["POST"])
def delete_item(plan_id, item_id):
    campaign = _campaign()
    db.session.delete(_item(campaign, plan_id, item_id))
    db.session.commit()
    return _redirect()
