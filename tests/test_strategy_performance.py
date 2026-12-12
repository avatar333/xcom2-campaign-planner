from sqlalchemy import event

from app.extensions import db
from app.models import CatalogObject, CatalogRelationship, CatalogRelationshipType
from app.services import planning, strategy
from app.services.effective_catalog import bump_version_for_sources
from tests.avenger_helpers import import_real_packs, new_campaign


def test_strategy_shared_goal_query_growth_is_bounded(seeded_db):
    import_real_packs()
    campaign = new_campaign('Strategy query budget', 'wotc-standard')
    prerequisite = CatalogObject.query.filter_by(template_key='AlienBiotech').first()
    target = CatalogObject(source_id=prerequisite.source_id, type_id=prerequisite.type_id,
                           template_key='BudgetTarget', slug='budget-target', name='Budget target')
    db.session.add(target)
    db.session.flush()
    relation = CatalogRelationshipType.query.filter_by(slug='requires_research').one()
    db.session.add(CatalogRelationship(source_object_id=prerequisite.id, target_object_id=target.id,
                                       relationship_type_id=relation.id, source_pack_id=target.source_id, sort_order=0))
    db.session.commit()
    bump_version_for_sources([target.source_id])
    plan = planning.save_plan(campaign, name='Shared target')
    planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
    counter = {'count': 0}

    def count_query(connection, cursor, statement, parameters, context, executemany):
        counter['count'] += 1

    event.listen(db.engine, 'before_cursor_execute', count_query)
    try:
        initial = strategy.recommend(campaign)
        assert initial == strategy.recommend(campaign)
        for unused in range(4):
            planning.add_item(campaign, plan, target_type='catalog', object_id=target.id)
        counter['count'] = 0
        recommendations = strategy.recommend(campaign)
        assert counter['count'] < 900
        candidate = next(item for item in recommendations if item.target_id == prerequisite.id)
        assert len(candidate.goal_ids) == 5
    finally:
        event.remove(db.engine, 'before_cursor_execute', count_query)
