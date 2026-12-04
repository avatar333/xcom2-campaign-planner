import pytest

from app.models import CatalogObject
from app.services import engineering
from tests.avenger_helpers import import_real_packs, new_campaign


@pytest.fixture
def real(seeded_db):
    import_real_packs()


def test_create_manufacturing_and_complete_without_inventory(real):
    campaign = new_campaign('Engineering', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    order = engineering.create_order(campaign, work_type='manufacturing', target_object_id=obj.id, quantity=2)
    assert engineering.evaluate_order(campaign, order).readiness in ('blocked', 'unknown')
    engineering.set_progress(campaign, order, 'in_progress')
    engineering.set_progress(campaign, order, 'completed')
    assert engineering.completion_records(campaign)[0].quantity_completed == 2
    assert order.outputs == []


def test_completed_project_satisfies_planning_prerequisite(real):
    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType
    from app.services import planning
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Project', 'wotc-standard')
    project = CatalogObject.query.filter_by(template_key='BattleScanner').first()
    research = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    relation = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    db.session.add(CatalogRelationship(relationship_type_id=relation.id, source_object_id=project.id,
                                      target_object_id=research.id, source_pack_id=research.source_id, sort_order=0))
    db.session.commit()
    bump_version_for_sources([research.source_id])
    plan = planning.save_plan(campaign, name='Engineering')
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=research.id)
    assert any(project.name in text for text in planning.evaluate_item(campaign, item).blockers)
    order = engineering.create_order(campaign, work_type='proving_ground', target_object_id=project.id)
    possible = engineering.evaluate_order(campaign, order).possible_outputs
    assert any(CatalogObject.query.get(output_id).template_key == 'BattleScannerItem' for output_id, _ in possible)
    engineering.set_progress(campaign, order, 'completed')
    assert not any(project.name in text for text in planning.evaluate_item(campaign, item).blockers)


def test_unknown_cost_and_quantity_validation(real):
    campaign = new_campaign('Quantity', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    with pytest.raises(engineering.EngineeringError):
        engineering.create_order(campaign, work_type='manufacturing', target_object_id=obj.id, quantity=0)
    order = engineering.create_order(campaign, work_type='manufacturing', target_object_id=obj.id, quantity=3)
    view = engineering.evaluate_order(campaign, order)
    assert view.unknown and view.readiness != 'ready'
    with pytest.raises(engineering.EngineeringError):
        engineering.set_progress(campaign, order, 'completed', quantity_completed=2)
    engineering.update_order(campaign, order, priority=2, sort_order=4, notes='next')
    assert (order.priority, order.sort_order, order.notes) == (2, 4, 'next')


def test_result_recorded_not_invented(real):
    campaign = new_campaign('Random', 'wotc-standard')
    project = CatalogObject.query.filter_by(template_key='BattleScanner').first()
    output = CatalogObject.query.filter_by(template_key='BattleScannerItem').first()
    order = engineering.create_order(campaign, work_type='proving_ground', target_object_id=project.id)
    engineering.set_progress(campaign, order, 'completed')
    assert engineering.completion_records(campaign)[0].outputs == ()
    engineering.record_outcome(campaign, order, object_id=output.id, quantity=1)
    assert engineering.completion_records(campaign)[0].outputs == ((output.id, 1),)


def test_upgrade_validates_built_facility_and_prevents_duplicates(real):
    import json

    from app.extensions import db
    from app.models import CampaignAvengerCell, CatalogObjectType, ContentSource
    from app.services import avenger
    from app.services.effective_catalog import bump_version_for_sources
    from tests.avenger_helpers import facility_id

    campaign = new_campaign('Upgrade', 'wotc-standard')
    facility = facility_id(campaign, 'Laboratory')
    avenger.assign_facility(campaign, 'R1C1', facility, build_state='planned')
    cell = CampaignAvengerCell.query.filter_by(campaign_id=campaign.id, coordinate='R1C1').one()
    source = ContentSource.query.filter_by(slug='xcom2-base').one()
    kind = CatalogObjectType.query.filter_by(slug='facility_upgrade').one()
    key = db.session.get(CatalogObject, facility).template_key
    upgrade = CatalogObject(source_id=source.id, type_id=kind.id, template_key='TestUpgrade', slug='test-upgrade',
                            name='Upgrade', attributes=json.dumps({'facility_template_keys': [key], 'repeatable': False}))
    db.session.add(upgrade)
    db.session.commit()
    bump_version_for_sources([source.id])
    with pytest.raises(engineering.EngineeringError, match='built facility'):
        engineering.create_order(campaign, work_type='facility_upgrade', target_object_id=upgrade.id, cell_id=cell.id)
    avenger.set_build_state(campaign, 'R1C1', 'built')
    order = engineering.create_order(campaign, work_type='facility_upgrade', target_object_id=upgrade.id, cell_id=cell.id)
    with pytest.raises(engineering.EngineeringError, match='already recorded'):
        engineering.create_order(campaign, work_type='facility_upgrade', target_object_id=upgrade.id, cell_id=cell.id)
    engineering.set_progress(campaign, order, 'completed')
    assert order.target_object_id in engineering.completed_project_ids(campaign)
    avenger.assign_facility(campaign, 'R1C1', facility_id(campaign, 'Workshop'), build_state='built')
    assert order.target_object_id not in engineering.completed_project_ids(campaign)
    assert any('original facility' in reason for reason in engineering.evaluate_order(campaign, order).blockers)
    with pytest.raises(engineering.EngineeringError, match='cannot be deleted'):
        engineering.delete_order(campaign, order)


def test_invalid_transitions_do_not_mutate_work_or_facility(real):
    from app.models import CampaignAvengerCell
    from app.services import avenger
    from tests.avenger_helpers import facility_id

    campaign = new_campaign('Transitions', 'wotc-standard')
    facility = facility_id(campaign, 'Laboratory')
    avenger.assign_facility(campaign, 'R1C1', facility, build_state='planned')
    cell = CampaignAvengerCell.query.filter_by(campaign_id=campaign.id, coordinate='R1C1').one()
    order = engineering.create_order(campaign, work_type='facility_construction', target_object_id=facility, cell_id=cell.id)
    with pytest.raises(engineering.EngineeringError):
        engineering.set_progress(campaign, order, 'completed', quantity_completed=0)
    assert cell.build_state == 'planned' and order.progress == 'planned'
    avenger.set_build_state(campaign, 'R1C1', 'built')
    with pytest.raises(engineering.EngineeringError):
        engineering.set_progress(campaign, order, 'in_progress')
    assert cell.build_state == 'built' and order.progress == 'planned'
    engineering.set_progress(campaign, order, 'completed')
    with pytest.raises(engineering.EngineeringError):
        engineering.set_progress(campaign, order, 'planned')


def test_grid_changes_drive_work_view_without_overwriting_cancelled_order(real):
    from app.models import CampaignAvengerCell
    from app.services import avenger
    from tests.avenger_helpers import facility_id

    campaign = new_campaign('Grid state', 'wotc-standard')
    facility = facility_id(campaign, 'Laboratory')
    avenger.assign_facility(campaign, 'R1C1', facility, build_state='planned')
    cell = CampaignAvengerCell.query.filter_by(campaign_id=campaign.id, coordinate='R1C1').one()
    order = engineering.create_order(campaign, work_type='facility_construction', target_object_id=facility, cell_id=cell.id)
    avenger.set_build_state(campaign, 'R1C1', 'constructing')
    assert engineering.evaluate_order(campaign, order).progress == 'in_progress'
    engineering.set_progress(campaign, order, 'cancelled')
    avenger.set_build_state(campaign, 'R1C1', 'built')
    assert engineering.evaluate_order(campaign, order).progress == 'cancelled'


def test_construction_readiness_respects_room_state(real):
    from app.models import CampaignAvengerCell
    from app.services import avenger
    from tests.avenger_helpers import facility_id, room_id

    campaign = new_campaign('Blocked room', 'wotc-standard')
    facility = facility_id(campaign, 'Laboratory')
    avenger.set_room_state(campaign, 'R1C1', room_id(campaign, 'Alien Debris'))
    avenger.assign_facility(campaign, 'R1C1', facility, build_state='planned')
    cell = CampaignAvengerCell.query.filter_by(campaign_id=campaign.id, coordinate='R1C1').one()
    order = engineering.create_order(campaign, work_type='facility_construction', target_object_id=facility, cell_id=cell.id)
    result = engineering.evaluate_order(campaign, order)
    assert result.readiness == 'blocked'
    assert any('Alien Debris' in reason for reason in result.blockers)


def test_excavation_uses_cleared_catalog_state(real):
    from app.models import CampaignAvengerCell
    from app.services import avenger
    from tests.avenger_helpers import room_id

    campaign = new_campaign('Excavation', 'wotc-standard')
    debris = room_id(campaign, 'Alien Debris')
    cleared = room_id(campaign, 'Empty / Cleared')
    avenger.set_room_state(campaign, 'R1C1', debris)
    cell = CampaignAvengerCell.query.filter_by(campaign_id=campaign.id, coordinate='R1C1').one()
    order = engineering.create_order(campaign, work_type='excavation', target_object_id=cleared, cell_id=cell.id)
    engineering.set_progress(campaign, order, 'completed')
    assert cell.room_state_object_id == cleared


def test_disabled_mod_preserves_work_order(real):
    from app.models import ContentSource
    from app.services import campaign_sources
    from tests.avenger_helpers import attach_source

    campaign = new_campaign('Mod', 'wotc-standard')
    source = ContentSource.query.filter_by(slug='lwotc').one()
    attach_source(campaign, 'lwotc')
    from app.extensions import db
    from app.models import CatalogObjectType
    from app.services.effective_catalog import bump_version_for_sources
    weapon_type = CatalogObjectType.query.filter_by(slug='weapon').one()
    target = CatalogObject(source_id=source.id, type_id=weapon_type.id, template_key='TestModWeapon', slug='test-mod-weapon', name='Mod Weapon')
    db.session.add(target)
    db.session.commit()
    bump_version_for_sources([source.id])
    order = engineering.create_order(campaign, work_type='manufacturing', target_object_id=target.id)
    campaign_sources.set_source_enabled(campaign, source, False)
    assert engineering.get_order(campaign, order.id).target_object_id == target.id
    assert engineering.evaluate_order(campaign, order).readiness == 'missing_content'
    assert engineering.list_orders(campaign, target_object_id=target.id) == [order]


def test_catalog_production_semantics_and_cost(real):
    import json

    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Semantics', 'wotc-standard')
    weapon = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    material = CatalogObject.query.filter_by(template_key='CorpseAdventTrooper').first()
    weapon.attributes = json.dumps({'production_scope': 'individual', 'repeatable': True, 'production_mode': 'timed', 'duration': 4, 'cost_basis': 'per_unit', 'cost_known': True})
    relation = CatalogRelationshipType.query.filter_by(slug='requires_resource').one()
    db.session.add(CatalogRelationship(relationship_type_id=relation.id, source_object_id=material.id,
                                       target_object_id=weapon.id, source_pack_id=weapon.source_id, amount=2, sort_order=0))
    db.session.commit()
    bump_version_for_sources([weapon.source_id])
    order = engineering.create_order(campaign, work_type='manufacturing', target_object_id=weapon.id, quantity=3)
    evaluation = engineering.evaluate_order(campaign, order)
    assert evaluation.production_semantics['production_mode'] == 'timed'
    assert evaluation.production_semantics['duration'] == 4
    assert any(cost.object_id == material.id and cost.total == 6 for cost in evaluation.materials)
    assert evaluation.readiness != 'ready'


def test_resource_alternatives_do_not_appear_mandatory(real):
    import json

    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Alternatives', 'wotc-standard')
    weapon = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    resources = [CatalogObject.query.filter_by(template_key=key).first() for key in ('CorpseSectoid', 'CorpseMuton')]
    weapon.attributes = json.dumps({'cost_basis': 'per_unit', 'cost_known': True})
    relation = CatalogRelationshipType.query.filter_by(slug='requires_resource').one()
    for resource in resources:
        db.session.add(CatalogRelationship(relationship_type_id=relation.id, source_object_id=resource.id,
                       target_object_id=weapon.id, source_pack_id=weapon.source_id, amount=2,
                       group_key='cost-choice', group_logic='OR', sort_order=0))
    db.session.commit()
    bump_version_for_sources([weapon.source_id])
    order = engineering.create_order(campaign, work_type='manufacturing', target_object_id=weapon.id)
    costs = engineering.evaluate_order(campaign, order).materials
    assert {cost.object_id for cost in costs} == {resource.id for resource in resources}
    assert all(cost.alternative for cost in costs)


def test_squad_wide_nonrepeatable_instant_production(real):
    import json

    from app.extensions import db
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Squad', 'wotc-standard')
    weapon = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    weapon.attributes = json.dumps({'production_scope': 'squad_wide', 'repeatable': False, 'production_mode': 'instant'})
    db.session.commit()
    bump_version_for_sources([weapon.source_id])
    with pytest.raises(engineering.EngineeringError):
        engineering.create_order(campaign, work_type='manufacturing', target_object_id=weapon.id, quantity=2)
    order = engineering.create_order(campaign, work_type='manufacturing', target_object_id=weapon.id)
    assert engineering.evaluate_order(campaign, order).production_semantics['production_mode'] == 'instant'
    with pytest.raises(engineering.EngineeringError):
        engineering.create_order(campaign, work_type='manufacturing', target_object_id=weapon.id)


def test_migration_preserves_phase8_campaign_and_build_data(tmp_path, monkeypatch):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from app import create_app
    from app.extensions import db
    from app.services import builds, planning, soldiers
    from app.services.seed import seed_dev

    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'phase8.sqlite3'))
    application = create_app('testing', instance_path=str(tmp_path / 'instance'))
    root = Path(__file__).resolve().parent.parent
    config = Config(str(root / 'migrations/alembic.ini'))
    config.set_main_option('script_location', str(root / 'migrations'))
    with application.app_context():
        command.upgrade(config, 'c82a1008f237')
        seed_dev()
        import_real_packs()
        campaign = new_campaign('Existing', 'wotc-standard')
        weapon = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
        build = builds.create_build(campaign, 'weapon', base_object_id=weapon.id, name='Existing build')
        soldier = soldiers.create_soldier(campaign, name='Existing soldier')
        soldiers.assign_build(campaign, soldier, build)
        plan = planning.save_plan(campaign, name='Existing plan')
        item = planning.add_item(campaign, plan, target_type='build', build_id=build.id)
        ids = campaign.id, build.id, soldier.id, plan.id, item.id
        db.session.remove()
        command.upgrade(config, 'd39a091a1200')
        with db.engine.connect() as connection:
            assert connection.execute(text('SELECT campaign_id, name FROM campaign_plans WHERE id = :id'), {'id': ids[3]}).one() == (ids[0], 'Existing plan')
            assert connection.execute(text('SELECT build_template_id FROM campaign_plan_items WHERE id = :id'), {'id': ids[4]}).scalar_one() == ids[1]
            assert connection.execute(text('SELECT build_id FROM campaign_soldier_builds WHERE soldier_id = :id'), {'id': ids[2]}).scalar_one() == ids[1]
            assert connection.execute(text('PRAGMA foreign_key_check')).all() == []
            assert connection.execute(text('PRAGMA integrity_check')).scalar_one() == 'ok'
        with pytest.raises(RuntimeError, match='restore a backup'):
            command.downgrade(config, 'c82a1008f237')
        with db.engine.connect() as connection:
            assert connection.execute(text('SELECT version_num FROM alembic_version')).scalar_one() == 'd39a091a1200'
            assert connection.execute(text('SELECT count(*) FROM campaign_plans WHERE id = :id'), {'id': ids[3]}).scalar_one() == 1
        db.session.remove()
        db.engine.dispose()


def test_rulesets_have_independent_project_completion(real):
    from app.services import planning

    standard = new_campaign('Standard', 'wotc-standard')
    long_war = new_campaign('Long War', 'lwotc')
    project = CatalogObject.query.filter_by(template_key='BattleScanner').first()
    order = engineering.create_order(standard, work_type='proving_ground', target_object_id=project.id)
    engineering.set_progress(standard, order, 'completed')
    assert project.id in engineering.completed_project_ids(standard)
    assert project.id not in engineering.completed_project_ids(long_war)
    assert engineering.list_orders(long_war) == []
    plan = planning.save_plan(long_war, name='Other campaign')
    item = planning.add_item(long_war, plan, target_type='catalog', object_id=project.id)
    assert planning.evaluate_item(long_war, item).readiness != 'satisfied'


def test_campaign_isolation(real):
    first = new_campaign('A', 'wotc-standard')
    second = new_campaign('B', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    order = engineering.create_order(first, work_type='manufacturing', target_object_id=obj.id)
    assert engineering.list_orders(second) == []
    with pytest.raises(engineering.EngineeringError):
        engineering.set_progress(second, order, 'completed')


def test_facility_construction_tracks_grid(real):
    from app.models import CampaignAvengerCell
    from app.services import avenger
    from tests.avenger_helpers import facility_id

    campaign = new_campaign('Avenger', 'wotc-standard')
    facility = facility_id(campaign, 'Laboratory')
    avenger.assign_facility(campaign, 'R1C1', facility, build_state='planned')
    cell = CampaignAvengerCell.query.filter_by(campaign_id=campaign.id, coordinate='R1C1').one()
    order = engineering.create_order(campaign, work_type='facility_construction', target_object_id=facility, cell_id=cell.id)
    engineering.set_progress(campaign, order, 'completed')
    assert cell.build_state == 'built'
    assert engineering.evaluate_order(campaign, order).progress == 'completed'
