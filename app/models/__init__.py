"""Model package: import order establishes FK target visibility for Alembic autogenerate.

Catalog/assets first (no dependency on campaign/strategy), then campaign
tables (reference catalog/assets), then strategy tables (reference catalog)
and the campaign<->strategy link table last.
"""
from app.models.assets import Asset, ObjectAsset
from app.models.campaign import (
    BuildTemplate,
    Campaign,
    CampaignAvengerCell,
    CampaignBuild,
    CampaignBuildSelection,
    CampaignBuildSlot,
    CampaignContentSource,
    CampaignEvent,
    CampaignObjectState,
    CampaignPlan,
    CampaignPlanItem,
    CampaignResearchQueueItem,
    CampaignSoldier,
    CampaignSoldierBuild,
    CampaignSoldierLoadout,
    CampaignSoldierStat,
    CampaignStrategyProfile,
)
from app.models.catalog import (
    CatalogAttributeDefinition,
    CatalogObject,
    CatalogObjectTag,
    CatalogObjectType,
    CatalogPrerequisiteGroup,
    CatalogPrerequisiteGroupMember,
    CatalogRelationship,
    CatalogRelationshipType,
    CatalogSoldierStatProfile,
    ContentSource,
    ContentSourceRelation,
)
from app.models.engineering import EngineeringExpenditure, EngineeringOutcome, EngineeringWorkOrder
from app.models.inventory import (
    InventoryAllocation,
    InventoryEngineeringReview,
    InventoryTransaction,
)
from app.models.strategy import (
    CampaignStrategyPreferences,
    StrategyFeedback,
    StrategyProfile,
    StrategyRecommendation,
)

__all__ = [
    "Asset",
    "BuildTemplate",
    "Campaign",
    "CampaignAvengerCell",
    "CampaignBuild",
    "CampaignBuildSelection",
    "CampaignBuildSlot",
    "CampaignContentSource",
    "CampaignEvent",
    "CampaignObjectState",
    "CampaignPlan",
    "CampaignPlanItem",
    "CampaignResearchQueueItem",
    "CampaignSoldier",
    "CampaignSoldierBuild",
    "CampaignSoldierLoadout",
    "CampaignSoldierStat",
    "CampaignStrategyPreferences",
    "CampaignStrategyProfile",
    "CatalogAttributeDefinition",
    "CatalogObject",
    "CatalogObjectTag",
    "CatalogObjectType",
    "CatalogPrerequisiteGroup",
    "CatalogPrerequisiteGroupMember",
    "CatalogRelationship",
    "CatalogRelationshipType",
    "CatalogSoldierStatProfile",
    "ContentSource",
    "ContentSourceRelation",
    "EngineeringExpenditure",
    "EngineeringOutcome",
    "EngineeringWorkOrder",
    "InventoryAllocation",
    "InventoryEngineeringReview",
    "InventoryTransaction",
    "ObjectAsset",
    "StrategyFeedback",
    "StrategyProfile",
    "StrategyRecommendation",
]
