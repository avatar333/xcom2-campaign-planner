from decimal import Decimal

import pytest

from app.models import CatalogObject
from app.services import inventory, soldiers
from tests.avenger_helpers import import_real_packs, new_campaign


@pytest.fixture
def real(seeded_db):
    import_real_packs()


def test_unknown_zero_and_ledger(real):
    campaign = new_campaign('Stock', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    assert not inventory.balance(campaign, obj.id).known
    inventory.initialize(campaign, obj.id, 0)
    assert inventory.balance(campaign, obj.id).total == 0
    receipt = inventory.adjust(campaign, obj.id, 3, kind='acquisition')
    inventory.adjust(campaign, obj.id, -1, kind='consumption')
    assert inventory.balance(campaign, obj.id).total == 2
    with pytest.raises(inventory.InventoryError):
        inventory.adjust(campaign, obj.id, -3, kind='disposal')
    with pytest.raises(inventory.InventoryError):
        inventory.reverse(campaign, receipt.id)
    inventory.adjust(campaign, obj.id, 1, kind='acquisition')
    inventory.reverse(campaign, receipt.id)
    assert inventory.balance(campaign, obj.id).total == 0


def test_engineering_event_is_stable_and_idempotent(real):
    from app.services import engineering

    campaign = new_campaign('Events', 'wotc-standard')
    project = CatalogObject.query.filter_by(template_key='BattleScanner').first()
    output = CatalogObject.query.filter_by(template_key='BattleScannerItem').first()
    inventory.initialize(campaign, output.id, 0)
    order = engineering.create_order(campaign, work_type='proving_ground', target_object_id=project.id)
    engineering.set_progress(campaign, order, 'completed')
    event = engineering.record_outcome(campaign, order, object_id=output.id, quantity=2)
    key = f'outcome:{event.id}'
    assert inventory.engineering_events(campaign)[0].key == key
    inventory.review_event(campaign, key, 'apply')
    inventory.review_event(campaign, key, 'apply')
    assert inventory.balance(campaign, output.id).total == 2


def test_allocation_and_campaign_isolation(real):
    first = new_campaign('First', 'wotc-standard')
    second = new_campaign('Second', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    soldier = soldiers.create_soldier(first, name='Jane')
    inventory.initialize(first, obj.id, 2)
    row = inventory.allocate(first, soldier.id, obj.id, 1)
    assert inventory.balance(first, obj.id).available == Decimal(1)
    assert inventory.balance(first, obj.id).total == Decimal(2)
    assert not inventory.balance(second, obj.id).known
    with pytest.raises(inventory.InventoryError):
        inventory.allocate(second, soldier.id, obj.id)
    inventory.release(first, row.id)
    assert inventory.balance(first, obj.id).available == 2
