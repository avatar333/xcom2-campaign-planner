from flask import Blueprint, abort, redirect, render_template, request, url_for

from app.extensions import db
from app.models import Campaign, CampaignBuild, CampaignBuildSelection, CatalogObject
from app.services import builds
from app.services.campaign_context import get_active_campaign

build_templates_bp = Blueprint("build_templates", __name__, url_prefix="/build-templates")


def _template(build_id):
    build = db.session.get(CampaignBuild, build_id)
    if build is None:
        abort(404)
    return build


def _cards(campaign):
    context = builds.BuildContext(campaign) if campaign else None
    global_context = builds.GlobalBuildContext()
    cards = []
    for build in CampaignBuild.query.order_by(CampaignBuild.name, CampaignBuild.id).all():
        selections = CampaignBuildSelection.query.filter_by(build_id=build.id).all()
        campaigns = [db.session.get(Campaign, row.campaign_id) for row in selections]
        availability = builds.template_availability(build, campaign, ctx=context)
        objects = [db.session.get(CatalogObject, object_id) for object_id in
                   [build.base_object_id, *(slot.attached_object_id for slot in build.slots)]]
        refs = [global_context.ref(obj.id) if obj else None for obj in objects]
        from app.services import inventory

        resolved_ids = [context.winner_of(obj.id) or obj.id if obj else None for obj in objects] if campaign else []
        stock = []
        for number, obj in enumerate(objects if campaign else ()):
            if obj is None or resolved_ids[number] in resolved_ids[:number]:
                continue
            stock_id = resolved_ids[number]
            balance = inventory.balance(campaign, stock_id)
            if not balance.known and stock_id != obj.id:
                balance = inventory.balance(campaign, obj.id)
                stock_id = obj.id
            stock.append((obj, balance, resolved_ids.count(resolved_ids[number]), stock_id))
        cards.append({"build": build, "availability": availability, "objects": objects, "refs": refs, "campaigns": campaigns,
                          "stock": stock, "selected": bool(campaign and any(row.campaign_id == campaign.id for row in selections))})
    return cards


@build_templates_bp.route("/")
def index():
    campaign = get_active_campaign()
    cards = _cards(campaign)
    query = request.args.get("q", "").strip().lower()
    kind = request.args.get("type", "")
    source = request.args.get("source", type=int)
    association = request.args.get("association", "")
    availability = request.args.get("availability", "")
    cards = [card for card in cards if
             (not query or query in card["build"].name.lower() or query in (card["build"].purpose or "").lower()) and
             (not kind or card["build"].build_type == kind) and
             (not source or any(item.id == source for item in card["availability"].sources)) and
             (not campaign or not association or card["selected"] == (association == "selected")) and
             (not campaign or not availability or card["availability"].available == (availability == "available"))]
    from app.models import ContentSource
    return render_template("builds/templates.html", cards=cards, campaign=campaign,
                           sources=ContentSource.query.order_by(ContentSource.name).all(),
                           build_types=builds.BUILD_TYPES, error=request.args.get("error"))


def _editor(build, build_type):
    from app.routes.soldiers import _editor_context, _parse_build_form, _rebase

    campaign = get_active_campaign()
    context = builds.GlobalBuildContext()
    base_id = request.values.get("base_object_id", type=int)
    if request.method == "GET" and build:
        base_id = build.base_object_id
        attachments = {(slot.slot_type, slot.slot_index): slot.attached_object_id for slot in build.slots}
        overrides = {(slot.slot_type, slot.slot_index) for slot in build.slots if slot.is_override}
    else:
        attachments, overrides = _parse_build_form(request.form)
    error = notice = None
    if request.method == "POST":
        try:
            requested = request.form.get("rebase_to", type=int)
            if requested is not None:
                attachments, overrides, notice = _rebase(campaign, build_type, context, requested, attachments)
                base_id = requested
            elif request.form.get("step") == "save":
                kwargs = {"base_object_id": base_id, "name": request.form.get("name", ""),
                              "purpose": request.form.get("purpose"), "notes": request.form.get("notes"),
                              "attachments": attachments, "overrides": overrides}
                if build:
                    builds.update_build(None, build, **kwargs)
                else:
                    builds.create_build(campaign, build_type, ctx=context, **kwargs)
                return redirect(url_for("build_templates.index"))
        except builds.BuildError as exc:
            error = str(exc)
    try:
        editor = _editor_context(campaign, build_type, context, base_id=base_id,
                                 attachments=attachments, overrides=overrides, notice=notice)
    except builds.BuildError as exc:
        error = str(exc)
        editor = _editor_context(campaign, build_type, context, attachments=attachments, overrides=overrides)
    campaigns = (Campaign.query.join(CampaignBuildSelection, CampaignBuildSelection.campaign_id == Campaign.id)
                 .filter(CampaignBuildSelection.build_id == build.id).order_by(Campaign.name).all()) if build else []
    return render_template("builds/editor.html", build=build, global_editor=True, shared_campaigns=campaigns, error=error, **editor), 400 if error else 200


@build_templates_bp.route("/<build_type>/new", methods=["GET", "POST"])
def new(build_type):
    if build_type not in builds.BUILD_TYPES:
        abort(404)
    return _editor(None, build_type)


@build_templates_bp.route("/<int:build_id>/edit", methods=["GET", "POST"])
def edit(build_id):
    build = _template(build_id)
    return _editor(build, build.build_type)


@build_templates_bp.route("/<int:build_id>/add", methods=["POST"])
def add(build_id):
    campaign = get_active_campaign()
    if campaign is None:
        abort(400)
    try:
        builds.add_to_campaign(campaign, _template(build_id))
    except builds.BuildError as exc:
        return redirect(url_for("build_templates.index", error=str(exc)))
    return redirect(url_for("build_templates.index"))


@build_templates_bp.route("/<int:build_id>/remove", methods=["POST"])
def remove(build_id):
    campaign = get_active_campaign()
    if campaign is None:
        abort(400)
    try:
        builds.remove_from_campaign(campaign, _template(build_id))
    except builds.BuildError as exc:
        return redirect(url_for("build_templates.index", error=str(exc)))
    return redirect(url_for("build_templates.index"))


@build_templates_bp.route("/<int:build_id>/duplicate", methods=["POST"])
def duplicate(build_id):
    build = _template(build_id)
    try:
        builds.duplicate_template(build, request.form.get("name", ""), get_active_campaign())
    except builds.BuildError as exc:
        return redirect(url_for("build_templates.index", error=str(exc)))
    return redirect(url_for("build_templates.index"))


@build_templates_bp.route("/<int:build_id>/delete", methods=["POST"])
def delete(build_id):
    try:
        builds.delete_template(_template(build_id))
    except builds.BuildError as exc:
        return redirect(url_for("build_templates.index", error=str(exc)))
    return redirect(url_for("build_templates.index"))
