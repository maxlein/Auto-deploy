"""Porthole — a self-updating app portal for Kubernetes.

Watches Ingress resources carrying the opt-in label (default:
``porthole/enabled=true``) and exposes them as a browsable catalog.
Display metadata is read from annotations, e.g.::

    metadata:
      labels:
        porthole/enabled: "true"
      annotations:
        porthole.io/name: "My Prototype"
        porthole.io/description: "Short pitch shown on the card"
        porthole.io/group: "Prototypes"
        porthole.io/icon: "🧪"          # emoji or an image URL

Configuration (environment variables):

    PORTHOLE_TITLE              Page title (default: "Porthole")
    PORTHOLE_LABEL_SELECTOR     Ingress label selector (default: "porthole/enabled=true")
    PORTHOLE_ANNOTATION_PREFIX  Annotation prefix (default: "porthole.io")
    PORTHOLE_NAMESPACES         Comma-separated namespace allowlist (default: all)
    PORTHOLE_DEMO               "true" serves built-in sample data, no cluster needed
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

log = logging.getLogger("porthole")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

TITLE = os.environ.get("PORTHOLE_TITLE", "Porthole")
LABEL_SELECTOR = os.environ.get("PORTHOLE_LABEL_SELECTOR", "porthole/enabled=true")
ANNOTATION_PREFIX = os.environ.get("PORTHOLE_ANNOTATION_PREFIX", "porthole.io")
NAMESPACES = [ns.strip() for ns in os.environ.get("PORTHOLE_NAMESPACES", "").split(",") if ns.strip()]
DEMO_MODE = os.environ.get("PORTHOLE_DEMO", "").lower() in ("1", "true", "yes")

STATIC_DIR = Path(__file__).parent / "static"

# namespace/name -> app dict, maintained by the watcher thread
_apps: dict[str, dict] = {}
_apps_lock = threading.Lock()
_watcher_healthy = threading.Event()


def _annotation(annotations: dict | None, key: str) -> str | None:
    if not annotations:
        return None
    return annotations.get(f"{ANNOTATION_PREFIX}/{key}")


def ingress_to_app(ingress) -> dict | None:
    """Convert a V1Ingress into a portal card, or None if no URL can be derived."""
    meta = ingress.metadata
    annotations = meta.annotations or {}
    spec = ingress.spec

    url = _annotation(annotations, "url")
    host = None
    if url is None and spec is not None:
        tls_hosts = set()
        for tls in spec.tls or []:
            tls_hosts.update(tls.hosts or [])
        for rule in spec.rules or []:
            if not rule.host:
                continue
            host = rule.host
            scheme = "https" if (host in tls_hosts or tls_hosts) else "http"
            path = "/"
            http = rule.http
            if http and http.paths:
                raw = http.paths[0].path or "/"
                # strip regex-ish suffixes used with some controllers, e.g. /app(/|$)(.*)
                path = raw.split("(")[0] or "/"
            url = f"{scheme}://{host}{path}"
            break

    if url is None:
        return None

    return {
        "id": f"{meta.namespace}/{meta.name}",
        "name": _annotation(annotations, "name") or meta.name,
        "description": _annotation(annotations, "description") or "",
        "group": _annotation(annotations, "group") or "Apps",
        "icon": _annotation(annotations, "icon") or "",
        "url": url,
        "host": host,
        "namespace": meta.namespace,
        "weight": int(_annotation(annotations, "weight") or 0),
    }


def _handle_event(event_type: str, ingress) -> None:
    key = f"{ingress.metadata.namespace}/{ingress.metadata.name}"
    with _apps_lock:
        if event_type == "DELETED":
            _apps.pop(key, None)
            log.info("removed %s", key)
            return
        app_entry = ingress_to_app(ingress)
        if app_entry is None:
            _apps.pop(key, None)
            log.warning("ignoring %s: no host/url derivable", key)
        else:
            _apps[key] = app_entry
            log.info("upserted %s -> %s", key, app_entry["url"])


def _watch_loop() -> None:
    from kubernetes import client, config, watch

    try:
        config.load_incluster_config()
        log.info("using in-cluster kubernetes config")
    except config.ConfigException:
        config.load_kube_config()
        log.info("using local kubeconfig")

    api = client.NetworkingV1Api()

    while True:
        try:
            # Full resync: list, replace state, then watch from that version.
            result = api.list_ingress_for_all_namespaces(label_selector=LABEL_SELECTOR)
            fresh = {}
            for ing in result.items:
                if NAMESPACES and ing.metadata.namespace not in NAMESPACES:
                    continue
                entry = ingress_to_app(ing)
                if entry:
                    fresh[entry["id"]] = entry
            with _apps_lock:
                _apps.clear()
                _apps.update(fresh)
            _watcher_healthy.set()
            log.info("resynced, %d app(s) listed", len(fresh))

            w = watch.Watch()
            for event in w.stream(
                api.list_ingress_for_all_namespaces,
                label_selector=LABEL_SELECTOR,
                resource_version=result.metadata.resource_version,
                timeout_seconds=300,
            ):
                ing = event["object"]
                if NAMESPACES and ing.metadata.namespace not in NAMESPACES:
                    continue
                _handle_event(event["type"], ing)
        except Exception:
            _watcher_healthy.clear()
            log.exception("watch failed, retrying in 5s")
            time.sleep(5)


def _load_demo_data() -> None:
    demo = [
        ("🧪", "Prototype X", "Experimental recommendation engine", "Prototypes", "https://proto-x.example.com/"),
        ("📊", "Metrics Explorer", "Ad-hoc dashboards over the data lake", "Tools", "https://metrics.example.com/"),
        ("🤖", "LLM Playground", "Try our fine-tuned models", "Prototypes", "https://llm.example.com/"),
        ("📚", "Internal Docs", "Team handbook and runbooks", "Docs", "https://docs.example.com/"),
    ]
    with _apps_lock:
        for i, (icon, name, desc, group, url) in enumerate(demo):
            _apps[f"demo/{i}"] = {
                "id": f"demo/{i}", "name": name, "description": desc, "group": group,
                "icon": icon, "url": url, "host": url.split("/")[2], "namespace": "demo", "weight": 0,
            }
    _watcher_healthy.set()


from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if DEMO_MODE:
        log.info("demo mode: serving sample data")
        _load_demo_data()
    else:
        threading.Thread(target=_watch_loop, name="ingress-watcher", daemon=True).start()
    yield


app = FastAPI(title=TITLE, lifespan=lifespan)


@app.get("/api/apps")
def list_apps() -> dict:
    with _apps_lock:
        apps = sorted(_apps.values(), key=lambda a: (a["group"].lower(), -a["weight"], a["name"].lower()))
    return {
        "title": TITLE,
        "apps": apps,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "watcher": "ready" if _watcher_healthy.is_set() else "starting"}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
