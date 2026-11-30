import pytest

from app.extensions import db
from app.models import CampaignBuild, CatalogObject
from app.services import builds, soldiers
from tests.avenger_helpers import import_real_packs, new_campaign


@pytest.fixture
def real(seeded_db):
    import_real_packs()


def oid(key):
    return CatalogObject.query.filter_by(template_key=key).first().id


def test_global_visibility_associations_and_shared_edits(client, real):
    campaign_a = new_campaign('A', 'wotc-standard')
    campaign_b = new_campaign('B', 'wotc-standard')
    build = builds.create_build(campaign_a, 'weapon', base_object_id=oid('Shotgun_CV'), name='Shared')
    builds.add_to_campaign(campaign_b, build)
    with pytest.raises(builds.BuildError):
        builds.add_to_campaign(campaign_b, build)
    builds.update_build(campaign_a, build, base_object_id=build.base_object_id, name='Changed')
    assert builds.get_build(campaign_b, build.id).name == 'Changed'
    assert 'Changed' in client.get('/build-templates/').get_data(as_text=True)
    builds.remove_from_campaign(campaign_a, build)
    assert builds.get_build(campaign_a, build.id) is None
    assert builds.get_build(campaign_b, build.id).id == build.id
    assert db.session.get(CampaignBuild, build.id) is not None


def test_duplicate_and_soldier_safety(real):
    campaign = new_campaign('A', 'wotc-standard')
    build = builds.create_build(campaign, 'weapon', base_object_id=oid('Shotgun_CV'), name='Original')
    soldier = soldiers.create_soldier(campaign, name='Jane')
    soldiers.assign_build(campaign, soldier, build)
    with pytest.raises(builds.BuildInUseError):
        builds.remove_from_campaign(campaign, build)
    with pytest.raises(builds.BuildError):
        builds.delete_template(build)
    duplicate = builds.duplicate_template(build, 'Variant')
    assert duplicate.id != build.id
    assert builds.get_build(campaign, duplicate.id) is None
    assert build.name == 'Original'


def test_global_editor_without_campaign(client, real):
    response = client.get('/build-templates/weapon/new')
    assert response.status_code == 200
    response = client.post('/build-templates/weapon/new', data={
        'step': 'save', 'base_object_id': oid('Shotgun_CV'), 'name': 'Global only',
    })
    assert response.status_code == 302
    assert CampaignBuild.query.filter_by(name='Global only').count() == 1
    assert b'Global only' in client.get('/build-templates/').data


def test_missing_sources_can_be_selected(client, real):
    campaign = new_campaign('Standard', 'wotc-standard')
    from app.models import ContentSource
    source = ContentSource.query.filter_by(slug='lwotc').one()
    obj = CatalogObject.query.filter_by(source_id=source.id).first()
    build = CampaignBuild(build_type='weapon', name='Modded template', base_object_id=obj.id)
    db.session.add(build)
    db.session.commit()
    with client.session_transaction() as session:
        session['active_campaign_id'] = campaign.id
    availability = builds.template_availability(build, campaign)
    assert source in availability.missing_sources
    page = client.get('/build-templates/').get_data(as_text=True)
    assert 'Modded template' in page and 'Missing dependencies' in page and source.name in page
    assert client.post(f'/build-templates/{build.id}/add').status_code == 302
    assert builds.get_build(campaign, build.id) is not None
    assert b'Modded template' in client.get(f'/campaigns/{campaign.id}/builds/').data


def test_dependencies_include_base_and_multiple_component_sources(real):
    from app.models import CampaignBuildSlot, ContentSource

    campaign = new_campaign('Standard', 'wotc-standard')
    base = db.session.get(CatalogObject, oid('Shotgun_CV'))
    source = ContentSource.query.filter_by(slug='lwotc').one()
    mod = ContentSource(slug='test-mod', name='Test Mod', kind='workshop_mod', version='1')
    db.session.add(mod)
    db.session.flush()
    component = db.session.get(CatalogObject, oid('ScopeUpgrade'))
    mod_component = CatalogObject(source_id=mod.id, type_id=component.type_id, template_key='ModScope',
                                  slug='mod-scope', name='Mod Scope')
    lwotc_component = CatalogObject(source_id=source.id, type_id=component.type_id, template_key='LwScope',
                                    slug='lw-scope', name='LW Scope')
    db.session.add_all([mod_component, lwotc_component])
    db.session.flush()
    build = CampaignBuild(build_type='weapon', name='Multi-source', base_object_id=base.id)
    db.session.add(build)
    db.session.flush()
    db.session.add_all([CampaignBuildSlot(build_id=build.id, slot_type='weapon_upgrade', slot_index=0,
                                         attached_object_id=mod_component.id),
                        CampaignBuildSlot(build_id=build.id, slot_type='weapon_upgrade', slot_index=1,
                                         attached_object_id=lwotc_component.id)])
    db.session.commit()
    availability = builds.template_availability(build, campaign)
    assert {item.id for item in availability.sources} == {base.source_id, mod.id, source.id}
    assert {item.id for item in availability.missing_sources} == {mod.id, source.id}
    assert set(availability.missing_objects) == {'Mod Scope', 'LW Scope'}
    duplicate = builds.duplicate_template(build, 'Variant')
    assert {slot.attached_object_id for slot in duplicate.slots} == {mod_component.id, lwotc_component.id}


def test_override_winner_satisfies_original_reference(real):
    from app.models import ContentSource
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Standard', 'wotc-standard')
    original = db.session.get(CatalogObject, oid('Shotgun_CV'))
    source = ContentSource.query.filter_by(slug='lwotc').one()
    replacement = CatalogObject(source_id=source.id, type_id=original.type_id, template_key='OverrideTest',
                                slug='override-test', name='Override', overrides_object_id=original.id)
    db.session.add(replacement)
    db.session.commit()
    build = CampaignBuild(build_type='weapon', name='Override template', base_object_id=replacement.id)
    db.session.add(build)
    db.session.commit()
    availability = builds.template_availability(build, campaign)
    assert source in availability.missing_sources
    from tests.avenger_helpers import attach_source
    attach_source(campaign, 'lwotc')
    bump_version_for_sources([source.id])
    assert builds.template_availability(build, campaign).available
    from app.models import CampaignContentSource
    base_source = ContentSource.query.filter_by(slug='xcom2-base').one()
    association = CampaignContentSource.query.filter_by(campaign_id=campaign.id, content_source_id=base_source.id).one()
    association.enabled = False
    campaign.effective_catalog_version += 1
    db.session.commit()
    base_build = CampaignBuild(build_type='weapon', name='Base template', base_object_id=original.id)
    db.session.add(base_build)
    db.session.commit()
    assert builds.template_availability(base_build, campaign).available


def test_migration_preserves_old_builds_and_soldiers(tmp_path, monkeypatch):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from app import create_app
    from app.services.seed import seed_dev

    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'legacy.sqlite3'))
    application = create_app('testing', instance_path=str(tmp_path / 'instance'))
    root = Path(__file__).resolve().parent.parent
    config = Config(str(root / 'migrations/alembic.ini'))
    config.set_main_option('script_location', str(root / 'migrations'))
    with application.app_context():
        command.upgrade(config, '827415332929')
        seed_dev()
        import_real_packs()
        campaign_a = new_campaign('Legacy A', 'wotc-standard')
        campaign_b = new_campaign('Legacy B', 'wotc-standard')
        soldier = soldiers.create_soldier(campaign_a, name='Legacy Soldier')
        base_id, component_id = oid('Shotgun_CV'), oid('ScopeUpgrade')
        campaign_a_id, campaign_b_id, soldier_id = campaign_a.id, campaign_b.id, soldier.id
        with db.engine.begin() as connection:
            values = {'a': campaign_a_id, 'b': campaign_b_id, 'base': base_id, 'component': component_id, 'soldier': soldier_id}
            connection.execute(text("INSERT INTO campaign_builds VALUES (41, :a, 'weapon', 'Same', 'purpose', 'notes', :base, 'created', 'updated')"), values)
            connection.execute(text("INSERT INTO campaign_builds VALUES (42, :b, 'weapon', 'Same', NULL, NULL, :base, 'created2', 'updated2')"), values)
            connection.execute(text("INSERT INTO campaign_build_slots VALUES (51, :a, 41, 'weapon_upgrade', 0, :component, 1)"), values)
            connection.execute(text("INSERT INTO campaign_soldier_builds VALUES (61, :a, :soldier, 41, 'weapon', 'primary', 'created', 'updated')"), values)
        command.upgrade(config, 'head')
        db.session.expire_all()
        with db.engine.connect() as connection:
            assert connection.execute(text('SELECT id, name, created_at FROM build_templates ORDER BY id')).all() == [(41, 'Same', 'created'), (42, 'Same', 'created2')]
            assert connection.execute(text('SELECT campaign_id, build_id FROM campaign_build_selections ORDER BY build_id')).all() == [(campaign_a_id, 41), (campaign_b_id, 42)]
            assert connection.execute(text('SELECT build_id, attached_object_id, is_override FROM build_template_slots')).one() == (41, component_id, 1)
            assert connection.execute(text('SELECT soldier_id, build_id FROM campaign_soldier_builds')).one() == (soldier_id, 41)
            assert connection.execute(text('PRAGMA foreign_key_check')).all() == []
        db.session.remove()
        db.engine.dispose()
