"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import business, resource, stop_proxy

# 专用跨模块路由必须排在通用 /api/{module} 动态路由之前，
# 否则 /api/business/... 这类两段式固定路径可能被资源详情路由抢先校验。
ROUTERS = [
    stop_proxy.router,
    stop_proxy.business_router,
    business.router,
    resource.router,
]
