from kubernetes.client import (
    V1HTTPIngressPath,
    V1HTTPIngressRuleValue,
    V1Ingress,
    V1IngressBackend,
    V1IngressRule,
    V1IngressServiceBackend,
    V1IngressSpec,
    V1IngressTLS,
    V1ObjectMeta,
    V1ServiceBackendPort,
)

from app.main import ingress_to_app


def make_ingress(name="myapp", namespace="demo", annotations=None, host="myapp.example.com",
                 path="/", tls=False):
    backend = V1IngressBackend(
        service=V1IngressServiceBackend(name="svc", port=V1ServiceBackendPort(number=80))
    )
    rule = V1IngressRule(
        host=host,
        http=V1HTTPIngressRuleValue(
            paths=[V1HTTPIngressPath(path=path, path_type="Prefix", backend=backend)]
        ),
    ) if host else None
    return V1Ingress(
        metadata=V1ObjectMeta(name=name, namespace=namespace, annotations=annotations or {}),
        spec=V1IngressSpec(
            rules=[rule] if rule else [],
            tls=[V1IngressTLS(hosts=[host])] if tls else None,
        ),
    )


def test_basic_http_url():
    app = ingress_to_app(make_ingress())
    assert app["url"] == "http://myapp.example.com/"
    assert app["name"] == "myapp"
    assert app["group"] == "Apps"
    assert app["namespace"] == "demo"


def test_tls_gives_https():
    app = ingress_to_app(make_ingress(tls=True))
    assert app["url"] == "https://myapp.example.com/"


def test_annotations_win():
    app = ingress_to_app(make_ingress(annotations={
        "porthole.io/name": "My App",
        "porthole.io/description": "desc",
        "porthole.io/group": "Tools",
        "porthole.io/icon": "🚀",
        "porthole.io/url": "https://override.example.com/x",
        "porthole.io/weight": "5",
    }))
    assert app["name"] == "My App"
    assert app["description"] == "desc"
    assert app["group"] == "Tools"
    assert app["icon"] == "🚀"
    assert app["url"] == "https://override.example.com/x"
    assert app["weight"] == 5


def test_subpath():
    app = ingress_to_app(make_ingress(path="/grafana"))
    assert app["url"] == "http://myapp.example.com/grafana"


def test_regex_path_is_stripped():
    app = ingress_to_app(make_ingress(path="/app(/|$)(.*)"))
    assert app["url"] == "http://myapp.example.com/app"


def test_no_host_no_url_returns_none():
    assert ingress_to_app(make_ingress(host=None)) is None
