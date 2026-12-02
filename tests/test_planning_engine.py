import pytest

from app.models import CampaignPlan, CampaignPlanItem, CatalogObject
from app.services import planning, research
from tests.avenger_helpers import import_real_packs, new_campaign


@pytest.fixture
def real(seeded_db):
    import_real_packs()


def test_plan_crud_and_manual_objective(client, real):
    campaign = new_campaign('Planning', 'wotc-standard')
    with client.session_transaction() as session:
        session['active_campaign_id'] = campaign.id
    assert client.post('/planning/plans/save', data={'name': 'Transition'}).status_code == 302
    plan = CampaignPlan.query.filter_by(campaign_id=campaign.id).one()
    assert client.post(f'/planning/plans/{plan.id}/items', data={'target_type': 'manual', 'description': 'Save supplies'}).status_code == 302
    response = client.get('/planning/')
    assert response.status_code == 200
    assert b'Transition' in response.data and b'Save supplies' in response.data
    assert CampaignPlanItem.query.filter_by(plan_id=plan.id).count() == 1


def test_research_changes_plan_readiness(real):
    campaign = new_campaign('Research', 'wotc-standard')
    plan = planning.save_plan(campaign, name='Science')
    project = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=project.id)
    before = planning.evaluate_item(campaign, item)
    assert before.readiness in ('ready', 'blocked', 'unknown')
    research.complete_research(campaign, project.id)
    assert planning.evaluate_item(campaign, item).readiness == 'satisfied'


def test_self_dependency_is_not_ready(real):
    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Cycle', 'wotc-standard')
    project = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    kind = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    db.session.add(CatalogRelationship(relationship_type_id=kind.id, source_object_id=project.id,
                                      target_object_id=project.id, source_pack_id=project.source_id, sort_order=0))
    db.session.commit()
    bump_version_for_sources([project.source_id])
    plan = planning.save_plan(campaign, name='Cycle')
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=project.id)
    result = planning.evaluate_item(campaign, item)
    assert result.readiness == 'blocked'
    assert any('Cyclic' in message for message in result.blockers)
    assert not result.actions


def test_duplicate_catalog_objectives_do_not_create_fake_order_cycle(real):
    campaign = new_campaign('Duplicates', 'wotc-standard')
    project = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    plan = planning.save_plan(campaign, name='Duplicates')
    first = planning.add_item(campaign, plan, target_type='catalog', object_id=project.id)
    second = planning.add_item(campaign, plan, target_type='catalog', object_id=project.id)
    order, warnings = planning.suggest_order(campaign, plan)
    assert [item.id for item in order] == [first.id, second.id]
    assert not any('cycle' in message for message in warnings)


def test_resource_dependent_facility_is_not_ready(real):
    from app.extensions import db
    from app.models import CatalogObjectType, CatalogRelationship, CatalogRelationshipType
    from app.services.effective_catalog import bump_version_for_sources
    from tests.avenger_helpers import facility_id

    campaign = new_campaign('Resources', 'wotc-standard')
    facility = db.session.get(CatalogObject, facility_id(campaign, 'Laboratory'))
    resource_type = CatalogObjectType.query.filter_by(slug='resource').one()
    resource = CatalogObject.query.filter_by(type_id=resource_type.id).first()
    kind = CatalogRelationshipType.query.filter_by(slug='requires_resource').one()
    db.session.add(CatalogRelationship(relationship_type_id=kind.id, source_object_id=resource.id,
                                      target_object_id=facility.id, source_pack_id=facility.source_id, sort_order=0))
    db.session.commit()
    bump_version_for_sources([facility.source_id])
    plan = planning.save_plan(campaign, name='Facility')
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=facility.id)
    result = planning.evaluate_item(campaign, item)
    assert result.readiness != 'ready'
    assert facility.name not in result.actions
    assert any('not tracked' in blocker for blocker in result.blockers)


def test_in_progress_research_is_not_a_new_action(real):
    campaign = new_campaign('In progress', 'wotc-standard')
    project = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    plan = planning.save_plan(campaign, name='Science')
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=project.id)
    research.start_research(campaign, project.id)
    result = planning.evaluate_item(campaign, item)
    assert result.readiness != 'ready'
    assert project.name not in result.actions


def test_missing_source_is_not_treated_as_satisfied(real):
    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType, ContentSource
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('A', 'wotc-standard')
    plan = planning.save_plan(campaign, name='Dependencies')
    target = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    missing = CatalogObject.query.filter_by(source_id=ContentSource.query.filter_by(slug='lwotc').one().id).first()
    kind = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    db.session.add(CatalogRelationship(relationship_type_id=kind.id, source_object_id=missing.id,
                                       target_object_id=target.id, source_pack_id=target.source_id, sort_order=0))
    db.session.commit()
    bump_version_for_sources([target.source_id])
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    evaluation = planning.evaluate_item(campaign, item)
    assert evaluation.readiness == 'missing_content'
    assert any(missing.name in blocker and 'Long War' in blocker for blocker in evaluation.blockers)


def test_missing_transitive_requirement_is_explained(real):
    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType, ContentSource
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Transitive', 'wotc-standard')
    plan = planning.save_plan(campaign, name='Dependencies')
    target = CatalogObject.query.filter_by(template_key='ModularWeapons').first()
    middle = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    missing = CatalogObject.query.filter_by(source_id=ContentSource.query.filter_by(slug='lwotc').one().id).first()
    kind = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    db.session.add(CatalogRelationship(relationship_type_id=kind.id, source_object_id=missing.id,
                                       target_object_id=middle.id, source_pack_id=target.source_id, sort_order=0))
    db.session.add(CatalogRelationship(relationship_type_id=kind.id, source_object_id=middle.id,
                                       target_object_id=target.id, source_pack_id=target.source_id, sort_order=1))
    db.session.commit()
    bump_version_for_sources([target.source_id])
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    evaluation = planning.evaluate_item(campaign, item)
    assert any(missing.name in reason for reason in evaluation.blockers)


def test_satisfied_or_branch_does_not_report_missing_other_branch(real):
    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType, ContentSource
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Alternatives', 'wotc-standard')
    plan = planning.save_plan(campaign, name='Alternative')
    target = CatalogObject.query.filter_by(template_key='ModularWeapons').first()
    available = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    missing = CatalogObject.query.filter_by(source_id=ContentSource.query.filter_by(slug='lwotc').one().id).first()
    kind = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    for obj in (available, missing):
        db.session.add(CatalogRelationship(relationship_type_id=kind.id, source_object_id=obj.id,
                       target_object_id=target.id, source_pack_id=target.source_id,
                       group_key='test-choice', group_logic='OR', sort_order=0))
    db.session.commit()
    bump_version_for_sources([target.source_id])
    research.complete_research(campaign, available.id)
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    evaluation = planning.evaluate_item(campaign, item)
    assert not any(missing.name in reason for reason in evaluation.blockers)


def test_missing_nested_or_branch_does_not_mark_all_paths_missing(real):
    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType, ContentSource
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Nested alternatives', 'wotc-standard')
    plan = planning.save_plan(campaign, name='Nested OR')
    target = CatalogObject.query.filter_by(template_key='ModularWeapons').first()
    middle = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    alternative = CatalogObject.query.filter_by(template_key='MagnetizedWeapons').first()
    assert alternative is not None
    missing = CatalogObject.query.filter_by(source_id=ContentSource.query.filter_by(slug='lwotc').one().id).first()
    kind = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    for obj in (middle, alternative):
        db.session.add(CatalogRelationship(relationship_type_id=kind.id, source_object_id=obj.id,
                       target_object_id=target.id, source_pack_id=target.source_id,
                       group_key='nested-choice', group_logic='OR', sort_order=0))
    db.session.add(CatalogRelationship(relationship_type_id=kind.id, source_object_id=missing.id,
                   target_object_id=middle.id, source_pack_id=target.source_id, sort_order=0))
    db.session.commit()
    bump_version_for_sources([target.source_id])
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    result = planning.evaluate_item(campaign, item)
    assert result.readiness != 'missing_content'
    assert any(missing.name in reason and '(alternative)' in reason for reason in result.blockers)


def test_nested_and_inside_or_keeps_missing_dependency_mandatory(real):
    from app.extensions import db
    from app.models import (
        CatalogPrerequisiteGroup,
        CatalogPrerequisiteGroupMember,
        CatalogRelationshipType,
        ContentSource,
    )
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Nested logic', 'wotc-standard')
    target = CatalogObject.query.filter_by(template_key='ModularWeapons').first()
    alternative = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    missing = CatalogObject.query.filter_by(source_id=ContentSource.query.filter_by(slug='lwotc').one().id).first()
    kind = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    root = CatalogPrerequisiteGroup(target_object_id=target.id, logic='AND', relationship_type_id=kind.id, source_pack_id=target.source_id)
    db.session.add(root)
    db.session.flush()
    choice = CatalogPrerequisiteGroup(target_object_id=target.id, parent_group_id=root.id, logic='OR', relationship_type_id=kind.id, source_pack_id=target.source_id)
    db.session.add(choice)
    db.session.flush()
    db.session.add_all([CatalogPrerequisiteGroupMember(group_id=root.id, catalog_object_id=missing.id),
                        CatalogPrerequisiteGroupMember(group_id=root.id, child_group_id=choice.id),
                        CatalogPrerequisiteGroupMember(group_id=choice.id, catalog_object_id=alternative.id)])
    db.session.commit()
    bump_version_for_sources([target.source_id])
    plan = planning.save_plan(campaign, name='Nested')
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    result = planning.evaluate_item(campaign, item)
    assert result.readiness == 'missing_content'
    assert any(missing.name in reason and '(alternative)' not in reason for reason in result.blockers)


def test_facility_plan_is_not_completion(real):
    from app.services import avenger
    from tests.avenger_helpers import facility_id

    campaign = new_campaign('Facility state', 'wotc-standard')
    facility = facility_id(campaign, 'Laboratory')
    plan = planning.save_plan(campaign, name='Facilities')
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=facility)
    avenger.assign_facility(campaign, 'R1C1', facility, build_state='planned')
    assert planning.evaluate_item(campaign, item).readiness != 'satisfied'
    avenger.set_build_state(campaign, 'R1C1', 'built')
    assert planning.evaluate_item(campaign, item).readiness == 'satisfied'


def test_user_completion_is_separate_from_readiness(real):
    campaign = new_campaign('Intent', 'wotc-standard')
    plan = planning.save_plan(campaign, name='Tasks')
    item = planning.add_item(campaign, plan, target_type='manual', description='Gather supplies')
    planning.update_item(campaign, item, intent_state='completed', priority='high', description='Gather supplies')
    assert item.intent_state == 'completed'
    assert planning.evaluate_item(campaign, item).readiness == 'unknown'


def test_cross_campaign_soldier_is_rejected(real):
    from app.services import soldiers

    campaign_a = new_campaign('Soldier A', 'wotc-standard')
    campaign_b = new_campaign('Soldier B', 'wotc-standard')
    plan = planning.save_plan(campaign_a, name='Roster')
    soldier = soldiers.create_soldier(campaign_b, name='Other')
    with pytest.raises(planning.PlanningError):
        planning.add_item(campaign_a, plan, target_type='soldier', soldier_id=soldier.id)


def test_soldier_deletion_refuses_existing_objective(client, real):
    from app.services import soldiers

    campaign = new_campaign('Soldier plans', 'wotc-standard')
    soldier = soldiers.create_soldier(campaign, name='Jane')
    plan = planning.save_plan(campaign, name='Roster')
    planning.add_item(campaign, plan, target_type='soldier', soldier_id=soldier.id)
    response = client.post(f'/campaigns/{campaign.id}/soldiers/{soldier.id}/delete', follow_redirects=True)
    assert response.status_code == 200 and b'plan objectives' in response.data
    assert soldiers.get_soldier(campaign, soldier.id) is not None


def test_deleting_campaign_with_soldier_objectives(real):
    from app.services import campaign_lifecycle, soldiers

    campaign = new_campaign('Delete safely', 'wotc-standard')
    soldier = soldiers.create_soldier(campaign, name='Jane')
    plan = planning.save_plan(campaign, name='Roster')
    planning.add_item(campaign, plan, target_type='soldier', soldier_id=soldier.id)
    campaign_lifecycle.delete_campaign(campaign)
    assert CampaignPlan.query.filter_by(id=plan.id).first() is None


def test_suggested_order_requires_explicit_acceptance(client, real):
    campaign = new_campaign('Order', 'wotc-standard')
    plan = planning.save_plan(campaign, name='Queue')
    target = CatalogObject.query.filter_by(template_key='ModularWeapons').first()
    prerequisite = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    first = planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    second = planning.add_item(campaign, plan, target_type='catalog', object_id=prerequisite.id)
    from app.extensions import db
    first.depends_on_plan_item_id = second.id
    db.session.commit()
    with client.session_transaction() as session:
        session['active_campaign_id'] = campaign.id
    assert client.get(f'/planning/plans/{plan.id}/suggest').status_code == 200
    assert first.sort_order == 0 and second.sort_order == 1
    assert client.post(f'/planning/plans/{plan.id}/apply-order', data={'order': [second.id, first.id]}).status_code == 302
    assert second.sort_order == 0 and first.sort_order == 1


def test_plan_template_rechecks_shared_edits_and_missing_content(real):
    from app.extensions import db
    from app.models import CampaignBuild, ContentSource
    from app.services import builds

    campaign = new_campaign('Shared changes', 'wotc-standard')
    weapon = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    missing_source = ContentSource.query.filter_by(slug='lwotc').one()
    unavailable = CatalogObject.query.filter_by(source_id=missing_source.id).first()
    template = CampaignBuild(build_type='weapon', name='Shared objective', base_object_id=unavailable.id)
    db.session.add(template)
    db.session.commit()
    plan = planning.save_plan(campaign, name='Loadout')
    item = planning.add_item(campaign, plan, target_type='build', build_id=template.id)
    assert planning.evaluate_item(campaign, item).readiness == 'missing_content'
    template.base_object_id = weapon.id
    db.session.commit()
    assert planning.evaluate_item(campaign, item).readiness != 'missing_content'
    assert builds.get_build(campaign, template.id) is None
    assert CampaignBuild.query.filter_by(id=template.id).count() == 1


def test_plan_template_survives_selection_removal_and_blocks_global_delete(client, real):
    from app.extensions import db
    from app.models import CampaignBuild
    from app.services import builds

    campaign = new_campaign('Build Plan', 'wotc-standard')
    weapon = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    build = builds.create_build(campaign, 'weapon', name='Shared', base_object_id=weapon.id)
    plan = planning.save_plan(campaign, name='Equipment')
    item = planning.add_item(campaign, plan, target_type='build', build_id=build.id)
    builds.remove_from_campaign(campaign, build)
    assert item.build_template_id == build.id
    assert db.session.get(CampaignBuild, build.id) is not None
    with pytest.raises(builds.BuildError, match='Equipment'):
        builds.delete_template(build)
    with client.session_transaction() as session:
        session['active_campaign_id'] = campaign.id
    result = client.post(f'/build-templates/{build.id}/delete', follow_redirects=True)
    assert result.status_code == 200 and b'Equipment' in result.data
    db.session.delete(item)
    db.session.commit()
    builds.delete_template(build)
    assert db.session.get(CampaignBuild, build.id) is None


def test_migration_preserves_existing_plans_and_dependencies(tmp_path, monkeypatch):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from app import create_app
    from app.extensions import db
    from app.services.seed import seed_dev

    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'old.sqlite3'))
    application = create_app('testing', instance_path=str(tmp_path / 'instance'))
    root = Path(__file__).resolve().parent.parent
    config = Config(str(root / 'migrations/alembic.ini'))
    config.set_main_option('script_location', str(root / 'migrations'))
    with application.app_context():
        command.upgrade(config, 'b19f063dd220')
        seed_dev()
        import_real_packs()
        campaign = new_campaign('Legacy', 'wotc-standard')
        obj = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
        with db.engine.begin() as connection:
            values = {'campaign': campaign.id, 'object': obj.id}
            connection.execute(text("INSERT INTO campaign_plans (id,campaign_id,name,created_at,updated_at) VALUES (7,:campaign,'Old','t','t')"), values)
            connection.execute(text("INSERT INTO campaign_plan_items (id,plan_id,campaign_id,catalog_object_id,priority,sort_order,cached_status,created_at,updated_at) VALUES (8,7,:campaign,:object,0,0,'done','t','t')"), values)
            connection.execute(text("INSERT INTO campaign_plan_items (id,plan_id,campaign_id,catalog_object_id,priority,sort_order,cached_status,depends_on_plan_item_id,created_at,updated_at) VALUES (9,7,:campaign,:object,0,1,'blocked',8,'t','t')"), values)
        command.upgrade(config, 'head')
        with db.engine.connect() as connection:
            assert connection.execute(text('SELECT id,intent_state,depends_on_plan_item_id FROM campaign_plan_items ORDER BY id')).all() == [(8,'completed',None),(9,'planned',8)]
            assert connection.execute(text('PRAGMA foreign_key_check')).all() == []
        db.session.remove()
        db.engine.dispose()


def test_nested_unknown_and_blocked_requirements_are_both_explained(real):
    from app.extensions import db
    from app.models import CatalogObjectType, CatalogRelationship, CatalogRelationshipType
    from app.services.effective_catalog import bump_version_for_sources
    from tests.avenger_helpers import facility_id

    campaign = new_campaign('Mixed blockers', 'wotc-standard')
    facility = db.session.get(CatalogObject, facility_id(campaign, 'Laboratory'))
    research_object = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    resource_type = CatalogObjectType.query.filter_by(slug='resource').one()
    resource = CatalogObject.query.filter_by(type_id=resource_type.id).first()
    for source, slug in ((research_object, 'requires_research'), (resource, 'requires_resource')):
        kind = CatalogRelationshipType.query.filter_by(slug=slug).one()
        db.session.add(CatalogRelationship(relationship_type_id=kind.id, source_object_id=source.id,
                    target_object_id=facility.id, source_pack_id=facility.source_id, sort_order=0))
    db.session.commit()
    bump_version_for_sources([facility.source_id])
    plan = planning.save_plan(campaign, name='Facility')
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=facility.id)
    result = planning.evaluate_item(campaign, item)
    assert result.readiness == 'blocked'
    assert any(research_object.name in reason for reason in result.blockers)
    assert any(resource.name in reason and 'not tracked' in reason for reason in result.blockers)


def test_source_override_satisfies_planning_dependency(real):
    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType, ContentSource
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Override', 'wotc-standard')
    source = ContentSource.query.filter_by(slug='lwotc').one()
    base = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    target = CatalogObject.query.filter_by(template_key='ModularWeapons').first()
    override = CatalogObject(source_id=source.id, type_id=base.type_id, template_key='OverridePlanningTest',
                             slug='override-planning-test', name='Override test', overrides_object_id=base.id)
    db.session.add(override)
    db.session.flush()
    kind = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    db.session.add(CatalogRelationship(relationship_type_id=kind.id, source_object_id=base.id,
                   target_object_id=target.id, source_pack_id=target.source_id, sort_order=0))
    db.session.commit()
    from tests.avenger_helpers import attach_source
    attach_source(campaign, 'lwotc')
    bump_version_for_sources([target.source_id, source.id])
    research.complete_research(campaign, override.id)
    plan = planning.save_plan(campaign, name='Override')
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    assert not any('Override test' in reason or 'Alien Biotech' in reason for reason in planning.evaluate_item(campaign, item).blockers)


def test_manual_dependency_controls_readiness_and_order(real):
    from app.extensions import db

    campaign = new_campaign('Manual deps', 'wotc-standard')
    plan = planning.save_plan(campaign, name='Plan')
    dependent = planning.add_item(campaign, plan, target_type='manual', description='Dependent')
    prerequisite = planning.add_item(campaign, plan, target_type='manual', description='Prerequisite')
    dependent.depends_on_plan_item_id = prerequisite.id
    db.session.commit()
    assert planning.evaluate_item(campaign, dependent).readiness == 'blocked'
    ordered, _ = planning.suggest_order(campaign, plan)
    assert [item.id for item in ordered] == [prerequisite.id, dependent.id]
    planning.update_item(campaign, prerequisite, intent_state='completed', priority='normal', description='Prerequisite')
    assert planning.evaluate_item(campaign, dependent).readiness == 'unknown'


def test_csrf_protects_planning_mutations(app, client, real):
    campaign = new_campaign('CSRF', 'wotc-standard')
    with client.session_transaction() as session:
        session['active_campaign_id'] = campaign.id
    app.config['WTF_CSRF_ENABLED'] = True
    assert client.post('/planning/plans/save', data={'name': 'No token'}).status_code == 400
    assert CampaignPlan.query.filter_by(campaign_id=campaign.id).count() == 0


def test_requirements_graph_includes_missing_content(client, real):
    from app.models import ContentSource

    campaign = new_campaign('Graph', 'wotc-standard')
    plan = planning.save_plan(campaign, name='Graph plan')
    source = ContentSource.query.filter_by(slug='lwotc').one()
    obj = CatalogObject.query.filter_by(source_id=source.id).first()
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=obj.id)
    with client.session_transaction() as session:
        session['active_campaign_id'] = campaign.id
    response = client.get(f'/planning/plans/{plan.id}/items/{item.id}/requirements/{obj.id}')
    assert response.status_code == 200
    assert b'Missing content' in response.data and source.name.encode() in response.data
    assert b'rs-graph-data' in response.data


def test_add_to_plan_from_research_with_no_plan_preserves_target(client, real):
    campaign = new_campaign('Entry', 'wotc-standard')
    target = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    with client.session_transaction() as session:
        session['active_campaign_id'] = campaign.id
    response = client.get(f'/planning/?target_type=catalog&object_id={target.id}')
    assert response.status_code == 200
    assert f'name="object_id" value="{target.id}"'.encode() in response.data
    response = client.post('/planning/plans/save', data={'name': 'New', 'target_type': 'catalog', 'object_id': target.id})
    assert response.status_code == 302
    assert f'object_id={target.id}' in response.location
    response = client.get(response.location)
    assert f'value="{target.id}"'.encode() in response.data


def test_cross_campaign_access_is_denied(client, real):
    campaign_a = new_campaign('A', 'wotc-standard')
    campaign_b = new_campaign('B', 'wotc-standard')
    plan = planning.save_plan(campaign_a, name='Private')
    with client.session_transaction() as session:
        session['active_campaign_id'] = campaign_b.id
    assert client.post(f'/planning/plans/{plan.id}/delete').status_code == 404
    assert CampaignPlan.query.filter_by(id=plan.id).one()
