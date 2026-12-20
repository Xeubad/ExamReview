"""平台内更新检查接口。"""

from fastapi import APIRouter, Depends, Query

from ..auth import require_user
from ..services.updater import check_for_update

router = APIRouter(prefix="/api", tags=["update"], dependencies=[Depends(require_user)])


@router.get("/update/check")
def update_check(force: bool = Query(False)):
    return check_for_update(force=force)
