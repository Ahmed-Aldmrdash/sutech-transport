from fastapi import APIRouter

from app.api.v1.client_errors import router as client_errors_router
from app.api.v1.health import router as health_router
from app.modules.assistant.router import router as assistant_router
from app.modules.auth.router import profile_router, router as auth_router
from app.modules.community.router import router as community_router
from app.modules.imports.router import router as imports_router
from app.modules.platform.router import router as platform_router
from app.modules.operations.planning_router import router as planning_router
from app.modules.operations.router import router as operations_router
from app.modules.reports.router import router as reports_router
from app.modules.sos.router import router as sos_router
from app.modules.subscriptions.router import router as subscriptions_router
from app.modules.stats.overview_router import router as overview_router
from app.modules.stats.router import router as stats_router
from app.modules.tracking.router import router as tracking_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(client_errors_router)
api_router.include_router(auth_router)
api_router.include_router(profile_router)
api_router.include_router(community_router)
api_router.include_router(operations_router)
api_router.include_router(planning_router)
api_router.include_router(tracking_router)
api_router.include_router(sos_router)
api_router.include_router(subscriptions_router)
api_router.include_router(assistant_router)
api_router.include_router(reports_router)
api_router.include_router(stats_router)
api_router.include_router(overview_router)
api_router.include_router(imports_router)
api_router.include_router(platform_router)
