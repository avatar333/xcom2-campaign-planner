import pytest

from app.models import CatalogObject
from app.services import inventory
from tests.avenger_helpers import import_real_packs, new_campaign


@pytest.fixture
def real(seeded_db):
    import_real_packs()


def test_inventory_navigation_and_stock_workflow(client, real):
    campaign = new_campaign('Stock UI', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    path = f'/campaigns/{campaign.id}/inventory/'
    page = client.get(path)
    assert page.status_code == 200 and b'Inventory' in page.data and b'Not tracked' in page.data
    assert client.post(path + f'stock/{obj.id}', data={'action': 'initial', 'quantity': '0', 'unit': 'item'}).status_code == 302
    assert inventory.balance(campaign, obj.id).known and inventory.balance(campaign, obj.id).total == 0
    assert client.post(path + f'stock/{obj.id}', data={'action': 'acquisition', 'quantity': '2', 'unit': 'item', 'request_key': 'test-stock'}).status_code == 302
    assert inventory.balance(campaign, obj.id).total == 2
    assert client.post(path + f'stock/{obj.id}', data={'action': 'consumption', 'quantity': '1', 'unit': 'item'}).status_code == 302
    assert inventory.balance(campaign, obj.id).total == 1
    assert b'acquisition' in client.get(path + '?tab=history').data.lower()


def test_unknown_zero_invalid_consumption_and_retry(client, real):
    campaign = new_campaign('Errors', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    path = f'/campaigns/{campaign.id}/inventory/'
    response = client.post(path + f'stock/{obj.id}', data={'action': 'initial', 'quantity': '0'}, follow_redirects=True)
    assert response.status_code == 200 and inventory.balance(campaign, obj.id).total == 0
    response = client.post(path + f'stock/{obj.id}', data={'action': 'consumption', 'quantity': '-2'}, follow_redirects=True)
    assert b'positive quantity' in response.data and inventory.balance(campaign, obj.id).total == 0
    data = {'action': 'acquisition', 'quantity': '2', 'request_key': 'same-request'}
    client.post(path + f'stock/{obj.id}', data=data)
    client.post(path + f'stock/{obj.id}', data=data)
    assert inventory.balance(campaign, obj.id).total == 2


def test_soldier_allocation_and_release(client, real):
    import json

    from app.extensions import db
    from app.services import soldiers

    campaign = new_campaign('Allocation UI', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    attrs = json.loads(obj.attributes)
    attrs['ownership_model'] = 'individual'
    obj.attributes = json.dumps(attrs)
    db.session.commit()
    soldier = soldiers.create_soldier(campaign, name='Jane')
    inventory.initialize(campaign, obj.id, 1)
    path = f'/campaigns/{campaign.id}/inventory/'
    response = client.post(path + 'allocate', data={'soldier_id': soldier.id, 'object_id': obj.id, 'quantity': 1})
    assert response.status_code == 302
    assert inventory.balance(campaign, obj.id).available == 0
    assert inventory.balance(campaign, obj.id).total == 1
    assert b'Shotgun' in client.get(f'/campaigns/{campaign.id}/soldiers/{soldier.id}').data
    allocation = inventory.list_allocations(campaign)[0]
    other = new_campaign('Other allocation', 'wotc-standard')
    blocked = client.post(f'/campaigns/{other.id}/inventory/allocations/{allocation.id}/release', follow_redirects=True)
    assert b'unavailable' in blocked.data and inventory.balance(campaign, obj.id).available == 0
    assert client.post(path + f'allocations/{allocation.id}/release').status_code == 302
    assert inventory.balance(campaign, obj.id).available == 1


def test_historical_reconciliation_and_idempotent_apply(client, real):
    from app.extensions import db
    from app.models import EngineeringOutcome, InventoryEngineeringReview
    from app.services import engineering

    campaign = new_campaign('Review UI', 'wotc-standard')
    project = CatalogObject.query.filter_by(template_key='BattleScanner').first()
    output = CatalogObject.query.filter_by(template_key='BattleScannerItem').first()
    order = engineering.create_order(campaign, work_type='proving_ground', target_object_id=project.id)
    engineering.set_progress(campaign, order, 'completed')
    inventory.initialize(campaign, output.id, 0)
    historical = EngineeringOutcome(work_order_id=order.id, catalog_object_id=output.id, quantity=1)
    db.session.add(historical)
    db.session.flush()
    key = f'outcome:{historical.id}'
    db.session.add(InventoryEngineeringReview(campaign_id=campaign.id, event_key=key, status='pending'))
    db.session.commit()
    path = f'/campaigns/{campaign.id}/inventory/'
    html = client.get(path + '?tab=reconciliation').get_data(as_text=True)
    assert key in html and project.name in html and 'Pending' in html
    assert client.post(path + f'events/{key}/review', data={'decision': 'apply'}).status_code == 302
    assert client.post(path + f'events/{key}/review', data={'decision': 'apply'}).status_code == 302
    assert inventory.balance(campaign, output.id).total == 1
    assert b'Applied' in client.get(path + '?tab=reconciliation').data


def test_special_characters_and_exact_decimal_history(client, real):
    import json

    from app.extensions import db

    campaign = new_campaign('Exact', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='CorpseSectoid').first()
    obj.name = 'Corpse "</script><script>alert(1)</script>'
    obj.attributes = json.dumps({'inventory_unit': 'kg'})
    db.session.commit()
    inventory.initialize(campaign, obj.id, '0.123456', unit='kg')
    response = client.get(f'/campaigns/{campaign.id}/inventory/?tab=history')
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert '0.123456' in html and '</script><script>alert(1)</script>' not in html


def test_disabled_source_keeps_tracked_inventory_visible(client, real):
    import json

    from app.extensions import db
    from app.models import CatalogObjectType, ContentSource
    from app.services import campaign_sources
    from tests.avenger_helpers import attach_source

    campaign = new_campaign('Disabled mod', 'wotc-standard')
    source = ContentSource.query.filter_by(slug='lwotc').one()
    attach_source(campaign, 'lwotc')
    kind = CatalogObjectType.query.filter_by(slug='weapon').one()
    obj = CatalogObject(source_id=source.id, type_id=kind.id, template_key='StockMod', slug='stock-mod', name='Modded Stock', attributes=json.dumps({'ownership_model': 'individual'}))
    db.session.add(obj)
    db.session.commit()
    from app.services.effective_catalog import bump_version_for_sources
    bump_version_for_sources([source.id])
    inventory.initialize(campaign, obj.id, 1)
    campaign_sources.set_source_enabled(campaign, source, False)
    page = client.get(f'/campaigns/{campaign.id}/inventory/?tab=equipment')
    assert page.status_code == 200 and b'Modded Stock' in page.data and b'Missing content' in page.data
    assert inventory.balance(campaign, obj.id).total == 1
    campaign_sources.set_source_enabled(campaign, source, True)
    page = client.get(f'/campaigns/{campaign.id}/inventory/?tab=equipment')
    assert b'Modded Stock' in page.data and not inventory.balance(campaign, obj.id).missing_content
    assert inventory.balance(campaign, obj.id).total == 1


def test_historical_event_unit_mismatch_is_rejected(client, real):
    import json

    from app.extensions import db
    from app.models import EngineeringOutcome, InventoryEngineeringReview
    from app.services import engineering

    campaign = new_campaign('Unit review', 'wotc-standard')
    project = CatalogObject.query.filter_by(template_key='BattleScanner').first()
    output = CatalogObject.query.filter_by(template_key='BattleScannerItem').first()
    output.attributes = json.dumps({'inventory_unit': 'kg'})
    db.session.commit()
    inventory.initialize(campaign, output.id, '0', unit='kg')
    order = engineering.create_order(campaign, work_type='proving_ground', target_object_id=project.id)
    engineering.set_progress(campaign, order, 'completed')
    outcome = EngineeringOutcome(work_order_id=order.id, catalog_object_id=output.id, quantity=1)
    db.session.add(outcome)
    db.session.flush()
    key = f'outcome:{outcome.id}'
    db.session.add(InventoryEngineeringReview(campaign_id=campaign.id, event_key=key, status='pending'))
    db.session.commit()
    url = f'/campaigns/{campaign.id}/inventory/events/{key}/review'
    response = client.post(url, data={'decision': 'apply', 'unit': 'item'}, follow_redirects=True)
    assert b'units do not match' in response.data and inventory.balance(campaign, output.id).total == 0
    response = client.post(url, data={'decision': 'apply', 'unit': 'kg'}, follow_redirects=True)
    assert b'decision recorded' in response.data and inventory.balance(campaign, output.id).total == 1


def test_build_template_displays_stock_without_reserving(client, real):
    from app.services import builds

    campaign = new_campaign('Build stock', 'wotc-standard')
    weapon = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    build = builds.create_build(campaign, 'weapon', base_object_id=weapon.id, name='Close assault')
    inventory.initialize(campaign, weapon.id, 0)
    with client.session_transaction() as session:
        session['active_campaign_id'] = campaign.id
    page = client.get('/build-templates/').get_data(as_text=True)
    assert build.name in page and 'Shortfall 1' in page and 'do not reserve' in page
    assert inventory.balance(campaign, weapon.id).total == 0
    before = (build.name, build.base_object_id, [(slot.slot_type, slot.attached_object_id) for slot in build.slots])
    inventory.adjust(campaign, weapon.id, 1, kind='acquisition')
    updated = client.get('/build-templates/').get_data(as_text=True)
    assert '1 owned' in updated and 'Shortfall 1' not in updated
    assert before == (build.name, build.base_object_id, [(slot.slot_type, slot.attached_object_id) for slot in build.slots])


def test_equipment_filter_excludes_untracked_research_and_keeps_tracked(client, real):
    campaign = new_campaign('Categories', 'wotc-standard')
    research = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    path = f'/campaigns/{campaign.id}/inventory/?tab=equipment'
    html = client.get(path).get_data(as_text=True)
    assert f'data-object-id="{research.id}"' not in html
    inventory.initialize(campaign, research.id, 0)
    html = client.get(path).get_data(as_text=True)
    assert f'data-object-id="{research.id}"' in html


def test_reconciliation_rejects_cross_campaign_event(client, real):
    from app.services import engineering

    first = new_campaign('Owner', 'wotc-standard')
    second = new_campaign('Other', 'wotc-standard')
    project = CatalogObject.query.filter_by(template_key='BattleScanner').first()
    output = CatalogObject.query.filter_by(template_key='BattleScannerItem').first()
    order = engineering.create_order(first, work_type='proving_ground', target_object_id=project.id)
    engineering.set_progress(first, order, 'completed')
    event = engineering.record_outcome(first, order, object_id=output.id, quantity=1)
    response = client.post(f'/campaigns/{second.id}/inventory/events/outcome:{event.id}/review', data={'decision': 'apply'}, follow_redirects=True)
    assert response.status_code == 200 and b'unavailable' in response.data
    assert not inventory.balance(second, output.id).known


def test_planned_build_assignment_is_not_actual_equipment(real):
    import json

    from app.extensions import db
    from app.services import builds, planning, soldiers

    campaign = new_campaign('Plan versus actual', 'wotc-standard')
    weapon = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    attrs = json.loads(weapon.attributes)
    attrs['ownership_model'] = 'individual'
    weapon.attributes = json.dumps(attrs)
    db.session.commit()
    build = builds.create_build(campaign, 'weapon', base_object_id=weapon.id, name='Plan')
    soldier = soldiers.create_soldier(campaign, name='Jane')
    soldiers.assign_build(campaign, soldier, build)
    plan = planning.save_plan(campaign, name='Actual gear')
    item = planning.add_item(campaign, plan, target_type='soldier', soldier_id=soldier.id, build_id=build.id)
    assert planning.evaluate_item(campaign, item).readiness != 'satisfied'
    inventory.initialize(campaign, weapon.id, 1)
    inventory.allocate(campaign, soldier.id, weapon.id)
    assert planning.evaluate_item(campaign, item).readiness == 'satisfied'


def test_stock_changes_refresh_plan_readiness(client, real):
    from app.extensions import db
    from app.models import CatalogRelationship, CatalogRelationshipType
    from app.services import planning
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Stock driven plan', 'wotc-standard')
    material = CatalogObject.query.filter_by(template_key='CorpseSectoid').first()
    source_object = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    target = CatalogObject(source_id=source_object.source_id, type_id=source_object.type_id, template_key='UIStockPlan', slug='ui-stock-plan', name='Stock-driven project')
    db.session.add(target)
    db.session.flush()
    relation = CatalogRelationshipType.query.filter_by(slug='requires_resource').one()
    db.session.add(CatalogRelationship(source_pack_id=target.source_id, source_object_id=material.id, target_object_id=target.id, relationship_type_id=relation.id, amount=2, sort_order=0))
    db.session.commit()
    bump_version_for_sources([target.source_id])
    plan = planning.save_plan(campaign, name='Supply plan')
    item = planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    assert planning.evaluate_item(campaign, item).readiness == 'unknown'
    path = f'/campaigns/{campaign.id}/inventory/'
    client.post(path + f'stock/{material.id}', data={'action':'initial','quantity':'2','unit':'item'})
    assert planning.evaluate_item(campaign, item).readiness == 'ready'
    client.post(path + f'stock/{material.id}', data={'action':'consumption','quantity':'1','unit':'item'})
    assert planning.evaluate_item(campaign, item).readiness == 'blocked'


def test_inventory_isolation_and_csrf(app, client, real):
    first = new_campaign('A', 'wotc-standard')
    second = new_campaign('B', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    inventory.initialize(first, obj.id, 3)
    page = client.get(f'/campaigns/{second.id}/inventory/?tab=equipment')
    assert page.status_code == 200 and not inventory.balance(second, obj.id).known
    app.config['WTF_CSRF_ENABLED'] = True
    assert client.post(f'/campaigns/{first.id}/inventory/stock/{obj.id}', data={'action': 'consumption', 'quantity': '1'}).status_code == 400
