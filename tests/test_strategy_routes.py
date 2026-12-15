import pytest

from app.models import CatalogObject
from app.services import planning, strategy
from tests.avenger_helpers import import_real_packs, new_campaign


@pytest.fixture
def real(seeded_db):
    import_real_packs()


def test_strategy_no_campaign_and_selection(client, real):
    response = client.get('/strategy/')
    assert response.status_code == 200 and b'No active campaign' in response.data
    campaign = new_campaign('Selected', 'wotc-standard')
    with client.session_transaction() as session:
        session['active_campaign_id'] = campaign.id
    response = client.get('/strategy/')
    assert response.status_code == 302 and f'/campaigns/{campaign.id}/strategy/' in response.location


def test_strategy_dashboard_and_preferences(client, real):
    campaign = new_campaign('Advisor', 'wotc-standard')
    target = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    plan = planning.save_plan(campaign, name='Science')
    planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    path = f'/campaigns/{campaign.id}/strategy/'
    response = client.get(path)
    assert response.status_code == 200 and b'Strategy & Campaign Advisor' in response.data
    assert b'Science' in response.data and b'Show Requirements' in response.data
    response = client.post(path + 'preferences', data={'profile': 'research', 'research': '2'})
    assert response.status_code == 302 and strategy.context(campaign).profile == 'research'


def test_dismissal_survives_reload_isolated_and_restored(client, real):
    first = new_campaign('Dismiss A', 'wotc-standard')
    second = new_campaign('Dismiss B', 'wotc-standard')
    candidate = strategy.recommend(first)[0]
    path = f'/campaigns/{first.id}/strategy/'
    payload = {'action_key': candidate.action_key, 'fingerprint': candidate.fingerprint, 'disposition': 'dismissed'}
    assert client.post(path + 'feedback', data=payload).status_code == 302
    assert candidate.action_key not in {item.action_key for item in strategy.recommend(first)}
    assert candidate.action_key in {item.action_key for item in strategy.recommend(second)}
    assert client.get(path).status_code == 200
    assert candidate.action_key not in {item.action_key for item in strategy.recommend(first)}
    assert client.post(path + 'feedback', data={'action_key': candidate.action_key, 'disposition': 'restore'}).status_code == 302
    assert client.get(path).status_code == 200
    assert candidate.action_key in {item.action_key for item in strategy.recommend(first)}


def test_strategy_post_csrf_is_required(app, client, real):
    campaign = new_campaign('CSRF', 'wotc-standard')
    app.config['WTF_CSRF_ENABLED'] = True
    response = client.post(f'/campaigns/{campaign.id}/strategy/preferences', data={'profile': 'research'})
    assert response.status_code == 400
    assert strategy.context(campaign).profile == 'balanced'


def test_profile_changes_only_current_campaign(client, real):
    first = new_campaign('Profile A', 'wotc-standard')
    second = new_campaign('Profile B', 'wotc-standard')
    path = f'/campaigns/{first.id}/strategy/preferences'
    assert client.post(path, data={'profile': 'research', 'research': 2}).status_code == 302
    assert strategy.context(first).profile == 'research'
    assert strategy.context(second).profile == 'balanced'
    assert client.post(path, data={'profile': 'research', 'reset': '1'}).status_code == 302
    assert dict(strategy.context(first).weights)['research'] == 0


def test_profile_changes_rank_without_changing_fact_readiness(client, real):
    campaign = new_campaign('Ranking', 'wotc-standard')
    before = {candidate.action_key: candidate for candidate in strategy.recommend(campaign)}
    assert client.post(f'/campaigns/{campaign.id}/strategy/preferences', data={'profile': 'research', 'research': 2}).status_code == 302
    after = {candidate.action_key: candidate for candidate in strategy.recommend(campaign)}
    keys = [key for key in before if before[key].category == 'research']
    assert keys and all(after[key].score > before[key].score for key in keys)
    assert all(after[key].readiness == before[key].readiness and after[key].blockers == before[key].blockers for key in keys)


def test_compare_engineering_cost_units_and_unknown(client, real):
    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType
    from app.services import engineering
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Comparison costs', 'wotc-standard')
    source = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    supplies = CatalogObject.query.filter_by(template_key='Supplies').first()
    relation = CatalogRelationshipType.query.filter_by(slug='requires_resource').one()
    targets = []
    for number, amount, unit in ((1, 3, 'item'), (2, 7, 'item'), (3, None, None)):
        obj = CatalogObject(source_id=source.source_id, type_id=source.type_id, template_key=f'CompareCost{number}', slug=f'compare-cost-{number}', name=f'Cost item {number}')
        db.session.add(obj)
        db.session.flush()
        db.session.add(CatalogRelationship(source_pack_id=obj.source_id, source_object_id=supplies.id, target_object_id=obj.id,
                       relationship_type_id=relation.id, amount=amount, unit=unit, sort_order=0))
        targets.append(obj)
    db.session.commit()
    bump_version_for_sources([source.source_id])
    orders = [engineering.create_order(campaign, work_type='manufacturing', target_object_id=obj.id) for obj in targets]
    keys = [f'engineering:work:{order.id}' for order in orders]
    response = client.post(f'/campaigns/{campaign.id}/strategy/compare', data={'action_key': keys})
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert f'Material #{supplies.id}: 3.0 item' in html
    assert f'Material #{supplies.id}: 7.0 item' in html
    assert f'Material #{supplies.id}: unknown units' in html
    assert 'not tracked' in html


def test_compare_nested_alternatives_match_resolver(client, real):
    from app.extensions import db
    from app.models import (
        CatalogPrerequisiteGroup,
        CatalogPrerequisiteGroupMember,
        CatalogRelationshipType,
    )
    from app.services import research
    from app.services.dependency_index import DependencyIndex
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Nested comparison', 'wotc-standard')
    basis = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    leaves = []
    for label in 'ABCD':
        obj = CatalogObject(source_id=basis.source_id, type_id=basis.type_id, template_key=f'CompareLeaf{label}', slug=f'compare-leaf-{label.lower()}', name=f'Branch {label}')
        db.session.add(obj)
        leaves.append(obj)
    target = CatalogObject(source_id=basis.source_id, type_id=basis.type_id, template_key='CompareNestedTarget', slug='compare-nested-target', name='Nested target')
    db.session.add(target)
    db.session.flush()
    kind = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    root = CatalogPrerequisiteGroup(target_object_id=target.id, logic='OR', relationship_type_id=kind.id, source_pack_id=target.source_id)
    db.session.add(root)
    db.session.flush()
    for number, pair in enumerate((leaves[:2], leaves[2:])):
        branch = CatalogPrerequisiteGroup(target_object_id=target.id, parent_group_id=root.id, logic='AND', relationship_type_id=kind.id, source_pack_id=target.source_id)
        db.session.add(branch)
        db.session.flush()
        db.session.add(CatalogPrerequisiteGroupMember(group_id=root.id, child_group_id=branch.id, sort_order=number))
        for obj in pair:
            db.session.add(CatalogPrerequisiteGroupMember(group_id=branch.id, catalog_object_id=obj.id))
    db.session.commit()
    bump_version_for_sources([target.source_id])
    plan = planning.save_plan(campaign, name='Nested goal')
    planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    candidates = strategy.recommend(campaign)
    target_candidate = next(item for item in candidates if item.target_id == target.id)
    assert '(Branch A and Branch B) or (Branch C and Branch D)' in target_candidate.alternatives[0]
    other = next(item for item in candidates if item.action_key != target_candidate.action_key)
    path = f'/campaigns/{campaign.id}/strategy/compare'
    response = client.post(path, data={'action_key': [target_candidate.action_key, other.action_key]})
    assert b'(Branch A and Branch B) or (Branch C and Branch D)' in response.data
    research.complete_research(campaign, leaves[0].id)
    research.complete_research(campaign, leaves[1].id)
    index = DependencyIndex(campaign, include_missing_requirements=True)
    assert planning._object_evaluation(index, target.id)[0] == 'ready'
    candidate = next(item for item in strategy.recommend(campaign) if item.target_id == target.id)
    assert not candidate.alternatives and candidate.readiness == 'ready'


def test_feedback_and_compare(client, real):
    campaign = new_campaign('Advice', 'wotc-standard')
    candidates = strategy.recommend(campaign)
    assert len(candidates) >= 2
    path = f'/campaigns/{campaign.id}/strategy/'
    response = client.post(path + 'compare', data={'action_key': [candidates[0].action_key, candidates[1].action_key]})
    assert response.status_code == 200 and b'Compare Recommendations' in response.data
    candidate = candidates[0]
    response = client.post(path + 'feedback', data={'action_key': candidate.action_key, 'fingerprint': candidate.fingerprint, 'disposition': 'dismissed'})
    assert response.status_code == 302
    assert candidate.action_key not in {item.action_key for item in strategy.recommend(campaign)}
    assert client.post(path + 'feedback', data={'action_key': candidate.action_key, 'disposition': 'restore'}).status_code == 302
    assert candidate.action_key in {item.action_key for item in strategy.recommend(campaign)}


def test_stale_feedback_and_plan_add_do_not_modify_data(client, real):
    from app.models import CampaignPlanItem
    from app.services import research

    campaign = new_campaign('Stale', 'wotc-standard')
    plan = planning.save_plan(campaign, name='Goal')
    candidate = next(item for item in strategy.recommend(campaign) if item.category == 'research')
    research.complete_research(campaign, candidate.target_id)
    url = f'/campaigns/{campaign.id}/strategy/'
    data = {'action_key': candidate.action_key, 'fingerprint': candidate.fingerprint, 'plan_id': plan.id}
    response = client.post(url + 'add-to-plan', data=data)
    assert response.status_code in (302, 404)
    assert CampaignPlanItem.query.filter_by(plan_id=plan.id).count() == 0


def test_strategy_missing_source_is_visible_without_broken_graph_link(client, real):
    from app.extensions import db
    from app.models import CatalogObjectType, ContentSource

    campaign = new_campaign('Missing mod', 'wotc-standard')
    source = ContentSource.query.filter_by(slug='lwotc').one()
    kind = CatalogObjectType.query.filter_by(slug='research_project').one()
    obj = CatalogObject(source_id=source.id, type_id=kind.id, template_key='StrategyMissing', slug='strategy-missing', name='Missing Mod Research')
    db.session.add(obj)
    db.session.commit()
    plan = planning.save_plan(campaign, name='Missing goal')
    planning.add_item(campaign, plan, target_type='catalog', object_id=obj.id)
    page = client.get(f'/campaigns/{campaign.id}/strategy/').get_data(as_text=True)
    assert 'Missing Mod Research' in page and 'Missing Content' in page
    assert 'Content unavailable in this campaign' in page


def test_strategy_handles_special_characters(client, real):
    from app.extensions import db
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Safe rendering', 'wotc-standard')
    source = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    obj = CatalogObject(source_id=source.source_id, type_id=source.type_id, template_key='StrategyEscape',
                        slug='strategy-escape', name='Research "</script><script>alert(1)</script>')
    db.session.add(obj)
    db.session.commit()
    bump_version_for_sources([obj.source_id])
    response = client.get(f'/campaigns/{campaign.id}/strategy/')
    assert response.status_code == 200
    assert b'</script><script>alert(1)</script>' not in response.data
    assert b'&lt;/script&gt;' in response.data


def test_what_if_and_plan_add_is_scoped(client, real):
    first = new_campaign('First', 'wotc-standard')
    second = new_campaign('Second', 'wotc-standard')
    plan = planning.save_plan(first, name='Goal')
    other = planning.save_plan(second, name='Private')
    candidate = next(item for item in strategy.recommend(first) if item.category == 'research')
    path = f'/campaigns/{first.id}/strategy/'
    assert b'Simulation Only' in client.get(path + f'what-if/{candidate.target_id}').data
    data = {'action_key': candidate.action_key, 'fingerprint': candidate.fingerprint, 'plan_id': other.id}
    assert client.post(path + 'add-to-plan', data=data).status_code == 404
    data['plan_id'] = plan.id
    assert client.post(path + 'add-to-plan', data=data).status_code == 302
    assert len(plan.items) == 1
    candidate = next(item for item in strategy.recommend(first) if item.action_key == candidate.action_key)
    data['fingerprint'] = candidate.fingerprint
    response = client.post(path + 'add-to-plan', data=data, follow_redirects=True)
    assert b'already exists' in response.data
    assert len(plan.items) == 1
