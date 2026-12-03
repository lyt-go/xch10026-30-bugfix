"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import archive, resource

# 固定路径（/api/archives、/api/restores 等）必须先注册，通用资源路由的
# /api/{module} 才能把它后面的动态路径正确分流。
ROUTERS = [archive, resource]
