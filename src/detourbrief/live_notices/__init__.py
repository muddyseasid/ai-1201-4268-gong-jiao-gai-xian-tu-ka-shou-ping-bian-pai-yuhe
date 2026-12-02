"""同一公告家族优先当前有效且签发更近的图卡"""

from .service import apply_patch, evaluate

__all__ = ("apply_patch", "evaluate")
