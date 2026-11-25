"""Checks on the provisioned Grafana dashboards (monitoring/grafana/)."""

import json
import re
from pathlib import Path

import pytest

GRAFANA = Path(__file__).resolve().parent.parent / "monitoring" / "grafana"
DASHBOARDS = sorted((GRAFANA / "dashboards").glob("*.json"))
IPV4 = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def provisioned_datasource_uid():
    text = (GRAFANA / "provisioning" / "datasources" / "prometheus.yml").read_text(encoding="utf-8")
    return re.search(r"^\s+uid:\s*(\S+)", text, re.MULTILINE).group(1)


def test_five_dashboards_with_unique_uids():
    titles = sorted(load(p)["title"] for p in DASHBOARDS)
    assert titles == ["Interfaces", "Latency", "Linux VM", "Monitoring health", "Overview"]
    uids = [load(p)["uid"] for p in DASHBOARDS]
    assert len(set(uids)) == len(uids)


@pytest.mark.parametrize("path", DASHBOARDS, ids=lambda p: p.name)
def test_panels_use_the_provisioned_datasource(path):
    uid = provisioned_datasource_uid()
    for panel in load(path)["panels"]:
        assert panel["datasource"]["uid"] == uid, panel["title"]
        for target in panel["targets"]:
            assert target["datasource"]["uid"] == uid, panel["title"]
            assert target["expr"].strip(), panel["title"]


@pytest.mark.parametrize("path", DASHBOARDS, ids=lambda p: p.name)
def test_dashboard_is_read_only_and_has_no_variables(path):
    # Variables would query the datasource API, which nginx refuses to anonymous visitors.
    dashboard = load(path)
    assert dashboard["editable"] is False
    assert dashboard["templating"]["list"] == []


@pytest.mark.parametrize("path", DASHBOARDS, ids=lambda p: p.name)
def test_dashboard_holds_no_address(path):
    assert not IPV4.search(path.read_text(encoding="utf-8"))
