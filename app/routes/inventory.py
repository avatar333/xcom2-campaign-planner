from collections import Counter
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from app.extensions import db
from app.models import (
    CampaignSoldier,
    CatalogObject,
    CatalogObjectType,
    ContentSource,
    InventoryEngineeringReview,
)
from app.repositories import campaigns as campaigns_repo
from app.services import engineering, inventory
from app.services.campaign_context import set_active_campaign
from app.services.dependency_index import DependencyIndex
from app.services.effective_catalog import _object_to_dict

inventory_bp = Blueprint("inventory", __name__, url_prefix="/campaigns/<int:campaign_id>/inventory")
TABS = ("overview", "equipment", "resources", "soldiers", "history", "reconciliation")
RESOURCE_TYPES = {"resource", "corpse", "material"}
EQUIPMENT_TYPES = {"weapon", "armor", "ammo", "grenade", "utility_item", "weapon_upgrade", "armor_modification", "pcs"}


def _campaign(campaign_id):
    campaign = campaigns_repo.get_campaign(campaign_id)
    if campaign is None:
        abort(404)
    set_active_campaign(campaign.id)
    return campaign


def _redirect(campaign, tab="overview", object_id=None):
    return redirect(url_for("inventory.index", campaign_id=campaign.id, tab=tab, object_id=object_id))


def _catalog(campaign):
    index = DependencyIndex(campaign)
    tracked = {row.catalog_object_id for row in inventory.transaction_history(campaign)}
    rows = (db.session.query(CatalogObject, CatalogObjectType, ContentSource)
            .join(CatalogObjectType, CatalogObject.type_id == CatalogObjectType.id)
            .join(ContentSource, CatalogObject.source_id == ContentSource.id)
            .order_by(CatalogObject.name, CatalogObject.id).all())
    result = []
    for obj, kind, source in rows:
        winner = index.winner_of(obj.id)
        if obj.id not in tracked and (obj.is_retired or (winner is not None and winner != obj.id)):
            continue
        attrs = _object_to_dict(obj).get('attributes') or {}
        category = attrs.get('inventory_category')
        is_resource = kind.slug in RESOURCE_TYPES or category in RESOURCE_TYPES
        is_equipment = kind.slug in EQUIPMENT_TYPES or category == 'equipment' or attrs.get('ownership_model') == 'individual'
        if obj.id not in tracked and not is_resource and not is_equipment:
            continue
        balance = inventory.balance(campaign, obj.id)
        result.append({"obj": obj, "kind": kind, "source": source, "balance": balance,
                       "tracked": obj.id in tracked, "resource": is_resource,
                       "missing": winner is None, "request_key": uuid4().hex})
    return result


@inventory_bp.route("/")
def index(campaign_id):
    campaign = _campaign(campaign_id)
    tab = request.args.get("tab", "overview")
    if tab not in TABS:
        abort(404)
    cards = _catalog(campaign)
    summary = Counter()
    for card in cards:
        summary['tracked' if card['balance'].known else 'unknown'] += 1
        summary['allocated'] += bool(card['balance'].known and card['balance'].allocated)
        summary['missing'] += bool(card['missing'] and card['tracked'])
    reviews = {row.event_key: row.status for row in InventoryEngineeringReview.query.filter_by(campaign_id=campaign.id).all()}
    events = [(event, reviews.get(event.key, 'pending')) for event in inventory.engineering_events(campaign, include_unconfirmed=True)]
    summary['pending'] = sum(status in ('pending', 'clarification') for _, status in events)
    categories = Counter(card['kind'].name for card in cards if card['balance'].known and not card['resource'])
    resource_balances = [card for card in cards if card['resource'] and card['balance'].known]
    shortages = []
    for order in engineering.list_orders(campaign):
        if order.progress not in ('planned', 'in_progress'):
            continue
        view = engineering.evaluate_order(campaign, order)
        obj = db.session.get(CatalogObject, order.target_object_id)
        for reason in view.blockers:
            if ': requires ' in reason and (', available ' in reason or ', owned ' in reason):
                shortages.append((obj.name if obj else 'Engineering work', reason))
    query = request.args.get('q', '').strip().lower()
    kind = request.args.get('type', '')
    source_id = request.args.get('source', type=int)
    status = request.args.get('status', '')
    selected_id = request.args.get('object_id', type=int)
    if selected_id is not None:
        selected_card = next((card for card in cards if card['obj'].id == selected_id), None)
        if selected_card and tab in ('equipment', 'resources'):
            tab = 'resources' if selected_card['resource'] else 'equipment'
    shown = [card for card in cards if
             (not selected_id or card['obj'].id == selected_id) and
             (not query or query in card['obj'].name.lower()) and
             (not kind or card['kind'].slug == kind) and
             (not source_id or card['source'].id == source_id) and
             (not status or (status == 'unknown' and not card['balance'].known) or
              (status == 'owned' and card['balance'].known and card['balance'].total > 0) or
              (status == 'zero' and card['balance'].known and card['balance'].total == 0) or
              (status == 'allocated' and card['balance'].known and card['balance'].allocated > 0)) and
             (tab not in ('equipment', 'resources') or card['resource'] == (tab == 'resources'))]
    history = inventory.transaction_history(campaign)
    names = {card['obj'].id: card['obj'].name for card in cards}
    for event, status in events:
        if event.object_id not in names:
            obj = db.session.get(CatalogObject, event.object_id)
            if obj:
                names[obj.id] = obj.name
    transaction_type = request.args.get('transaction_type', '')
    origin = request.args.get('origin', '')
    date_from = request.args.get('date_from', '')
    date_to = request.args.get('date_to', '')
    history = [row for row in reversed(history) if
               (not selected_id or row.catalog_object_id == selected_id) and
               (not query or query in names.get(row.catalog_object_id, '').lower()) and
               (not transaction_type or row.transaction_type == transaction_type) and
               (not origin or row.source_type == origin) and
               (not date_from or row.created_at[:10] >= date_from) and
               (not date_to or row.created_at[:10] <= date_to)]
    soldiers = CampaignSoldier.query.filter_by(campaign_id=campaign.id).order_by(CampaignSoldier.name).all()
    allocations = inventory.list_allocations(campaign)
    soldier_names = {soldier.id: soldier.name for soldier in soldiers}
    order_ids = {order.id: order for order in engineering.list_orders(campaign)}
    event_target_names = {}
    for event, status in events:
        order = order_ids.get(event.work_order_id)
        target = db.session.get(CatalogObject, order.target_object_id) if order else None
        event_target_names[event.key] = target.name if target else 'Unknown work order'
    history_by_object = {}
    for row in inventory.transaction_history(campaign):
        history_by_object.setdefault(row.catalog_object_id, []).append(row)
    reversed_ids = {row.reverses_id for rows in history_by_object.values() for row in rows if row.reverses_id is not None}
    return render_template('inventory/index.html', campaign=campaign, tab=tab, cards=shown, all_cards=cards,
                           summary=summary, categories=categories, resource_balances=resource_balances, shortages=shortages, events=events, history=history, history_by_object=history_by_object, reversed_ids=reversed_ids,
                           names=names, soldiers=soldiers, allocations=allocations, soldier_names=soldier_names,
                           order_ids=order_ids, event_target_names=event_target_names, selected_id=selected_id, request_key=uuid4().hex)


@inventory_bp.route('/stock/<int:object_id>', methods=['POST'])
def stock(campaign_id, object_id):
    campaign = _campaign(campaign_id)
    if db.session.get(CatalogObject, object_id) is None:
        abort(404)
    action = request.form.get('action')
    unit = request.form.get('unit', 'item').strip()
    quantity = request.form.get('quantity', '').strip()
    try:
        if action == 'initial':
            inventory.initialize(campaign, object_id, quantity, unit=unit, notes=request.form.get('notes'))
        elif action in ('acquisition', 'consumption', 'disposal', 'correction'):
            if action in ('consumption', 'disposal'):
                amount = Decimal(quantity)
                if not amount.is_finite() or amount <= 0:
                    raise inventory.InventoryError('Enter a positive quantity.')
                quantity = str(-amount)
            inventory.adjust(campaign, object_id, quantity, kind=action, unit=unit,
                             notes=request.form.get('notes'), request_key=request.form.get('request_key') or None)
        else:
            raise inventory.InventoryError('Invalid stock action.')
        flash('Inventory transaction recorded.', 'success')
    except (inventory.InventoryError, InvalidOperation, ValueError) as error:
        flash(str(error) or 'Invalid quantity.', 'danger')
    obj = db.session.get(CatalogObject, object_id)
    kind = db.session.get(CatalogObjectType, obj.type_id) if obj else None
    return _redirect(campaign, tab='resources' if kind and kind.slug in RESOURCE_TYPES else 'equipment', object_id=object_id)


@inventory_bp.route('/transactions/<int:transaction_id>/reverse', methods=['POST'])
def reverse(campaign_id, transaction_id):
    campaign = _campaign(campaign_id)
    try:
        inventory.reverse(campaign, transaction_id, notes=request.form.get('notes'))
        flash('Correction recorded.', 'success')
    except inventory.InventoryError as error:
        flash(str(error), 'danger')
    return _redirect(campaign, tab='history')


@inventory_bp.route('/allocate', methods=['POST'])
def allocate(campaign_id):
    campaign = _campaign(campaign_id)
    object_id = request.form.get('object_id', type=int)
    try:
        inventory.allocate(campaign, request.form.get('soldier_id', type=int), object_id,
                           request.form.get('quantity', '1'))
        flash('Equipment allocated without changing owned stock.', 'success')
    except inventory.InventoryError as error:
        flash(str(error), 'danger')
    return _redirect(campaign, tab='soldiers', object_id=object_id)


@inventory_bp.route('/allocations/<int:allocation_id>/release', methods=['POST'])
def release(campaign_id, allocation_id):
    campaign = _campaign(campaign_id)
    try:
        inventory.release(campaign, allocation_id)
        flash('Equipment returned to available stock.', 'success')
    except inventory.InventoryError as error:
        flash(str(error), 'danger')
    return _redirect(campaign, tab='soldiers')


@inventory_bp.route('/events/<event_key>/review', methods=['POST'])
def review(campaign_id, event_key):
    campaign = _campaign(campaign_id)
    try:
        inventory.review_event(campaign, event_key, request.form.get('decision'),
                               unit=request.form.get('unit') or None, notes=request.form.get('notes'))
        flash('Reconciliation decision recorded.', 'success')
    except inventory.InventoryError as error:
        flash(str(error), 'danger')
    return _redirect(campaign, tab='reconciliation')
