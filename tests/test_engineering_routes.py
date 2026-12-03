import pytest

from app.models import CatalogObject
from app.services import engineering
from tests.avenger_helpers import import_real_packs, new_campaign


@pytest.fixture
def real(seeded_db):
    import_real_packs()


def test_engineering_page_and_order_crud(client, real):
    campaign = new_campaign('UI', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    path = f'/campaigns/{campaign.id}/engineering/'
    response = client.get(path)
    assert response.status_code == 200 and b'Engineering' in response.data
    response = client.post(path + 'orders', data={'work_type': 'manufacturing', 'target_object_id': obj.id, 'quantity': 2})
    assert response.status_code == 302
    order = engineering.list_orders(campaign)[0]
    response = client.get(path + f'?open={order.id}')
    assert response.status_code == 200 and obj.name.encode() in response.data
    assert b'Availability unknown' in response.data
    assert b'Show Requirements' in response.data
    graph = client.get(path + f'orders/{order.id}/requirements')
    assert graph.status_code == 200 and b'rs-graph-data' in graph.data
    assert client.post(path + f'orders/{order.id}/edit', data={'priority': 2, 'sort_order': 1, 'notes': 'Rush', 'quantity': 3}).status_code == 302
    assert order.priority == 2 and order.notes == 'Rush' and order.quantity_requested == 3
    assert client.post(path + f'orders/{order.id}/progress', data={'progress': 'completed'}).status_code == 302
    assert order.progress == 'completed'


def test_proving_ground_outputs_and_recording(client, real):
    campaign = new_campaign('Projects', 'wotc-standard')
    project = CatalogObject.query.filter_by(template_key='BattleScanner').first()
    output = CatalogObject.query.filter_by(template_key='BattleScannerItem').first()
    order = engineering.create_order(campaign, work_type='proving_ground', target_object_id=project.id)
    path = f'/campaigns/{campaign.id}/engineering/'
    response = client.get(path)
    assert response.status_code == 200 and output.name.encode() in response.data
    assert client.post(path + f'orders/{order.id}/progress', data={'progress': 'completed'}).status_code == 302
    assert client.post(path + f'orders/{order.id}/outcomes', data={'object_id': output.id, 'quantity': 1}).status_code == 302
    assert order.outputs[0].catalog_object_id == output.id
    assert output.name.encode() in client.get(path).data


def test_missing_source_can_be_planned_and_reused(client, real):
    from app.extensions import db
    from app.models import CatalogObjectType, ContentSource

    campaign = new_campaign('Modded', 'wotc-standard')
    source = ContentSource.query.filter_by(slug='lwotc').one()
    kind = CatalogObjectType.query.filter_by(slug='weapon').one()
    target = CatalogObject(source_id=source.id, type_id=kind.id, template_key='UI_Modded', slug='ui-modded', name='Modded rifle')
    db.session.add(target)
    db.session.commit()
    path = f'/campaigns/{campaign.id}/engineering/'
    data = {'work_type': 'manufacturing', 'target_object_id': target.id, 'quantity': 1, 'reuse': '1'}
    assert client.post(path + 'orders', data=data).status_code == 302
    assert client.post(path + 'orders', data=data).status_code == 302
    orders = engineering.list_orders(campaign)
    assert len(orders) == 1
    html = client.get(path).get_data(as_text=True)
    assert 'Missing Content' in html and source.name in html


def test_queue_movement_and_cross_campaign_page(client, real):
    campaign = new_campaign('Queue', 'wotc-standard')
    other = new_campaign('Other', 'wotc-standard')
    target = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    first = engineering.create_order(campaign, work_type='manufacturing', target_object_id=target.id)
    second = engineering.create_order(campaign, work_type='manufacturing', target_object_id=target.id)
    path = f'/campaigns/{campaign.id}/engineering/'
    assert client.post(path + f'orders/{second.id}/move', data={'direction': 'up'}).status_code == 302
    assert [order.id for order in engineering.list_orders(campaign)] == [second.id, first.id]
    assert b'data-testid="engineering-order"' not in client.get(f'/campaigns/{other.id}/engineering/?tab=queue').data


def test_avenger_construction_workflow(client, real):
    from app.models import CampaignAvengerCell
    from app.services import avenger
    from tests.avenger_helpers import facility_id

    campaign = new_campaign('Avenger UI', 'wotc-standard')
    facility = facility_id(campaign, 'Laboratory')
    avenger.assign_facility(campaign, 'R1C1', facility, build_state='planned')
    cell = CampaignAvengerCell.query.filter_by(campaign_id=campaign.id, coordinate='R1C1').one()
    path = f'/campaigns/{campaign.id}/engineering/'
    response = client.post(path + 'orders', data={'work_type': 'facility_construction', 'target_object_id': facility, 'cell_id': cell.id, 'quantity': 1})
    assert response.status_code == 302
    order = engineering.list_orders(campaign)[0]
    assert b'R1C1' in client.get(path + '?tab=facilities').data
    detail = client.get(f'/campaigns/{campaign.id}/avenger/facilities/{facility}?cell=R1C1').get_data(as_text=True)
    assert f'cell_id={cell.id}' in detail
    assert client.post(path + f'orders/{order.id}/progress', data={'progress': 'completed'}).status_code == 302
    assert cell.build_state == 'built'


def test_facility_upgrade_picker_and_completed_upgrade(client, real):
    import json

    from app.extensions import db
    from app.models import CampaignAvengerCell, CatalogObjectType, ContentSource
    from app.services import avenger
    from app.services.effective_catalog import bump_version_for_sources
    from tests.avenger_helpers import facility_id

    campaign = new_campaign('Upgrades UI', 'wotc-standard')
    facility_id_value = facility_id(campaign, 'Laboratory')
    avenger.assign_facility(campaign, 'R1C1', facility_id_value, build_state='built')
    cell = CampaignAvengerCell.query.filter_by(campaign_id=campaign.id, coordinate='R1C1').one()
    source = ContentSource.query.filter_by(slug='xcom2-base').one()
    kind = CatalogObjectType.query.filter_by(slug='facility_upgrade').one()
    facility = db.session.get(CatalogObject, facility_id_value)
    upgrade = CatalogObject(source_id=source.id, type_id=kind.id, template_key='UIUpgrade', slug='ui-upgrade',
                            name='UI Upgrade', attributes=json.dumps({'facility_template_keys': [facility.template_key]}))
    db.session.add(upgrade)
    db.session.commit()
    bump_version_for_sources([source.id])
    path = f'/campaigns/{campaign.id}/engineering/'
    html = client.get(path + '?tab=facilities').get_data(as_text=True)
    assert 'UI Upgrade' in html and 'Plan upgrade' in html and 'Laboratory' in html
    response = client.post(path + 'orders', data={'work_type': 'facility_upgrade', 'target_object_id': upgrade.id, 'cell_id': cell.id})
    assert response.status_code == 302
    order = engineering.list_orders(campaign)[0]
    assert client.post(path + f'orders/{order.id}/progress', data={'progress': 'completed'}).status_code == 302
    assert order.target_object_id in engineering.completed_project_ids(campaign)
    assert cell.build_state == 'built'
    detail = client.get(f'/campaigns/{campaign.id}/avenger/facilities/{facility.id}?cell=R1C1')
    assert detail.status_code == 200 and b'UI Upgrade' in detail.data and b'Completed' in detail.data


def test_build_and_plan_links_use_existing_order(client, real):
    from app.services import builds, planning

    campaign = new_campaign('Links', 'wotc-standard')
    target = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    build = builds.create_build(campaign, 'weapon', base_object_id=target.id, name='Build target')
    plan = planning.save_plan(campaign, name='Equipment plan')
    planning.add_item(campaign, plan, target_type='build', build_id=build.id)
    order = engineering.create_order(campaign, work_type='manufacturing', target_object_id=target.id)
    with client.session_transaction() as session:
        session['active_campaign_id'] = campaign.id
    assert b'View Engineering Work' in client.get('/planning/').data
    assert b'Engineering: Shotgun' in client.get('/build-templates/').data
    page = client.get(f'/campaigns/{campaign.id}/engineering/?tab=queue')
    assert b'Equipment plan' in page.data
    assert len(engineering.list_orders(campaign)) == 1
    assert engineering.list_orders(campaign)[0].id == order.id


def test_special_characters_are_escaped_in_selector_and_graph(client, real):
    from app.extensions import db
    from app.models import CatalogObjectType, ContentSource

    campaign = new_campaign('Escaping', 'wotc-standard')
    source = ContentSource.query.filter_by(slug='xcom2-base').one()
    kind = CatalogObjectType.query.filter_by(slug='weapon').one()
    obj = CatalogObject(source_id=source.id, type_id=kind.id, template_key='UIEscape', slug='ui-escape', name='Rifle "</script><script>alert(1)</script>')
    db.session.add(obj)
    db.session.commit()
    from app.services.effective_catalog import bump_version_for_sources
    bump_version_for_sources([source.id])
    order = engineering.create_order(campaign, work_type='manufacturing', target_object_id=obj.id)
    path = f'/campaigns/{campaign.id}/engineering/'
    html = client.get(path).get_data(as_text=True)
    assert '</script><script>alert(1)</script>' not in html
    graph = client.get(path + f'orders/{order.id}/requirements').get_data(as_text=True)
    assert '</script><script>alert(1)</script>' not in graph
    assert r'\u003c/script\u003e' in graph


def test_missing_source_requirement_graph_and_selectors(client, real):
    from app.extensions import db
    from app.models import CatalogObjectType, ContentSource

    campaign = new_campaign('Missing graph', 'wotc-standard')
    source = ContentSource.query.filter_by(slug='lwotc').one()
    kind = CatalogObjectType.query.filter_by(slug='weapon').one()
    obj = CatalogObject(source_id=source.id, type_id=kind.id, template_key='MissingGraph', slug='missing-graph', name='Missing Gun')
    db.session.add(obj)
    db.session.commit()
    order = engineering.create_order(campaign, work_type='manufacturing', target_object_id=obj.id, allow_missing=True)
    response = client.get(f'/campaigns/{campaign.id}/engineering/orders/{order.id}/requirements')
    assert response.status_code == 200 and b'Missing content' in response.data
    assert source.name.encode() in response.data


def test_engineering_routes_isolated_and_csrf(app, client, real):
    first = new_campaign('A', 'wotc-standard')
    second = new_campaign('B', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    order = engineering.create_order(first, work_type='manufacturing', target_object_id=obj.id)
    assert client.post(f'/campaigns/{second.id}/engineering/orders/{order.id}/delete').status_code == 404
    app.config['WTF_CSRF_ENABLED'] = True
    assert client.post(f'/campaigns/{first.id}/engineering/orders', data={}).status_code == 400
