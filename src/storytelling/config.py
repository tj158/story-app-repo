"""Runtime configuration from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _csv(name: str, default: str) -> list[str]:
    raw = os.getenv(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass
class Settings:
    mode: str = "gateway"
    role: str = "plot"  # plot | character | dialogue | critic
    http_host: str = "0.0.0.0"
    http_port: int = 8080

    pod_name: str = field(default_factory=lambda: os.getenv("POD_NAME", "local"))
    node_name: str = field(default_factory=lambda: os.getenv("NODE_NAME", "unknown"))
    namespace: str = "storytelling"

    project_id: str = "project-9c70954c-4c32-4214-8ff"
    vertex_location: str = "europe-west2"
    vertex_model: str = "gemini-3.5-flash"
    max_output_tokens: int = 256
    llm_rpm: int = 8
    llm_daily_cap: int = 80
    # Agents only call Vertex when a turn sets use_llm=true AND caps allow it.
    mock_llm: bool = False

    etcd_endpoints: list[str] = field(default_factory=list)
    nats_url: str = "nats://nats.storytelling.svc.cluster.local:4222"

    election_key: str = "/orchestrator/leader"
    election_ttl_s: int = 8
    propose_timeout_s: float = 25.0
    evaluate_timeout_s: float = 20.0
    mock_propose_timeout_s: float = 4.0
    mock_evaluate_timeout_s: float = 3.0

    ui_dir: str = "/app/ui"

    def __post_init__(self) -> None:
        if not self.etcd_endpoints:
            self.etcd_endpoints = [
                "etcd-0.etcd.storytelling.svc.cluster.local:2379",
                "etcd-1.etcd.storytelling.svc.cluster.local:2379",
                "etcd-2.etcd.storytelling.svc.cluster.local:2379",
            ]


def load_settings() -> Settings:
    return Settings(
        mode=os.getenv("APP_MODE", "gateway"),
        role=os.getenv("AGENT_ROLE", "plot"),
        http_host=os.getenv("HTTP_HOST", "0.0.0.0"),
        http_port=_int("HTTP_PORT", 8080),
        pod_name=os.getenv("POD_NAME", "local"),
        node_name=os.getenv("NODE_NAME", "unknown"),
        namespace=os.getenv("POD_NAMESPACE", "storytelling"),
        project_id=os.getenv("GOOGLE_CLOUD_PROJECT", os.getenv("PROJECT_ID", "project-9c70954c-4c32-4214-8ff")),
        vertex_location=os.getenv("VERTEX_LOCATION", "europe-west2"),
        vertex_model=os.getenv("VERTEX_MODEL", "gemini-3.5-flash"),
        max_output_tokens=_int("MAX_OUTPUT_TOKENS", 256),
        llm_rpm=_int("LLM_RPM", 8),
        llm_daily_cap=_int("LLM_DAILY_CAP", 80),
        mock_llm=_bool("MOCK_LLM", False),
        etcd_endpoints=_csv(
            "ETCD_ENDPOINTS",
            "etcd-0.etcd.storytelling.svc.cluster.local:2379,"
            "etcd-1.etcd.storytelling.svc.cluster.local:2379,"
            "etcd-2.etcd.storytelling.svc.cluster.local:2379",
        ),
        nats_url=os.getenv("NATS_URL", "nats://nats.storytelling.svc.cluster.local:4222"),
        election_ttl_s=_int("ELECTION_TTL_S", 8),
        propose_timeout_s=float(os.getenv("PROPOSE_TIMEOUT_S", "25")),
        evaluate_timeout_s=float(os.getenv("EVALUATE_TIMEOUT_S", "20")),
        ui_dir=os.getenv("UI_DIR", "/app/ui"),
    )
