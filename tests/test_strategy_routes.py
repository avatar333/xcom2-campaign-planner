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
