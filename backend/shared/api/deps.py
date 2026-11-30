"""公共依赖。

v1 只有单库单用户，不再有登录/空间上下文；这里只转出数据库会话依赖。
"""

from __future__ import annotations

from shared.infrastructure.db.session import get_db

__all__ = ["get_db"]
