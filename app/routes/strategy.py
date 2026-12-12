from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from app.extensions import db
from app.models import CampaignPlan, CampaignPlanItem, CatalogObject
from app.repositories import campaigns as campaigns_repo
from app.services import planning, strategy
from app.services.campaign_context import get_active_campaign, set_active_campaign
from app.services.dependency_index import DependencyIndex

strategy_bp = Blueprint('strategy', __name__)


def _campaign(campaign_id):
    campaign = campaigns_repo.get_campaign(campaign_id)
    if campaign is None:
        abort(404)
    set_active_campaign(campaign.id)
    return campaign


def _candidate(campaign, action_key):
    candidate = next((item for item in strategy.recommend(campaign, include_dismissed=True) if item.action_key == action_key), None)
    if candidate is None:
        raise strategy.StrategyError('Recommendation is no longer available; refresh the dashboard.')
    return candidate


def _redirect(campaign, **params):
    return redirect(url_for('strategy.index', campaign_id=campaign.id, **params))


def _catalog_target(candidate):
    if candidate.category == 'engineering' and ':work:' in candidate.action_key:
        from app.models import EngineeringWorkOrder
        order = db.session.get(EngineeringWorkOrder, candidate.target_id)
        return order.target_object_id if order and order.campaign_id == candidate.campaign_id else None
    return candidate.target_id


@strategy_bp.route('/strategy/')
def landing():
    campaign = get_active_campaign()
    if campaign is None:
        return render_template('strategy/no_campaign.html')
    return redirect(url_for('strategy.index', campaign_id=campaign.id))


@strategy_bp.route('/campaigns/<int:campaign_id>/strategy/')
def index(campaign_id):
    campaign = _campaign(campaign_id)
    context = strategy.context(campaign)
    include = request.args.get('show') == 'all'
    candidates = strategy.recommend(campaign, include_dismissed=include, snapshot=context)
    visible = [candidate for candidate in candidates if candidate.feedback not in ('dismissed', 'deferred')]
    ranked = visible
    ranks = {candidate.action_key: position for position, candidate in enumerate(ranked, 1)}
    category = request.args.get('category', '')
    if category == 'blocked':
        shown = [candidate for candidate in candidates if candidate.readiness in ('blocked', 'missing_content', 'unknown')]
    elif category:
        shown = [candidate for candidate in candidates if candidate.category == category]
    else:
        shown = list(candidates)
    index = DependencyIndex(campaign)
    cards = []
    for candidate in shown:
        object_id = _catalog_target(candidate)
        obj = db.session.get(CatalogObject, object_id) if object_id else None
        winner = index.winner_of(object_id) if object_id else None
        cards.append({'candidate': candidate, 'object': obj, 'available': winner is not None, 'object_id': object_id,
                      'rank': ranks.get(candidate.action_key)})
    active_goal_count = sum(1 for plan, evaluations in context.plans for evaluation in evaluations
                            if evaluation.item.intent_state not in ('completed', 'cancelled'))
    return render_template('strategy/index.html', campaign=campaign, context=context, cards=cards,
                           active_goal_count=active_goal_count, all_candidates=visible, category=category, show_all=include,
                           profiles=strategy.PROFILES, weights=dict(context.weights),
                           plans=CampaignPlan.query.filter_by(campaign_id=campaign.id, status='active').order_by(CampaignPlan.name).all())


@strategy_bp.route('/campaigns/<int:campaign_id>/strategy/preferences', methods=['POST'])
def preferences(campaign_id):
    campaign = _campaign(campaign_id)
    try:
        values = {name: int(request.form.get(name, '0')) for name in strategy.WEIGHTS}
        if request.form.get('reset') == '1':
            values = {name: 0 for name in strategy.WEIGHTS}
        strategy.save_preferences(campaign, profile=request.form.get('profile', 'balanced'), **values)
        flash('Strategy preferences saved for this campaign.', 'success')
    except (ValueError, strategy.StrategyError) as error:
        flash(str(error), 'danger')
    return _redirect(campaign)


@strategy_bp.route('/campaigns/<int:campaign_id>/strategy/feedback', methods=['POST'])
def feedback(campaign_id):
    campaign = _campaign(campaign_id)
    action_key = request.form.get('action_key', '')
    try:
        if request.form.get('disposition') == 'restore':
            strategy.restore_feedback(campaign, action_key)
        else:
            candidate = _candidate(campaign, action_key)
            if request.form.get('fingerprint') != candidate.fingerprint:
                raise strategy.StrategyError('Recommendation changed; review it again.')
            strategy.set_feedback(campaign, candidate, request.form.get('disposition'), request.form.get('reason'))
        flash('Recommendation feedback updated.', 'success')
    except strategy.StrategyError as error:
        flash(str(error), 'danger')
    return _redirect(campaign, show='all')


@strategy_bp.route('/campaigns/<int:campaign_id>/strategy/compare', methods=['POST'])
def compare(campaign_id):
    campaign = _campaign(campaign_id)
    keys = list(dict.fromkeys(request.form.getlist('action_key')))
    if len(keys) < 2 or len(keys) > 5:
        flash('Choose between two and five recommendations to compare.', 'warning')
        return _redirect(campaign)
    lookup = {item.action_key: item for item in strategy.recommend(campaign)}
    if any(key not in lookup for key in keys):
        flash('A selected recommendation is no longer available; refresh and compare again.', 'warning')
        return _redirect(campaign)
    return render_template('strategy/compare.html', campaign=campaign, candidates=[lookup[key] for key in keys])


@strategy_bp.route('/campaigns/<int:campaign_id>/strategy/what-if/<int:object_id>')
def what_if(campaign_id, object_id):
    campaign = _campaign(campaign_id)
    try:
        result = strategy.what_if_research(campaign, object_id)
    except strategy.StrategyError as error:
        flash(str(error), 'danger')
        return _redirect(campaign)
    obj = db.session.get(CatalogObject, result['object_id'])
    return render_template('strategy/what_if.html', campaign=campaign, obj=obj, result=result)


@strategy_bp.route('/campaigns/<int:campaign_id>/strategy/add-to-plan', methods=['POST'])
def add_to_plan(campaign_id):
    campaign = _campaign(campaign_id)
    try:
        candidate = _candidate(campaign, request.form.get('action_key', ''))
    except strategy.StrategyError as error:
        flash(str(error), 'warning')
        return _redirect(campaign)
    if request.form.get('fingerprint') != candidate.fingerprint:
        flash('Recommendation changed; review it again.', 'warning')
        return _redirect(campaign)
    plan_id = request.form.get('plan_id', type=int)
    plan = CampaignPlan.query.filter_by(id=plan_id, campaign_id=campaign.id, status='active').first()
    if plan is None:
        abort(404)
    object_id = _catalog_target(candidate)
    if object_id is None or db.session.get(CatalogObject, object_id) is None:
        flash('This recommendation has no available catalog target.', 'warning')
        return _redirect(campaign)
    index = DependencyIndex(campaign)
    winner = index.winner_of(object_id)
    existing = next((item for item in CampaignPlanItem.query.filter_by(campaign_id=campaign.id, plan_id=plan.id).all()
                     if item.catalog_object_id is not None and item.intent_state != 'cancelled'
                     and (item.catalog_object_id == object_id or (winner is not None and index.winner_of(item.catalog_object_id) == winner))), None)
    if existing:
        flash('This objective already exists in the selected plan.', 'warning')
    else:
        try:
            planning.add_item(campaign, plan, target_type='catalog', object_id=object_id)
            flash('Objective added to the selected plan.', 'success')
        except planning.PlanningError as error:
            flash(str(error), 'danger')
    return redirect(url_for('planning.index', _anchor=f'plan-{plan.id}'))
