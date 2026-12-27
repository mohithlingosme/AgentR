"""Allowlisted environment configuration endpoints.

Only settings declared by :mod:`legalresearch.services.environment_config` can be read or
written. No endpoint accepts a filesystem path, accepts or returns raw ``.env`` content, or
returns a secret value. Mutations require a named human actor and a same-origin request.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.config import Settings, env_file_path
from legalresearch.services import projects as project_service
from legalresearch.services.environment_config import (
    ConfigError,
    EnvironmentConfigManager,
)

router = APIRouter(prefix="/environment-config", tags=["environment"])

_SAME_ORIGIN_FETCH_SITES = {"same-origin", "same-site", "none"}


class SettingValueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: Any


class ClearSettingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: str


def env_config_path() -> Path:
    """The one configuration file this manager may touch. Tests override this dependency."""
    path = env_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def get_environment_manager(
    env_path: Path = Depends(env_config_path),
) -> EnvironmentConfigManager:
    return EnvironmentConfigManager(env_path=env_path)


def _is_loopback_host(host: str | None) -> bool:
    return (host or "").strip().lower() in {"127.0.0.1", "localhost", "::1"}


def _origin_allowed(origin: str, request: Request, settings: Settings) -> bool:
    try:
        parsed = urlsplit(origin.strip())
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    if parsed.username or parsed.password or parsed.path not in {"", "/"}:
        return False
    candidate = f"{parsed.scheme}://{parsed.netloc}".lower()
    request_origin = f"{request.url.scheme}://{request.url.netloc}".lower()
    if candidate == request_origin:
        return True
    configured = {
        item.strip().rstrip("/").lower()
        for item in str(settings.api_cors_origins or "").split(",")
        if item.strip()
    }
    if candidate in configured:
        return True
    return _is_loopback_host(parsed.hostname) and _is_loopback_host(request.url.hostname)


def _guard(request: Request, settings: Settings, *, require_human: bool):
    fetch_site = str(request.headers.get("sec-fetch-site") or "").strip().lower()
    if fetch_site and fetch_site not in _SAME_ORIGIN_FETCH_SITES:
        return deps.refuse(
            403, "cross_origin_refused",
            "cross-site browser requests cannot read or change environment configuration.",
            request=request,
        )
    origin = request.headers.get("origin")
    if origin and not _origin_allowed(origin, request, settings):
        return deps.refuse(
            403, "cross_origin_refused",
            "only same-origin (or configured loopback development) requests may use environment configuration.",
            request=request,
        )
    if require_human:
        name, kind = deps.actor_identity(request.headers.get("x-actor"), request)
        if not name or kind != deps.USER:
            return deps.refuse(
                403, "human_actor_required",
                "Saving or clearing environment configuration requires a named human operator "
                "(send X-Actor and X-Actor-Kind: USER). Machine actors cannot change settings.",
                request=request,
            )
    return None


def _config_error(exc: ConfigError, request: Request):
    return deps.refuse(
        exc.status_code, exc.code, exc.message, request=request,
        errors=exc.errors or None,
    )


def _unexpected_error(request: Request):
    return deps.refuse(
        500, "environment_config_failed",
        "the configuration operation failed; the previous saved configuration was left unchanged.",
        request=request,
    )


def _audit_mutation(request: Request, session: Session, result: dict[str, Any]) -> None:
    """One audit row per successful save or clear. Metadata only; a value is never recorded."""
    setting = result.get("setting") or {}
    secret = bool(setting.get("secret"))
    env_name = str(result.get("env_name") or setting.get("env_name") or "")
    cleared = bool(result.get("cleared"))
    if cleared:
        action = "config.secret_cleared" if secret else "config.setting_cleared"
        operation = "clear"
    else:
        action = "config.secret_replaced" if secret else "config.setting_updated"
        operation = "replace" if result.get("replaced") else "configure"
    name, kind = deps.actor_identity(request.headers.get("x-actor"), request)
    project_service.audit(
        session, None, action,
        entity_type="environment_setting", entity_id=env_name,
        after={
            "env_name": env_name,
            "secret": secret,
            "operation": operation,
            "confirmed": cleared,
            "restart_required": bool(result.get("restart_required")),
            "source": setting.get("source"),
            "status": setting.get("status"),
            "value_recorded": False,
        },
        note="secret value never recorded" if secret else "",
        actor=name, actor_kind=kind,
    )


@router.get("", summary="Grouped configuration status with non-secret values and secret status only")
def environment_overview(
    request: Request,
    settings: Settings = Depends(deps.settings_dep),
    manager: EnvironmentConfigManager = Depends(get_environment_manager),
):
    denied = _guard(request, settings, require_human=False)
    if denied is not None:
        return denied
    try:
        return manager.overview(settings)
    except ConfigError as exc:
        return _config_error(exc, request)
    except Exception:
        return _unexpected_error(request)


@router.get("/schema", summary="Setting metadata: variable names, types, rules, groups, restart flags")
def environment_schema(
    request: Request,
    settings: Settings = Depends(deps.settings_dep),
    manager: EnvironmentConfigManager = Depends(get_environment_manager),
):
    denied = _guard(request, settings, require_human=False)
    if denied is not None:
        return denied
    try:
        return manager.schema_metadata()
    except ConfigError as exc:
        return _config_error(exc, request)
    except Exception:
        return _unexpected_error(request)


@router.get("/restart-status", summary="Whether saved configuration differs from the running process")
def environment_restart_status(
    request: Request,
    settings: Settings = Depends(deps.settings_dep),
    manager: EnvironmentConfigManager = Depends(get_environment_manager),
):
    denied = _guard(request, settings, require_human=False)
    if denied is not None:
        return denied
    try:
        return manager.restart_status(settings)
    except ConfigError as exc:
        return _config_error(exc, request)
    except Exception:
        return _unexpected_error(request)


@router.post("/settings/{env_name}/validate",
             summary="Validate a candidate value without writing it")
def environment_validate(
    env_name: str,
    payload: SettingValueRequest,
    request: Request,
    settings: Settings = Depends(deps.settings_dep),
    manager: EnvironmentConfigManager = Depends(get_environment_manager),
):
    denied = _guard(request, settings, require_human=True)
    if denied is not None:
        return denied
    try:
        return manager.validate(env_name, payload.value)
    except ConfigError as exc:
        return _config_error(exc, request)
    except Exception:
        return _unexpected_error(request)


@router.put("/settings/{env_name}", summary="Validate and save one allowlisted setting to .env")
def environment_update(
    env_name: str,
    payload: SettingValueRequest,
    request: Request,
    settings: Settings = Depends(deps.settings_dep),
    manager: EnvironmentConfigManager = Depends(get_environment_manager),
    session: Session = Depends(deps.db_session),
):
    denied = _guard(request, settings, require_human=True)
    if denied is not None:
        return denied
    try:
        result = manager.update(env_name, payload.value, settings)
        _audit_mutation(request, session, result)
        return result
    except ConfigError as exc:
        return _config_error(exc, request)
    except Exception:
        return _unexpected_error(request)


@router.delete("/settings/{env_name}",
               summary="Clear a saved setting after explicit confirmation")
def environment_clear(
    env_name: str,
    payload: ClearSettingRequest,
    request: Request,
    settings: Settings = Depends(deps.settings_dep),
    manager: EnvironmentConfigManager = Depends(get_environment_manager),
    session: Session = Depends(deps.db_session),
):
    denied = _guard(request, settings, require_human=True)
    if denied is not None:
        return denied
    try:
        result = manager.clear(env_name, payload.confirm, settings)
        _audit_mutation(request, session, result)
        return result
    except ConfigError as exc:
        return _config_error(exc, request)
    except Exception:
        return _unexpected_error(request)
