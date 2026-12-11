import pytest

from app.models import CatalogObject
from app.services import planning, strategy
from tests.avenger_helpers import import_real_packs, new_campaign


@pytest.fixture
def real(seeded_db):
    import_real_packs()


def test_strategy_migration_preserves_inventory_and_plans(tmp_path, monkeypatch):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from app import create_app
    from app.extensions import db
    from app.services import inventory
    from app.services.seed import seed_dev

    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'legacy.sqlite3'))
    application = create_app('testing', instance_path=str(tmp_path / 'instance'))
    root = Path(__file__).resolve().parent.parent
    config = Config(str(root / 'migrations/alembic.ini'))
    config.set_main_option('script_location', str(root / 'migrations'))
    with application.app_context():
        command.upgrade(config, 'e10a9c026b11')
        seed_dev()
        import_real_packs()
        campaign = new_campaign('Existing', 'wotc-standard')
        target = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
        plan = planning.save_plan(campaign, name='Existing plan')
        item = planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
        inventory.initialize(campaign, target.id, 0)
        ids = campaign.id, plan.id, item.id, target.id
        db.session.remove()
        command.upgrade(config, 'head')
        with db.engine.connect() as connection:
            assert connection.execute(text('select count(*) from campaign_plans where id=:id'), {'id': ids[1]}).scalar_one() == 1
            assert connection.execute(text('select catalog_object_id from campaign_plan_items where id=:id'), {'id': ids[2]}).scalar_one() == ids[3]
            assert connection.execute(text('select count(*) from inventory_transactions where campaign_id=:id'), {'id': ids[0]}).scalar_one() == 1
            assert connection.execute(text('pragma foreign_key_check')).all() == []
            assert connection.execute(text('pragma integrity_check')).scalar_one() == 'ok'
        db.session.remove()
        db.engine.dispose()


def test_recommendations_are_deterministic_and_campaign_scoped(real):
    first = new_campaign('First', 'wotc-standard')
    second = new_campaign('Second', 'wotc-standard')
    target = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    plan = planning.save_plan(first, name='Science')
    planning.add_item(first, plan, target_type='catalog', object_id=target.id)
    one = strategy.recommend(first)
    assert one and one == strategy.recommend(first)
    assert all('Science:' not in goal for candidate in strategy.recommend(second) for goal in candidate.goals)


def test_feedback_cannot_cross_campaigns(real):
    first = new_campaign('First', 'wotc-standard')
    second = new_campaign('Second', 'wotc-standard')
    candidate = strategy.recommend(first)[0]
    with pytest.raises(strategy.StrategyError, match='another campaign'):
        strategy.set_feedback(second, candidate, 'dismissed')


def test_shared_prerequisite_is_one_recommendation(real):
    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Shared', 'wotc-standard')
    prerequisite = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    relation = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    for number in range(2):
        target = CatalogObject(source_id=prerequisite.source_id, type_id=prerequisite.type_id,
                               template_key=f'SharedTarget{number}', slug=f'shared-target-{number}', name=f'Target {number}')
        db.session.add(target)
        db.session.flush()
        db.session.add(CatalogRelationship(source_pack_id=target.source_id, source_object_id=prerequisite.id,
                       target_object_id=target.id, relationship_type_id=relation.id, sort_order=0))
        plan = planning.save_plan(campaign, name=f'Goal {number}')
        planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    db.session.commit()
    bump_version_for_sources([prerequisite.source_id])
    matching = [candidate for candidate in strategy.recommend(campaign) if candidate.target_id == prerequisite.id and candidate.category == 'research']
    assert len(matching) == 1
    assert len(matching[0].goals) == 2


def test_alternative_research_paths_are_not_claimed_mandatory(real):
    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Alternatives', 'wotc-standard')
    first = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    second = CatalogObject.query.filter_by(template_key='ModularWeapons').first()
    target = CatalogObject(source_id=first.source_id, type_id=first.type_id, template_key='AlternativeTarget', slug='alternative-target', name='Alternative target')
    db.session.add(target)
    db.session.flush()
    relation = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    for obj in (first, second):
        db.session.add(CatalogRelationship(source_pack_id=target.source_id, source_object_id=obj.id,
                       target_object_id=target.id, relationship_type_id=relation.id, group_key='choice', group_logic='OR', sort_order=0))
    db.session.commit()
    bump_version_for_sources([target.source_id])
    plan = planning.save_plan(campaign, name='Alternatives')
    planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    candidate = next(item for item in strategy.recommend(campaign) if item.target_id == target.id)
    assert candidate.alternatives
    assert any(first.name in alt and second.name in alt for alt in candidate.alternatives)
    assert not any(item.target_id in (first.id, second.id) and item.goals for item in strategy.recommend(campaign))


def test_what_if_reports_engineering_changes_without_starting_work(real):
    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType
    from app.services import engineering
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Engineering simulation', 'wotc-standard')
    prerequisite = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    target = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    relation = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    db.session.add(CatalogRelationship(source_pack_id=target.source_id, source_object_id=prerequisite.id,
                   target_object_id=target.id, relationship_type_id=relation.id, sort_order=0))
    db.session.commit()
    bump_version_for_sources([target.source_id])
    order = engineering.create_order(campaign, work_type='manufacturing', target_object_id=target.id)
    result = strategy.what_if_research(campaign, prerequisite.id)
    assert any(change[0] == order.id for change in result['engineering_changes'])
    assert order.progress == 'planned'


def test_lwotc_campaign_does_not_expose_disabled_mod_research(real):
    from app.extensions import db
    from app.models import CatalogObjectType, ContentSource
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Long War', 'lwotc')
    source = ContentSource(slug='advisor-disabled-mod', name='Disabled advisor mod', kind='workshop_mod')
    db.session.add(source)
    db.session.flush()
    kind = CatalogObjectType.query.filter_by(slug='research_project').one()
    project = CatalogObject(source_id=source.id, type_id=kind.id, template_key='ModResearch', slug='mod-research', name='Mod research')
    db.session.add(project)
    db.session.commit()
    bump_version_for_sources([source.id])
    assert project.id not in {candidate.target_id for candidate in strategy.recommend(campaign)}


def test_what_if_reports_direct_changes_without_writing(real):
    from app.extensions import db
    from app.models import CampaignObjectState, CatalogRelationship, CatalogRelationshipType
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Simulation', 'wotc-standard')
    prerequisite = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    target = CatalogObject(source_id=prerequisite.source_id, type_id=prerequisite.type_id,
                           template_key='SimTarget', slug='sim-target', name='Simulation target')
    db.session.add(target)
    db.session.flush()
    relation = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    db.session.add(CatalogRelationship(source_pack_id=target.source_id, source_object_id=prerequisite.id,
                   target_object_id=target.id, relationship_type_id=relation.id, sort_order=0))
    db.session.commit()
    bump_version_for_sources([prerequisite.source_id])
    plan = planning.save_plan(campaign, name='Simulation goal')
    planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    before = CampaignObjectState.query.filter_by(campaign_id=campaign.id).count()
    result = strategy.what_if_research(campaign, prerequisite.id)
    assert any(change[0] == 'Simulation goal' and change[3] == 'satisfied' for change in result['changes'])
    assert CampaignObjectState.query.filter_by(campaign_id=campaign.id).count() == before
    assert result['limitations']


def test_what_if_does_not_commit_pending_changes(real):
    from app.extensions import db

    campaign = new_campaign('Pending edits', 'wotc-standard')
    research = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    original_name = campaign.name
    campaign.name = 'Uncommitted edit'
    strategy.what_if_research(campaign, research.id)
    db.session.rollback()
    assert campaign.name == original_name


def test_squadwide_technology_is_not_reported_as_missing_individual_stock(real):
    import json

    from app.extensions import db
    from app.services import builds, soldiers
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Squad tech', 'wotc-standard')
    weapon = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    attrs = json.loads(weapon.attributes)
    attrs['ownership_model'] = 'squad_wide'
    weapon.attributes = json.dumps(attrs)
    db.session.commit()
    bump_version_for_sources([weapon.source_id])
    build = builds.create_build(campaign, 'weapon', base_object_id=weapon.id, name='Squad build')
    soldier = soldiers.create_soldier(campaign, name='Jane')
    soldiers.assign_build(campaign, soldier, build)
    candidate = next(item for item in strategy.recommend(campaign) if item.action_key == f'inventory:obtain:{weapon.id}')
    assert candidate.readiness == 'unknown'
    assert any('squad-wide' in reason for reason in candidate.unknowns)


def test_soldier_build_stock_unknown_then_shortage_then_sufficient(real):
    from app.services import builds, inventory, soldiers

    campaign = new_campaign('Soldier goal', 'wotc-standard')
    weapon = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    build = builds.create_build(campaign, 'weapon', base_object_id=weapon.id, name='Close build')
    soldier = soldiers.create_soldier(campaign, name='Jane')
    soldiers.assign_build(campaign, soldier, build)
    def candidate():
        return next((item for item in strategy.recommend(campaign) if item.action_key == f'inventory:obtain:{weapon.id}'), None)
    assert candidate().readiness == 'unknown'
    inventory.initialize(campaign, weapon.id, 0)
    assert candidate().readiness == 'blocked'
    inventory.adjust(campaign, weapon.id, 1, kind='acquisition')
    assert candidate() is None


def test_engineering_candidates_link_to_plans_and_keep_unknown_costs(real):
    from app.services import engineering

    campaign = new_campaign('Engineering', 'wotc-standard')
    weapon = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    plan = planning.save_plan(campaign, name='Loadout', priority='high')
    planning.add_item(campaign, plan, target_type='catalog', object_id=weapon.id)
    order = engineering.create_order(campaign, work_type='manufacturing', target_object_id=weapon.id)
    candidate = next(item for item in strategy.recommend(campaign) if item.action_key == f'engineering:work:{order.id}')
    assert any('Loadout' in goal for goal in candidate.goals)
    assert candidate.readiness != 'ready'
    assert candidate.unknowns


def test_cycle_is_not_marked_actionable(real):
    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Cyclic', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    relation = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    db.session.add(CatalogRelationship(source_pack_id=obj.source_id, source_object_id=obj.id,
                   target_object_id=obj.id, relationship_type_id=relation.id, sort_order=0))
    db.session.commit()
    bump_version_for_sources([obj.source_id])
    plan = planning.save_plan(campaign, name='Cycle')
    planning.add_item(campaign, plan, target_type='catalog', object_id=obj.id)
    candidate = next(item for item in strategy.recommend(campaign) if item.target_id == obj.id)
    assert candidate.readiness == 'blocked'
    assert any('Cyclic' in reason for reason in candidate.blockers)


def test_planned_facility_is_advised_without_writes(real):
    from app.services import avenger
    from tests.avenger_helpers import facility_id

    campaign = new_campaign('Infrastructure', 'wotc-standard')
    facility = facility_id(campaign, 'Laboratory')
    avenger.assign_facility(campaign, 'R1C1', facility, build_state='planned')
    recommendations = strategy.recommend(campaign)
    candidate = next(item for item in recommendations if item.action_key.startswith('avenger:construct-R1C1:'))
    assert candidate.readiness != 'actionable'
    assert candidate.unknowns
    assert avenger.get_cell_view(campaign, 'R1C1').build_state == 'planned'


def test_dismissed_recommendation_reappears_after_stock_changes(real):
    from app.services import builds, inventory, soldiers

    campaign = new_campaign('Feedback', 'wotc-standard')
    weapon = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    build = builds.create_build(campaign, 'weapon', base_object_id=weapon.id, name='Build')
    soldier = soldiers.create_soldier(campaign, name='Jane')
    soldiers.assign_build(campaign, soldier, build)
    key = f'inventory:obtain:{weapon.id}'
    original = next(item for item in strategy.recommend(campaign) if item.action_key == key)
    strategy.set_feedback(campaign, original, 'deferred', 'Wait for data')
    assert key not in {item.action_key for item in strategy.recommend(campaign)}
    assert next(item for item in strategy.recommend(campaign, include_dismissed=True) if item.action_key == key).feedback_reason == 'Wait for data'
    inventory.initialize(campaign, weapon.id, 0)
    updated = next(item for item in strategy.recommend(campaign) if item.action_key == key)
    assert updated.readiness == 'blocked' and updated.feedback is None


def test_profile_and_feedback_are_campaign_scoped(real):
    campaign = new_campaign('A', 'wotc-standard')
    target = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    plan = planning.save_plan(campaign, name='Science')
    planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    initial = strategy.recommend(campaign)[0]
    strategy.save_preferences(campaign, profile='research', research=2)
    candidate = strategy.recommend(campaign)[0]
    assert candidate.score > initial.score
    strategy.set_feedback(campaign, candidate, 'dismissed')
    assert candidate.action_key not in {item.action_key for item in strategy.recommend(campaign)}
    assert next(item for item in strategy.recommend(campaign, include_dismissed=True) if item.action_key == candidate.action_key).feedback == 'dismissed'
