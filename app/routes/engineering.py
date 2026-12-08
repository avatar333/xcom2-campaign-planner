from collections import Counter, defaultdict

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from app.domain.requirements import iter_leaves
from app.extensions import db
from app.models import (
    CampaignAvengerCell,
    CampaignBuild,
    CampaignPlan,
    CampaignPlanItem,
    CatalogObject,
    CatalogObjectType,
    ContentSource,
)
from app.repositories import campaigns as campaigns_repo
from app.services import engineering, inventory
from app.services.campaign_context import set_active_campaign
from app.services.dependency_index import DependencyIndex
from app.services.effective_catalog import _object_to_dict

engineering_bp = Blueprint("engineering", __name__, url_prefix="/campaigns/<int:campaign_id>/engineering")
TABS = ("overview", "manufacturing", "proving_ground", "facilities", "queue")


def _campaign(campaign_id):
    campaign = campaigns_repo.get_campaign(campaign_id)
    if campaign is None:
        abort(404)
    set_active_campaign(campaign.id)
    return campaign


def _order(campaign, order_id):
    order = engineering.get_order(campaign, order_id)
    if order is None:
        abort(404)
    return order


def _redirect(campaign, *, tab="queue", order=None):
    return redirect(url_for("engineering.index", campaign_id=campaign.id, tab=tab, open=order))


def _catalog(campaign, index):
    rows = (db.session.query(CatalogObject, CatalogObjectType, ContentSource)
            .join(CatalogObjectType, CatalogObject.type_id == CatalogObjectType.id)
            .join(ContentSource, CatalogObject.source_id == ContentSource.id)
            .filter(CatalogObject.is_retired.is_(False)).order_by(CatalogObject.name, CatalogObject.id).all())
    choices = []
    for obj, object_type, source in rows:
        winner = index.winner_of(obj.id)
        if winner is not None and winner != obj.id:
            continue
        entry = index.effective.get(winner) if winner is not None else _object_to_dict(obj)
        attrs = entry.get("attributes") or {}
        work_types = [name for name, slugs in engineering.WORK_TYPES.items() if object_type.slug in slugs]
        if attrs.get("manufacturable") is True and "manufacturing" not in work_types:
            work_types.append("manufacturing")
        if not work_types:
            continue
        requirements = index.roots_for(winner) if winner is not None else index.missing_object_roots(obj.id)
        labels = [leaf.name + (f' × {leaf.amount:g}' if leaf.amount is not None else '') for root in requirements for leaf in iter_leaves(root)]
        if winner is not None:
            status, _, _ = engineering.evaluate_catalog_readiness(index, winner)
        else:
            status = "missing_content"
        choices.append({"object": obj, "type": object_type, "source": source, "entry": entry,
                        "missing": winner is None, "work_types": work_types, "requirements": labels,
                        "duration": attrs.get("duration"), "cost_known": attrs.get("cost_known") is True,
                        "status": status})
    return choices, rows


@engineering_bp.route("/")
def index(campaign_id):
    campaign = _campaign(campaign_id)
    tab = request.args.get("tab", "overview")
    if tab not in TABS:
        abort(404)
    index = DependencyIndex(campaign, include_missing_requirements=True)
    orders = engineering.list_orders(campaign)
    plan_rows = (db.session.query(CampaignPlan, CampaignPlanItem).join(CampaignPlanItem, CampaignPlan.id == CampaignPlanItem.plan_id)
                 .filter(CampaignPlan.campaign_id == campaign.id, CampaignPlanItem.campaign_id == campaign.id).all())
    cards = []
    for order in orders:
        obj = db.session.get(CatalogObject, order.target_object_id)
        source = db.session.get(ContentSource, obj.source_id) if obj else None
        kind = db.session.get(CatalogObjectType, obj.type_id) if obj else None
        view = engineering.evaluate_order(campaign, order)
        cell = db.session.get(CampaignAvengerCell, order.cell_id) if order.cell_id else None
        target_winner = index.winner_of(order.target_object_id)
        plans_by_id = {}
        for plan, item in plan_rows:
            refs = [item.catalog_object_id] if item.catalog_object_id else []
            build = db.session.get(CampaignBuild, item.build_template_id) if item.build_template_id else None
            if build:
                refs.extend([build.base_object_id, *(slot.attached_object_id for slot in build.slots)])
            if any(ref == order.target_object_id or (target_winner is not None and index.winner_of(ref) == target_winner) for ref in refs):
                plans_by_id[plan.id] = plan
        plans = list(plans_by_id.values())
        from uuid import uuid4

        material_balances = {material.object_id: inventory.balance(campaign, material.object_id) for material in view.materials}
        cards.append({"order": order, "obj": obj, "source": source, "kind": kind,
                      "view": view, "cell": cell, "plans": plans, "material_balances": material_balances, "request_key": uuid4().hex})
    counts = Counter(card["view"].progress for card in cards)
    counts["total"] = len(cards)
    counts["blocked"] = sum(card["view"].readiness == "blocked" for card in cards)
    counts["missing"] = sum(card["view"].readiness == "missing_content" for card in cards)
    counts["unverified"] = sum(bool(card["view"].unknown) for card in cards if card["view"].progress in ("planned", "in_progress"))
    resources = defaultdict(float)
    alternatives = []
    for card in cards:
        if card["view"].progress != "planned":
            continue
        for item in card["view"].materials:
            if item.alternative:
                alternatives.append(item.name)
            elif item.total is not None:
                resources[(item.object_id, item.name, item.unit or "")] += item.total
    choices, rows = _catalog(campaign, index)
    sources = ContentSource.query.order_by(ContentSource.name).all()
    cells = CampaignAvengerCell.query.filter_by(campaign_id=campaign.id).order_by(CampaignAvengerCell.coordinate).all()
    built_cells = []
    upgrades_by_cell = {}
    for cell in cells:
        if cell.build_state != "built" or not cell.facility_object_id:
            continue
        winner = index.winner_of(cell.facility_object_id)
        entry = index.effective.get(winner)
        if entry is None:
            continue
        facility = db.session.get(CatalogObject, cell.facility_object_id)
        built_cells.append((cell, facility))
        upgrades_by_cell[cell.id] = [choice for choice in choices
            if not choice["missing"] and "facility_upgrade" in choice["work_types"]
            and entry.get("template_key") in (choice["entry"].get("attributes", {}).get("facility_template_keys") or [])]
    if not request.args.get('cell_id') and request.args.get('object_id', type=int):
        target = index.winner_of(request.args.get('object_id', type=int))
        matching = [cell for cell in cells if cell.facility_object_id and index.winner_of(cell.facility_object_id) == target]
        inferred_cell = matching[0].id if len(matching) == 1 else None
    else:
        inferred_cell = None
    query = request.args.get("q", "").strip().lower()
    target_filter = request.args.get("object_id", type=int)
    matching_orders = {item.id for item in engineering.list_orders(campaign, target_object_id=target_filter)} if target_filter else None
    state = request.args.get("state", "")
    kind_filter = request.args.get("type", "")
    source_filter = request.args.get("source", type=int)
    shown = [card for card in cards if
             (matching_orders is None or card["order"].id in matching_orders) and
             (not query or (card["obj"] and query in card["obj"].name.lower())) and
             (not state or card["view"].progress == state) and
             (not kind_filter or card["order"].work_type == kind_filter) and
             (not source_filter or (card["source"] and card["source"].id == source_filter)) and
             (tab not in ("manufacturing", "proving_ground", "facilities") or
              card["order"].work_type in ({"manufacturing": ("manufacturing",), "proving_ground": ("proving_ground",),
                                          "facilities": ("facility_construction", "facility_upgrade", "excavation")}[tab]))]
    ordered_results = {obj.id: obj.name for obj, object_type, source in rows}
    return render_template("engineering/index.html", campaign=campaign, tab=tab, cards=shown, counts=counts, object_names=ordered_results, no_results=not shown,
                           resources=sorted(resources.items()), alternatives=sorted(set(alternatives)),
                           choices=choices, all_objects=rows, cells=cells, built_cells=built_cells, upgrades_by_cell=upgrades_by_cell,
                           sources=sources, index=index, work_types=engineering.WORK_TYPES,
                           open_id=request.args.get("open", type=int), object_id=request.args.get("object_id", type=int),
                           cell_id=request.args.get("cell_id", type=int) or inferred_cell, selected_type=request.args.get("work_type", ""))


@engineering_bp.route("/orders", methods=["POST"])
def create(campaign_id):
    campaign = _campaign(campaign_id)
    try:
        object_id = request.form.get("target_object_id", type=int)
        work_type = request.form.get("work_type", "")
        cell_id = request.form.get("cell_id", type=int)
        if request.form.get("reuse") == "1" and object_id is not None:
            existing = next((item for item in engineering.list_orders(campaign, target_object_id=object_id)
                             if item.work_type == work_type and item.cell_id == cell_id and item.progress != "cancelled"), None)
            if existing:
                return _redirect(campaign, order=existing.id)
        quantity = request.form.get("quantity", type=int) if request.form.get("quantity") is not None else 1
        priority = request.form.get("priority", type=int) if request.form.get("priority") is not None else 0
        if quantity is None or priority is None:
            raise engineering.EngineeringError("Quantity and priority must be valid integers.")
        order = engineering.create_order(campaign, work_type=work_type,
                    target_object_id=object_id, quantity=quantity, cell_id=cell_id,
                    priority=priority, notes=request.form.get("notes"), allow_missing=True)
        flash("Work order created. No inventory was added.", "success")
        return _redirect(campaign, order=order.id)
    except (engineering.EngineeringError, ValueError) as error:
        flash(str(error), "danger")
        return _redirect(campaign, tab="overview")


@engineering_bp.route("/orders/<int:order_id>/requirements")
def requirements(campaign_id, order_id):
    from app.routes.research import _glyph_uri
    from app.services import engineering_graph

    campaign = _campaign(campaign_id)
    order = _order(campaign, order_id)
    graph, cycles = engineering_graph.build_payload(
        campaign, order.target_object_id,
        image_url=lambda asset_id: url_for("catalog.serve_asset", asset_id=asset_id),
        detail_url=lambda object_id: url_for("catalog.detail", object_id=object_id), glyph_uri=_glyph_uri,
    )
    obj = db.session.get(CatalogObject, order.target_object_id)
    return render_template("engineering/requirements.html", campaign=campaign, order=order,
                           obj=obj, graph=graph, cycles=cycles)


@engineering_bp.route("/orders/<int:order_id>/progress", methods=["POST"])
def progress(campaign_id, order_id):
    campaign = _campaign(campaign_id)
    order = _order(campaign, order_id)
    try:
        quantity_text = request.form.get("quantity_completed", "").strip()
        quantity_completed = request.form.get("quantity_completed", type=int) if quantity_text else None
        if quantity_text and quantity_completed is None:
            raise engineering.EngineeringError("Completed quantity must be an integer.")
        engineering.set_progress(campaign, order, request.form.get("progress"), quantity_completed=quantity_completed)
        flash("Engineering progress updated.", "success")
    except engineering.EngineeringError as error:
        flash(str(error), "danger")
    return _redirect(campaign, order=order.id)


@engineering_bp.route("/orders/<int:order_id>/edit", methods=["POST"])
def edit(campaign_id, order_id):
    campaign = _campaign(campaign_id)
    order = _order(campaign, order_id)
    try:
        priority = request.form.get("priority", type=int)
        position = request.form.get("sort_order", type=int)
        if priority is None or position is None:
            raise engineering.EngineeringError("Priority and order must be integers.")
        quantity = request.form.get("quantity", type=int) if request.form.get("quantity") is not None else None
        if request.form.get("quantity") is not None and quantity is None:
            raise engineering.EngineeringError("Quantity must be an integer.")
        engineering.update_order(campaign, order, priority=priority, sort_order=position, notes=request.form.get("notes"), quantity=quantity)
        flash("Work order updated.", "success")
    except engineering.EngineeringError as error:
        flash(str(error), "danger")
    return _redirect(campaign, order=order.id)


@engineering_bp.route("/orders/<int:order_id>/delete", methods=["POST"])
def delete(campaign_id, order_id):
    campaign = _campaign(campaign_id)
    order = _order(campaign, order_id)
    try:
        engineering.delete_order(campaign, order)
        flash("Work order removed.", "success")
        return _redirect(campaign)
    except engineering.EngineeringError as error:
        flash(str(error), "danger")
        return _redirect(campaign, order=order.id)


@engineering_bp.route("/orders/<int:order_id>/outcomes", methods=["POST"])
def outcome(campaign_id, order_id):
    campaign = _campaign(campaign_id)
    order = _order(campaign, order_id)
    from app.services.inventory import InventoryError

    try:
        outcome = engineering.record_outcome(campaign, order, object_id=request.form.get("object_id", type=int),
                                             quantity=request.form.get("quantity", type=int), notes=request.form.get("notes"),
                                             request_key=request.form.get("request_key") or None)
        from app.models import InventoryEngineeringReview

        review = InventoryEngineeringReview.query.filter_by(event_key=f"outcome:{outcome.id}").first()
        if review and review.status == "clarification":
            flash("Outcome recorded for clarification; no inventory was credited.", "warning")
        else:
            flash("Actual outcome recorded in the inventory ledger; an untracked total remains unknown.", "success")
    except (engineering.EngineeringError, InventoryError) as error:
        flash(str(error), "danger")
    return _redirect(campaign, order=order.id)


@engineering_bp.route("/orders/<int:order_id>/move", methods=["POST"])
def move(campaign_id, order_id):
    campaign = _campaign(campaign_id)
    order = _order(campaign, order_id)
    direction = request.form.get("direction")
    if direction not in ("up", "down"):
        abort(400)
    try:
        engineering.move_order(campaign, order, -1 if direction == "up" else 1)
    except engineering.EngineeringError as error:
        flash(str(error), "danger")
    return _redirect(campaign)
