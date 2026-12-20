"""平台内更新检查与一键更新接口。"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query

from ..auth import require_admin, require_user
from ..services import update_control
from ..services.updater import check_for_update
from ..version import APP_VERSION

router = APIRouter(prefix="/api", tags=["update"], dependencies=[Depends(require_user)])


@router.get("/update/check")
def update_check(force: bool = Query(False)):
    return check_for_update(force=force)


def _status_payload() -> dict:
    available = update_control.agent_available()
    status = update_control.effective_status()
    if (
        isinstance(status, dict)
        and status.get("phase") in update_control.ACTIVE_PHASES
        and not available
    ):
        status = {
            **status,
            "phase": "failed",
            "step": "更新已中断",
            "detail": "更新代理未运行，请检查宿主机 examreview-updater 服务后重试",
            "finished_at": datetime.now(timezone.utc).isoformat(),
        }
    return {
        "current": APP_VERSION,
        "can_self_update": available,
        "status": status if isinstance(status, dict) else None,
    }


@router.get("/update/status")
def update_status():
    return _status_payload()


@router.post("/update/apply")
def update_apply(admin: dict = Depends(require_admin)):
    info = check_for_update(force=True)
    target = info.get("latest")
    if not target:
        raise HTTPException(status_code=409, detail=info.get("error") or "无法确定目标版本")
    if not info.get("has_update"):
        raise HTTPException(status_code=409, detail="当前已是最新版本")
    try:
        request = update_control.request_update(
            str(target), APP_VERSION, str(admin.get("name") or "")
        )
    except update_control.UpdateUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except update_control.UpdateBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"accepted": True, "request": request, "status": _status_payload()}
