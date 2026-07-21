"""运维监控：Docker 容器健康状态与日志查询（基于 aiodocker 异步客户端）

通过挂载 /var/run/docker.sock（只读）访问宿主 Docker 引擎，提供：
- list_containers(): 列出本项目所有容器及健康状态
- get_container_logs(name, tail): 拉取容器最近 N 行日志（文本）
"""
from __future__ import annotations
import os
from typing import Any, Optional
import aiodocker

# 项目容器前缀（docker compose 默认使用 <project_name>-<service>-<index>）
# 本项目目录名为 rag-knowlg，compose project 默认为 rag-knowlg
_PROJECT_PREFIX_CANDIDATES = ("rag-knowlg", "rag_knowlg", "ragknowlg")


def _is_project_container(c: dict) -> bool:
    """判断容器是否属于本项目（按 compose project label 或 name 前缀）"""
    labels = (c.get("Labels") or {}) if isinstance(c.get("Labels"), dict) else {}
    if labels.get("com.docker.compose.project"):
        proj = labels["com.docker.compose.project"].lower().replace("-", "").replace("_", "")
        return any(p.replace("-", "").replace("_", "") == proj for p in _PROJECT_PREFIX_CANDIDATES)
    name = (c.get("Names") or [""])[0].lstrip("/")
    return any(name.startswith(p) for p in _PROJECT_PREFIX_CANDIDATES)


def _map_health_status(c: dict) -> tuple[str, str]:
    """映射 Docker 容器状态为统一的健康标签

    返回 (status, health):
        status: running / exited / created / paused / restarting / dead
        health: healthy / unhealthy / starting / no-healthcheck / unknown
    """
    state = c.get("State") or "unknown"
    status = state
    health_status = c.get("Health") or "no-healthcheck"
    if isinstance(c.get("Status"), str) and "Health" in c.get("Status", ""):
        # Status 形如 "Up 2 minutes (unhealthy)"
        if "(unhealthy)" in c["Status"]:
            health_status = "unhealthy"
        elif "(healthy)" in c["Status"]:
            health_status = "healthy"
        elif "(starting)" in c["Status"]:
            health_status = "starting"
    return status, health_status


async def list_containers(include_all: bool = False) -> list[dict]:
    """列出本项目所有容器

    include_all=True 时包括已停止的容器（用于排查启动失败）
    """
    async with aiodocker.Docker() as docker:
        containers = await docker.containers.list(all=include_all)
        items: list[dict] = []
        for c in containers:
            # _container 是 aiodocker 内部原始 dict
            raw = c._container if hasattr(c, "_container") else {}
            if not _is_project_container(raw):
                continue
            status, health = _map_health_status(raw)
            labels = raw.get("Labels") or {}
            names = raw.get("Names") or []
            name = (names[0] if names else "").lstrip("/")
            # 解析端口映射
            ports: list[str] = []
            for port_info in (raw.get("Ports") or []):
                if port_info.get("PublicPort"):
                    ports.append(f"{port_info['PublicPort']}->{port_info.get('PrivatePort', '')}/tcp")
                elif port_info.get("PrivatePort"):
                    ports.append(f"{port_info['PrivatePort']}/tcp")
            items.append({
                "id": raw.get("Id", "")[:12],
                "name": name,
                "service": labels.get("com.docker.compose.service", ""),
                "image": raw.get("Image", ""),
                "status": status,
                "health": health,
                "status_text": raw.get("Status", ""),
                "started_at": raw.get("StartedAt"),
                "finished_at": raw.get("FinishedAt"),
                "ports": ports,
                # 统一展示用 health_label:
                #   running + healthy/no-healthcheck → "运行中"
                #   running + unhealthy → "健康检查失败"
                #   running + starting → "启动中"
                #   exited / dead → "已停止/启动失败"
                "health_label": _health_label(status, health),
            })
        # 服务名排序
        items.sort(key=lambda x: (x.get("service") or x.get("name") or ""))
        return items


def _health_label(status: str, health: str) -> str:
    if status == "running":
        if health == "unhealthy":
            return "unhealthy"
        if health == "starting":
            return "starting"
        return "running"
    if status in ("exited", "dead"):
        return "failed"
    if status == "restarting":
        return "restarting"
    if status == "created":
        return "created"
    if status == "paused":
        return "paused"
    return status


async def get_container_by_name(name: str) -> Optional[dict]:
    """按容器名/service 名查找单个容器"""
    containers = await list_containers(include_all=True)
    # 优先精确匹配 name
    for c in containers:
        if c["name"] == name or c["name"].endswith(f"-{name}-1") or c["name"].endswith(f"_{name}_1"):
            return c
    # 其次匹配 service label
    for c in containers:
        if c.get("service") == name:
            return c
    # 模糊匹配 name 包含
    for c in containers:
        if name in c["name"]:
            return c
    return None


async def get_container_logs(name: str, tail: int = 500, since: Optional[str] = None) -> str:
    """获取容器最近 N 行日志（纯文本）

    tail: 取最近多少行
    since: ISO8601 时间戳字符串（仅取该时间之后的日志）
    """
    async with aiodocker.Docker() as docker:
        # 通过 service/name 找到容器
        c = await get_container_by_name(name)
        if not c:
            raise FileNotFoundError(f"未找到容器: {name}")
        container = await docker.containers.get(c["name"])
        kwargs: dict[str, Any] = {"stdout": True, "stderr": True, "tail": str(tail)}
        if since:
            kwargs["since"] = since
        logs = await container.log(**kwargs)
        # aiodocker 返回 list[str]
        return "".join(logs) if isinstance(logs, list) else str(logs)
