from decimal import Decimal

import pytest

from app.models import CatalogObject
from app.services import inventory, soldiers
from tests.avenger_helpers import import_real_packs, new_campaign


@pytest.fixture
def real(seeded_db):
    import json

    from app.extensions import db

    import_real_packs()
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    attrs = json.loads(obj.attributes)
    attrs['ownership_model'] = 'individual'
    obj.attributes = json.dumps(attrs)
    db.session.commit()


def test_delete_campaign_with_inventory_history(real):
    from app.services import campaign_lifecycle

    campaign = new_campaign('Delete inventory', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    inventory.initialize(campaign, obj.id, 1)
    transaction = inventory.adjust(campaign, obj.id, 1, kind='acquisition')
    inventory.reverse(campaign, transaction.id)
    soldier = soldiers.create_soldier(campaign, name='Jane')
    inventory.allocate(campaign, soldier.id, obj.id)
    campaign_lifecycle.delete_campaign(campaign)


def test_reconciliation_replay_after_work_order_delete_does_not_credit_again(real):
    from app.services import engineering

    campaign = new_campaign('Replay identity', 'wotc-standard')
    weapon = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    material = CatalogObject.query.filter_by(template_key='CorpseSectoid').first()
    inventory.initialize(campaign, material.id, 4)
    first = engineering.create_order(campaign, work_type='manufacturing', target_object_id=weapon.id)
    old = engineering.record_expenditure(campaign, first, object_id=material.id, amount=1)
    old_key = f'expenditure:{old.id}'
    engineering.set_progress(campaign, first, 'cancelled')
    with pytest.raises(engineering.EngineeringError):
        engineering.delete_order(campaign, first)
    second = engineering.create_order(campaign, work_type='manufacturing', target_object_id=weapon.id)
    new = engineering.record_expenditure(campaign, second, object_id=material.id, amount=1)
    assert f'expenditure:{new.id}' != old_key
    assert inventory.balance(campaign, material.id).total == 2


def test_manufacturing_event_retry_and_correction_with_unknown_stock(real):
    from app.models import InventoryEngineeringReview, InventoryTransaction
    from app.services import engineering

    campaign = new_campaign('Manufacturing receipt', 'wotc-standard')
    item = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    order = engineering.create_order(campaign, work_type='manufacturing', target_object_id=item.id, quantity=2)
    engineering.set_progress(campaign, order, 'completed')
    outcome = engineering.record_outcome(campaign, order, object_id=item.id, quantity=2, request_key='manufacturing-outcome')
    key = f'outcome:{outcome.id}'
    review = InventoryEngineeringReview.query.filter_by(event_key=key).one()
    assert not inventory.balance(campaign, item.id).known
    inventory.review_event(campaign, key, 'apply')
    assert InventoryTransaction.query.filter_by(event_key=key).count() == 1
    correction = inventory.reverse(campaign, review.transaction_id, notes='Incorrect outcome')
    assert correction.reverses_id == review.transaction_id
    assert not inventory.balance(campaign, item.id).known
    inventory.initialize(campaign, item.id, 0)
    assert inventory.balance(campaign, item.id).total == 0
    inventory.review_event(campaign, key, 'apply')
    assert inventory.balance(campaign, item.id).total == 0


def test_squadwide_engineering_receipt_is_not_individual_stock(real):
    import json

    from app.extensions import db
    from app.models import InventoryEngineeringReview
    from app.services import engineering

    campaign = new_campaign('Squad-wide', 'wotc-standard')
    item = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    attrs = json.loads(item.attributes)
    attrs['ownership_model'] = 'squad_wide'
    item.attributes = json.dumps(attrs)
    db.session.commit()
    order = engineering.create_order(campaign, work_type='manufacturing', target_object_id=item.id)
    engineering.set_progress(campaign, order, 'completed')
    outcome = engineering.record_outcome(campaign, order, object_id=item.id, quantity=1)
    review = InventoryEngineeringReview.query.filter_by(event_key=f'outcome:{outcome.id}').one()
    assert review.status == 'clarification' and review.transaction_id is None
    assert not inventory.balance(campaign, item.id).known


def test_supply_expenditure_is_idempotent_and_correctable(real):
    from app.models import InventoryEngineeringReview, InventoryTransaction
    from app.services import engineering

    campaign = new_campaign('Supplies', 'wotc-standard')
    supplies = CatalogObject.query.filter_by(template_key='Supplies').first()
    assert supplies is not None
    item = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    inventory.initialize(campaign, supplies.id, 10)
    order = engineering.create_order(campaign, work_type='manufacturing', target_object_id=item.id)
    assert inventory.balance(campaign, supplies.id).total == 10
    expense = engineering.record_expenditure(campaign, order, object_id=supplies.id, amount=3, request_key='supplies-event')
    assert engineering.record_expenditure(campaign, order, object_id=supplies.id, amount=3, request_key='supplies-event').id == expense.id
    key = f'expenditure:{expense.id}'
    review = InventoryEngineeringReview.query.filter_by(event_key=key).one()
    inventory.review_event(campaign, key, 'apply')
    assert inventory.balance(campaign, supplies.id).total == 7
    assert InventoryTransaction.query.filter_by(event_key=key).count() == 1
    reversal = inventory.reverse(campaign, review.transaction_id, notes='Correction')
    assert reversal.reverses_id == review.transaction_id
    assert inventory.balance(campaign, supplies.id).total == 10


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


def test_reconciliation_replay_after_reversal_preserves_history(real):
    from app.models import InventoryEngineeringReview, InventoryTransaction
    from app.services import engineering

    campaign = new_campaign('Interrupted', 'wotc-standard')
    project = CatalogObject.query.filter_by(template_key='BattleScanner').first()
    output = CatalogObject.query.filter_by(template_key='BattleScannerItem').first()
    inventory.initialize(campaign, output.id, 0)
    order = engineering.create_order(campaign, work_type='proving_ground', target_object_id=project.id)
    engineering.set_progress(campaign, order, 'completed')
    event = engineering.record_outcome(campaign, order, object_id=output.id, quantity=1)
    review = InventoryEngineeringReview.query.filter_by(event_key=f'outcome:{event.id}').one()
    assert review.status == 'applied'
    ledger_id = review.transaction_id
    inventory.reverse(campaign, ledger_id)
    with pytest.raises(inventory.InventoryError):
        inventory.review_event(campaign, f'outcome:{event.id}', 'skipped')
    assert InventoryEngineeringReview.query.filter_by(id=review.id).one().status == 'applied'
    assert InventoryTransaction.query.filter_by(event_key=f'outcome:{event.id}').count() == 1


def test_manual_request_idempotency_and_rollback(real):
    campaign = new_campaign('Idempotency', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    inventory.initialize(campaign, obj.id, 1)
    row = inventory.adjust(campaign, obj.id, 1, kind='acquisition', request_key='request-1')
    duplicate = inventory.adjust(campaign, obj.id, 1, kind='acquisition', request_key='request-1')
    assert row.id == duplicate.id and inventory.balance(campaign, obj.id).total == 2
    with pytest.raises(inventory.InventoryError):
        inventory.adjust(campaign, obj.id, 2, kind='acquisition', request_key='request-1')
    assert inventory.balance(campaign, obj.id).total == 2


def test_concurrent_allocations_cannot_overdraw(app, real, tmp_path):
    import sqlite3
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from app.extensions import db
    from app.models import Campaign

    campaign = new_campaign('Concurrent', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    soldier = soldiers.create_soldier(campaign, name='Jane')
    inventory.initialize(campaign, obj.id, 1)
    campaign_id, object_id, soldier_id = campaign.id, obj.id, soldier.id
    database = tmp_path / 'concurrent-allocation.sqlite3'
    target = sqlite3.connect(str(database))
    db.session.connection().connection.driver_connection.backup(target)
    target.close()
    from unittest.mock import patch

    from sqlalchemy.pool import QueuePool

    from app.config import TestingConfig

    with (patch.object(TestingConfig, 'SQLALCHEMY_DATABASE_URI', f'sqlite:///{database}'),
          patch.object(TestingConfig, 'SQLALCHEMY_ENGINE_OPTIONS', {'poolclass': QueuePool}, create=True)):
        isolated_app = __import__('app').create_app('testing')
    barrier = Barrier(2)

    def attempt():
        with isolated_app.app_context():
            current = db.session.get(Campaign, campaign_id)
            barrier.wait(timeout=10)
            try:
                inventory.allocate(current, soldier_id, object_id, 1)
                return 'allocated'
            except inventory.InventoryError:
                return 'insufficient'
            finally:
                db.session.remove()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda ignored: attempt(), range(2)))
    assert sorted(results) == ['allocated', 'insufficient']
    with isolated_app.app_context():
        assert inventory.balance(db.session.get(Campaign, campaign_id), object_id).available == 0
        db.session.remove()
        db.engine.dispose()


def test_historical_events_are_reviewed_not_auto_posted(tmp_path, monkeypatch):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from app import create_app
    from app.extensions import db
    from app.models import InventoryEngineeringReview
    from app.services import engineering
    from app.services.seed import seed_dev

    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'history.sqlite3'))
    application = create_app('testing', instance_path=str(tmp_path / 'instance'))
    root = Path(__file__).resolve().parent.parent
    config = Config(str(root / 'migrations/alembic.ini'))
    config.set_main_option('script_location', str(root / 'migrations'))
    with application.app_context():
        command.upgrade(config, 'd39a091a1200')
        seed_dev()
        import_real_packs()
        campaign = new_campaign('Historical', 'wotc-standard')
        other = new_campaign('Other', 'wotc-standard')
        project = CatalogObject.query.filter_by(template_key='BattleScanner').first()
        output = CatalogObject.query.filter_by(template_key='BattleScannerItem').first()
        material = CatalogObject.query.filter_by(template_key='CorpseSectoid').first()
        order = engineering.create_order(campaign, work_type='proving_ground', target_object_id=project.id)
        engineering.set_progress(campaign, order, 'completed')
        with db.engine.begin() as connection:
            connection.execute(text("INSERT INTO engineering_outcomes (id,work_order_id,catalog_object_id,quantity,created_at) VALUES (21,:order,:obj,2,'2026-01-01')"), {'order': order.id, 'obj': output.id})
            connection.execute(text("INSERT INTO engineering_expenditures (id,work_order_id,catalog_object_id,amount,created_at) VALUES (31,:order,:obj,2,'2026-01-01')"), {'order': order.id, 'obj': material.id})
            connection.execute(text("INSERT INTO engineering_outcomes (id,work_order_id,catalog_object_id,quantity,created_at) VALUES (22,:order,:obj,1,'2026-01-01')"), {'order': order.id, 'obj': output.id})
        campaign_id, other_id, output_id, material_id = campaign.id, other.id, output.id, material.id
        db.session.remove()
        command.upgrade(config, 'head')
        from app.models import Campaign
        campaign, other = db.session.get(Campaign, campaign_id), db.session.get(Campaign, other_id)
        output, material = db.session.get(CatalogObject, output_id), db.session.get(CatalogObject, material_id)
        assert {row.event_key for row in InventoryEngineeringReview.query.all()} == {'outcome:21', 'outcome:22', 'expenditure:31'}
        assert not inventory.balance(campaign, output.id).known
        with pytest.raises(inventory.InventoryError):
            inventory.review_event(other, 'outcome:21', 'apply')
        inventory.initialize(campaign, output.id, 5)
        inventory.review_event(campaign, 'outcome:21', 'apply')
        inventory.review_event(campaign, 'outcome:21', 'apply')
        inventory.review_event(campaign, 'outcome:22', 'skipped')
        inventory.review_event(campaign, 'outcome:22', 'skipped')
        with pytest.raises(inventory.InventoryError):
            inventory.review_event(campaign, 'outcome:22', 'apply')
        assert inventory.balance(campaign, output.id).total == 7
        with pytest.raises(inventory.InventoryError):
            inventory.review_event(campaign, 'expenditure:31', 'apply')
        review = InventoryEngineeringReview.query.filter_by(event_key='expenditure:31').one()
        assert review.status == 'pending' and review.transaction_id is None
        inventory.review_event(campaign, 'expenditure:31', 'clarification', notes='Verify amount')
        assert InventoryEngineeringReview.query.filter_by(event_key='expenditure:31').one().status == 'clarification'
        inventory.initialize(campaign, material.id, 3)
        from sqlalchemy import event as sqlalchemy_event

        from app.models import InventoryTransaction

        def interrupt(session, context, instances):
            if any(isinstance(row, InventoryTransaction) and row.event_key == 'expenditure:31' for row in session.new):
                raise RuntimeError('simulated interruption')

        sqlalchemy_event.listen(db.session(), 'before_flush', interrupt)
        try:
            with pytest.raises(RuntimeError, match='simulated interruption'):
                inventory.review_event(campaign, 'expenditure:31', 'apply')
        finally:
            sqlalchemy_event.remove(db.session(), 'before_flush', interrupt)
        assert InventoryEngineeringReview.query.filter_by(event_key='expenditure:31').one().status == 'clarification'
        assert InventoryTransaction.query.filter_by(event_key='expenditure:31').count() == 0
        assert inventory.balance(campaign, material.id).total == 3
        applied = inventory.review_event(campaign, 'expenditure:31', 'apply')
        inventory.review_event(campaign, 'expenditure:31', 'apply')
        assert inventory.balance(campaign, material.id).total == 1
        correction = inventory.reverse(campaign, applied.transaction_id, notes='Correct reported expense')
        assert correction.reverses_id == applied.transaction_id
        assert inventory.balance(campaign, material.id).total == 3
        inventory.review_event(campaign, 'expenditure:31', 'apply')
        assert inventory.balance(campaign, material.id).total == 3
        with db.engine.connect() as connection:
            assert connection.execute(text('PRAGMA foreign_key_check')).all() == []
        db.session.remove()
        db.engine.dispose()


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


def test_planning_mixed_research_and_inventory_alternative(real):
    from app.extensions import db
    from app.models import (
        CatalogPrerequisiteGroup,
        CatalogPrerequisiteGroupMember,
        CatalogRelationshipType,
    )
    from app.services import planning, research
    from app.services.effective_catalog import bump_version_for_sources

    campaign = new_campaign('Mixed planning', 'wotc-standard')
    research_a = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    project_c = CatalogObject.query.filter_by(template_key='BattleScanner').first()
    item_b = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    target = CatalogObject(source_id=research_a.source_id, type_id=research_a.type_id,
                           template_key='InventoryMixedTarget', slug='inventory-mixed-target', name='Mixed target')
    db.session.add(target)
    db.session.flush()
    stock_type = CatalogRelationshipType.query.filter_by(slug='requires_resource').one()
    research_type = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    from app.models import CatalogRelationship
    db.session.add(CatalogRelationship(source_pack_id=target.source_id, source_object_id=research_a.id,
                    target_object_id=target.id, relationship_type_id=research_type.id, sort_order=0))
    root = CatalogPrerequisiteGroup(target_object_id=target.id, logic='OR', relationship_type_id=research_type.id, source_pack_id=target.source_id)
    db.session.add(root)
    db.session.flush()
    stock_group = CatalogPrerequisiteGroup(target_object_id=target.id, parent_group_id=root.id, logic='AND', relationship_type_id=stock_type.id, source_pack_id=target.source_id)
    db.session.add(stock_group)
    db.session.flush()
    db.session.add_all([CatalogPrerequisiteGroupMember(group_id=root.id, child_group_id=stock_group.id),
                        CatalogPrerequisiteGroupMember(group_id=root.id, catalog_object_id=project_c.id),
                        CatalogPrerequisiteGroupMember(group_id=stock_group.id, catalog_object_id=item_b.id, amount=1)])
    db.session.commit()
    bump_version_for_sources([target.source_id])
    plan = planning.save_plan(campaign, name='Mixed')
    objective = planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    research.complete_research(campaign, research_a.id)
    assert planning.evaluate_item(campaign, objective).readiness == 'unknown'
    inventory.initialize(campaign, item_b.id, 0)
    blocked = planning.evaluate_item(campaign, objective)
    assert blocked.readiness == 'blocked', (blocked.readiness, blocked.blockers)
    inventory.adjust(campaign, item_b.id, 1, kind='acquisition')
    result = planning.evaluate_item(campaign, objective)
    assert result.readiness == 'ready'
    assert target.name in result.actions
    from app.services import engineering
    order = engineering.create_order(campaign, work_type='proving_ground', target_object_id=project_c.id)
    engineering.set_progress(campaign, order, 'completed')
    inventory.adjust(campaign, item_b.id, -1, kind='consumption')
    assert planning.evaluate_item(campaign, objective).readiness == 'ready'


def test_owned_alternative_hides_missing_source_from_plan(real):
    from app.domain.requirements import RequirementGroup, RequirementLeaf
    from app.extensions import db
    from app.models import ContentSource
    from app.services import planning
    from app.services.dependency_index import DependencyIndex

    campaign = new_campaign('Owned alternative', 'wotc-standard')
    resource = CatalogObject.query.filter_by(template_key='CorpseSectoid').first()
    missing = CatalogObject.query.filter_by(source_id=ContentSource.query.filter_by(slug='lwotc').one().id).first()
    target = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    inventory.initialize(campaign, resource.id, 1)
    index = DependencyIndex(campaign, include_missing_requirements=True)
    index.requirement_map()[target.id] = [RequirementGroup('OR', (
        RequirementLeaf(resource.id, resource.name, 'requires_resource', gating=False, amount=1),
        RequirementLeaf(missing.id, missing.name, 'requires_research'),
    ))]
    result = planning._object_evaluation(index, target.id)
    assert result[0] == 'ready', result
    assert not any(missing.name in description for description in result[1])
    db.session.rollback()


def test_recorded_inventory_prerequisite_requires_owned_quantity(real):
    from app.domain.requirements import RequirementLeaf

    campaign = new_campaign('Owned gear', 'wotc-standard')
    item = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    leaf = RequirementLeaf(item.id, item.name, 'requires_owned', gating=True, amount=2)
    assert inventory.evaluate_requirements_for_inventory(campaign, [leaf], satisfied_ids=set()).state == 'unknown'
    inventory.initialize(campaign, item.id, 1)
    assert inventory.evaluate_requirements_for_inventory(campaign, [leaf], satisfied_ids=set()).state == 'shortage'
    inventory.adjust(campaign, item.id, 1, kind='acquisition')
    assert inventory.evaluate_requirements_for_inventory(campaign, [leaf], satisfied_ids=set()).state == 'satisfied'


def test_requirement_without_unit_does_not_assume_item_unit(real):
    import json

    from app.domain.requirements import RequirementLeaf
    from app.extensions import db

    campaign = new_campaign('Unknown unit', 'wotc-standard')
    resource = CatalogObject.query.filter_by(template_key='CorpseSectoid').first()
    attrs = json.loads(resource.attributes)
    attrs['inventory_unit'] = 'kg'
    resource.attributes = json.dumps(attrs)
    db.session.commit()
    inventory.initialize(campaign, resource.id, '5', unit='kg')
    unspecified = RequirementLeaf(resource.id, resource.name, 'requires_resource', gating=False, amount=2)
    specified = RequirementLeaf(resource.id, resource.name, 'requires_resource', gating=False, amount=2, unit='kg')
    assert inventory.evaluate_requirements_for_inventory(campaign, [unspecified], satisfied_ids=set()).state == 'unknown'
    assert inventory.evaluate_requirements_for_inventory(campaign, [specified], satisfied_ids=set()).state == 'satisfied'


def test_mixed_and_shortage_and_unknown_are_not_conflated(real):
    from app.domain.requirements import RequirementGroup, RequirementLeaf

    campaign = new_campaign('AND uncertainty', 'wotc-standard')
    first = CatalogObject.query.filter_by(template_key='CorpseSectoid').first()
    second = CatalogObject.query.filter_by(template_key='CorpseMuton').first()
    inventory.initialize(campaign, first.id, 0)
    roots = [RequirementGroup('AND', (RequirementLeaf(first.id, first.name, 'requires_resource', False, 1),
                                      RequirementLeaf(second.id, second.name, 'requires_resource', False, 1)))]
    result = inventory.evaluate_requirements_for_inventory(campaign, roots, satisfied_ids=set())
    assert result.state == 'shortage'
    assert any('not tracked' in text and second.name in text for text in result.descriptions)


def test_or_unknown_does_not_become_missing_because_other_branch_is_absent(real):
    from app.domain.requirements import RequirementGroup, RequirementLeaf
    from app.models import ContentSource

    campaign = new_campaign('OR missing', 'wotc-standard')
    resource = CatalogObject.query.filter_by(template_key='CorpseSectoid').first()
    source = ContentSource.query.filter_by(slug='lwotc').one()
    missing = CatalogObject.query.filter_by(source_id=source.id).first()
    choice = RequirementGroup('OR', (
        RequirementLeaf(resource.id, resource.name, 'requires_resource', gating=False, amount=1),
        RequirementLeaf(missing.id, missing.name, 'requires_research'),
    ))
    result = inventory.evaluate_requirements_for_inventory(campaign, [choice], satisfied_ids=set())
    assert result.state == 'unknown'
    assert all('missing content' not in description for description in result.descriptions)


def test_mixed_or_does_not_treat_research_as_free_stock(real):
    from app.domain.requirements import RequirementGroup, RequirementLeaf

    campaign = new_campaign('OR', 'wotc-standard')
    resource = CatalogObject.query.filter_by(template_key='CorpseSectoid').first()
    project = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    root = RequirementGroup('OR', (
        RequirementLeaf(resource.id, resource.name, 'requires_resource', gating=False, amount=2),
        RequirementLeaf(project.id, project.name, 'requires_research'),
    ))
    assert inventory.evaluate_requirements_for_inventory(campaign, [root], satisfied_ids=set()).state == 'unknown'
    inventory.initialize(campaign, resource.id, 0)
    assert inventory.evaluate_requirements_for_inventory(campaign, [root], satisfied_ids=set()).state == 'shortage'
    inventory.adjust(campaign, resource.id, 2, kind='acquisition')
    assert inventory.evaluate_requirements_for_inventory(campaign, [root], satisfied_ids=set()).state == 'satisfied'


def test_engineering_expenditure_retries_and_failed_rollback(real):
    from app.extensions import db
    from app.models import EngineeringExpenditure
    from app.services import engineering

    campaign = new_campaign('Expense', 'wotc-standard')
    project = CatalogObject.query.filter_by(template_key='BattleScanner').first()
    resource = CatalogObject.query.filter_by(template_key='CorpseSectoid').first()
    order = engineering.create_order(campaign, work_type='proving_ground', target_object_id=project.id)
    with pytest.raises(inventory.InventoryError):
        engineering.record_expenditure(campaign, order, object_id=resource.id, amount=2, request_key='expense-1')
    assert EngineeringExpenditure.query.count() == 0
    inventory.initialize(campaign, resource.id, 3)
    first = engineering.record_expenditure(campaign, order, object_id=resource.id, amount=2, request_key='expense-1')
    second = engineering.record_expenditure(campaign, order, object_id=resource.id, amount=2, request_key='expense-1')
    assert first.id == second.id and inventory.balance(campaign, resource.id).total == 1
    db.session.expire_all()


def test_parallel_historical_event_replay_posts_once(app, real, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from app.extensions import db
    from app.models import Campaign, InventoryEngineeringReview, InventoryTransaction
    from app.services import engineering

    campaign = new_campaign('Concurrent review', 'wotc-standard')
    project = CatalogObject.query.filter_by(template_key='BattleScanner').first()
    output = CatalogObject.query.filter_by(template_key='BattleScannerItem').first()
    inventory.initialize(campaign, output.id, 0)
    order = engineering.create_order(campaign, work_type='proving_ground', target_object_id=project.id)
    engineering.set_progress(campaign, order, 'completed')
    from app.models import EngineeringOutcome
    outcome = EngineeringOutcome(work_order_id=order.id, catalog_object_id=output.id, quantity=2)
    db.session.add(outcome)
    db.session.flush()
    key, campaign_id, output_id = f'outcome:{outcome.id}', campaign.id, output.id
    db.session.add(InventoryEngineeringReview(campaign_id=campaign_id, event_key=key, status='pending'))
    db.session.commit()
    import sqlite3
    from threading import Lock
    from unittest.mock import patch

    from sqlalchemy.pool import QueuePool

    from app.config import TestingConfig

    database = tmp_path / 'concurrent-review.sqlite3'
    source = db.session.connection().connection.driver_connection
    target = sqlite3.connect(str(database))
    source.backup(target)
    target.close()
    with (patch.object(TestingConfig, 'SQLALCHEMY_DATABASE_URI', f'sqlite:///{database}'),
          patch.object(TestingConfig, 'SQLALCHEMY_ENGINE_OPTIONS', {'poolclass': QueuePool}, create=True)):
        isolated_app = __import__('app').create_app('testing')
    barrier = Barrier(2)
    mutex = Lock()
    connection_ids = []

    def worker():
        with isolated_app.app_context():
            current = db.session.get(Campaign, campaign_id)
            connection = db.session.connection().connection.driver_connection
            with mutex:
                connection_ids.append(id(connection))
            barrier.wait(timeout=10)
            result = inventory.review_event(current, key, 'apply')
            return result.transaction_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda ignored: worker(), range(2)))
    assert results[0] == results[1]
    assert len(set(connection_ids)) == 2
    with isolated_app.app_context():
        copied_campaign = db.session.get(Campaign, campaign_id)
        assert inventory.balance(copied_campaign, output_id).total == 2
        assert InventoryTransaction.query.filter_by(event_key=key).count() == 1
        db.session.remove()
        db.engine.dispose()


def test_outcome_request_retries_do_not_duplicate(real):
    from app.services import engineering

    campaign = new_campaign('Retry', 'wotc-standard')
    project = CatalogObject.query.filter_by(template_key='BattleScanner').first()
    output = CatalogObject.query.filter_by(template_key='BattleScannerItem').first()
    inventory.initialize(campaign, output.id, 0)
    order = engineering.create_order(campaign, work_type='proving_ground', target_object_id=project.id)
    engineering.set_progress(campaign, order, 'completed')
    first = engineering.record_outcome(campaign, order, object_id=output.id, quantity=1, request_key='receipt-retry')
    second = engineering.record_outcome(campaign, order, object_id=output.id, quantity=1, request_key='receipt-retry')
    assert first.id == second.id
    assert inventory.balance(campaign, output.id).total == 1


def test_inventory_rejects_cross_campaign_dependency_index(real):
    from app.services.dependency_index import DependencyIndex

    first = new_campaign('Index first', 'wotc-standard')
    second = new_campaign('Index second', 'wotc-standard')
    obj = CatalogObject.query.filter_by(template_key='Shotgun_CV').first()
    with pytest.raises(inventory.InventoryError, match='different campaign'):
        inventory.balance(first, obj.id, index=DependencyIndex(second))
    with pytest.raises(inventory.InventoryError, match='different campaign'):
        inventory.evaluate_requirements_for_inventory(first, [], index=DependencyIndex(second))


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
