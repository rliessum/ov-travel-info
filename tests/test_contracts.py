"""Structural, translation, Hassfest, HACS, and security contract tests."""
from __future__ import annotations

import ast
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
from unittest.mock import MagicMock, PropertyMock, patch

import pytest
import yaml

from custom_components.ret_ns_departures import (
    api_ns,
    binary_sensor,
    config_flow,
    const,
    coordinator,
    diagnostics,
    sensor,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = REPO_ROOT / "custom_components" / "ret_ns_departures"
TRANSLATIONS_DIR = PACKAGE_DIR / "translations"
PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)")
SENSITIVE_TOKENS = ("key", "secret", "token", "password")
SKIP_MD_DIRS = frozenset({".git", ".venv", ".venv-ci", ".pytest_cache", ".verify"})


def _flatten_strings(node: Any, prefix: str = "") -> dict[str, str]:
    """Flatten nested JSON translation dicts into dotted-path -> string maps."""
    items: dict[str, str] = {}
    if isinstance(node, dict):
        for key, value in node.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            items.update(_flatten_strings(value, path))
    elif isinstance(node, str):
        items[prefix] = node
    return items


def test_no_strings_json_duplicate_source() -> None:
    """Translations live exclusively in translations/en.json and translations/nl.json."""
    assert not (PACKAGE_DIR / "strings.json").exists(), (
        "Remove custom_components/ret_ns_departures/strings.json; "
        "edit translations/en.json and translations/nl.json directly."
    )


def test_bilingual_translation_key_and_placeholder_parity() -> None:
    """English and Dutch translation files must have identical key trees and placeholders."""
    en_data = json.loads((TRANSLATIONS_DIR / "en.json").read_text(encoding="utf-8"))
    nl_data = json.loads((TRANSLATIONS_DIR / "nl.json").read_text(encoding="utf-8"))

    en_flat = _flatten_strings(en_data)
    nl_flat = _flatten_strings(nl_data)

    assert set(en_flat) == set(nl_flat), (
        f"Translation keys out of sync: "
        f"only_in_en={sorted(set(en_flat) - set(nl_flat))}, "
        f"only_in_nl={sorted(set(nl_flat) - set(en_flat))}"
    )

    for key, en_text in en_flat.items():
        nl_text = nl_flat[key]
        assert en_text.strip(), f"Empty English translation at {key}"
        assert nl_text.strip(), f"Empty Dutch translation at {key}"
        en_vars = set(PLACEHOLDER_RE.findall(en_text))
        nl_vars = set(PLACEHOLDER_RE.findall(nl_text))
        assert en_vars == nl_vars, (
            f"Placeholder mismatch at {key}: en={sorted(en_vars)} vs nl={sorted(nl_vars)}"
        )


def test_hassfest_state_attribute_values_are_lowercase() -> None:
    """Hassfest rejects uppercase keys inside entity.*.*.state_attributes.*.state."""
    for lang in ("en.json", "nl.json"):
        data = json.loads((TRANSLATIONS_DIR / lang).read_text(encoding="utf-8"))
        entities = data.get("entity", {})
        for platform, platform_entries in entities.items():
            for ent_key, ent_body in platform_entries.items():
                attrs = ent_body.get("state_attributes", {})
                for attr_name, attr_body in attrs.items():
                    states = attr_body.get("state", {})
                    for state_key in states:
                        assert state_key == state_key.lower(), (
                            f"{lang}: entity.{platform}.{ent_key}.state_attributes."
                            f"{attr_name}.state.{state_key!r} must be lowercase for Hassfest"
                        )


def test_config_flow_steps_errors_and_aborts_have_translations() -> None:
    """Every step_id, error code, and abort reason in config_flow.py must exist in translations."""
    source = (PACKAGE_DIR / "config_flow.py").read_text(encoding="utf-8")
    tree = ast.parse(source, filename="config_flow.py")

    config_steps: set[str] = set()
    options_steps: set[str] = set()
    error_keys: set[str] = set()
    abort_keys: set[str] = set()

    for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
        is_options = cls.name == "RETNSOptionsFlow"
        for node in ast.walk(cls):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr == "async_show_form":
                    for kw in node.keywords:
                        if kw.arg == "step_id" and isinstance(kw.value, ast.Constant):
                            target = options_steps if is_options else config_steps
                            target.add(str(kw.value.value))
                elif node.func.attr == "async_abort":
                    for kw in node.keywords:
                        if kw.arg == "reason" and isinstance(kw.value, ast.Constant):
                            abort_keys.add(str(kw.value.value))
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if (
                        isinstance(target, ast.Subscript)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "errors"
                        and isinstance(node.value, ast.Constant)
                        and isinstance(node.value.value, str)
                    ):
                        error_keys.add(node.value.value)

    for lang in ("en.json", "nl.json"):
        data = json.loads((TRANSLATIONS_DIR / lang).read_text(encoding="utf-8"))
        assert config_steps <= set(data["config"]["step"]), (
            f"{lang} missing config.step keys: {config_steps - set(data['config']['step'])}"
        )
        assert options_steps <= set(data["options"]["step"]), (
            f"{lang} missing options.step keys: {options_steps - set(data['options']['step'])}"
        )
        assert error_keys <= set(data["config"]["error"]), (
            f"{lang} missing config.error keys: {error_keys - set(data['config']['error'])}"
        )
        assert abort_keys <= set(data["config"]["abort"]), (
            f"{lang} missing config.abort keys: {abort_keys - set(data['config']['abort'])}"
        )


def test_entity_translation_keys_and_icons_match() -> None:
    """Every concrete entity's _attr_translation_key and icons.json entry must match translations."""
    platform_files = {
        "sensor": PACKAGE_DIR / "sensor.py",
        "binary_sensor": PACKAGE_DIR / "binary_sensor.py",
        "image": PACKAGE_DIR / "image.py",
    }
    abstract_bases = {"DepartureSensorBase"}
    en_entities = json.loads(
        (TRANSLATIONS_DIR / "en.json").read_text(encoding="utf-8")
    )["entity"]
    icons_entities = json.loads(
        (PACKAGE_DIR / "icons.json").read_text(encoding="utf-8")
    )["entity"]

    discovered = 0
    discovered_by_platform: dict[str, set[str]] = {}
    for platform, path in platform_files.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=path.name)
        platform_keys: set[str] = set()
        for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
            if cls.name in abstract_bases or not cls.bases:
                continue
            discovered += 1
            key: str | None = None
            has_code_icon = False
            for stmt in cls.body:
                if isinstance(stmt, ast.Assign):
                    for target in stmt.targets:
                        if isinstance(target, ast.Name):
                            if (
                                target.id == "_attr_translation_key"
                                and isinstance(stmt.value, ast.Constant)
                                and isinstance(stmt.value.value, str)
                            ):
                                key = stmt.value.value
                            elif target.id == "_attr_icon":
                                has_code_icon = True
                elif isinstance(stmt, ast.FunctionDef) and stmt.name == "icon":
                    has_code_icon = True
            assert key, f"{path.name}:{cls.name} missing _attr_translation_key"
            assert key in en_entities.get(platform, {}), (
                f"translations/en.json missing entity.{platform}.{key} for {cls.name}"
            )
            assert has_code_icon or key in icons_entities.get(platform, {}), (
                f"{cls.name} must define an icon or an icons.json entry at "
                f"entity.{platform}.{key}"
            )
            platform_keys.add(key)
        discovered_by_platform[platform] = platform_keys
    assert discovered >= 4

    for platform, translated_map in en_entities.items():
        expected = discovered_by_platform.get(platform, set())
        extras = set(translated_map) - expected
        assert not extras, (
            f"Orphan entity translation keys under entity.{platform}: {sorted(extras)}"
        )

    for platform, icon_map in icons_entities.items():
        for key in icon_map:
            assert key in en_entities.get(platform, {}), (
                f"icons.json references unknown entity.{platform}.{key}"
            )


def test_sensitive_config_keys_are_redacted_in_diagnostics() -> None:
    """Every CONF_* constant naming a key, secret, token, or password must be in TO_REDACT."""
    sensitive_values = {
        value
        for name, value in vars(const).items()
        if name.startswith("CONF_")
        and isinstance(value, str)
        and any(tok in name.lower() or tok in value.lower() for tok in SENSITIVE_TOKENS)
    }
    assert sensitive_values, "Expected at least CONF_NS_API_KEY to match sensitive key check"
    missing = sensitive_values - set(diagnostics.TO_REDACT)
    assert not missing, (
        f"Sensitive config keys missing from diagnostics.TO_REDACT: {sorted(missing)}"
    )


def test_manifest_hacs_workflows_and_requirements_sync() -> None:
    """Validate manifest.json, hacs.json, requirements_test.txt, and YAML files."""
    manifest = json.loads((PACKAGE_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["domain"] == const.DOMAIN
    assert SEMVER_RE.match(manifest["version"]), f"Invalid semver: {manifest['version']}"
    assert manifest["config_flow"] is True
    for req_field in ("name", "documentation", "issue_tracker", "codeowners", "iot_class"):
        assert manifest.get(req_field), f"manifest.json missing {req_field}"

    test_reqs = (REPO_ROOT / "requirements_test.txt").read_text(encoding="utf-8")
    assert "pylint" in test_reqs, "requirements_test.txt must include pylint for test_lint_rules.py"
    for req in manifest.get("requirements", []):
        pkg_name = re.split(r"[<>=!~]", req, maxsplit=1)[0].strip()
        assert pkg_name in test_reqs, (
            f"Runtime requirement {pkg_name!r} from manifest.json missing in requirements_test.txt"
        )

    hacs = json.loads((REPO_ROOT / "hacs.json").read_text(encoding="utf-8"))
    assert hacs.get("name") and hacs.get("homeassistant")
    assert (REPO_ROOT / "README.md").is_file(), "HACS requires a root README.md"

    yaml.safe_load((REPO_ROOT / "example_configuration.yaml").read_text(encoding="utf-8"))
    for wf in (REPO_ROOT / ".github" / "workflows").glob("*.yml"):
        yaml.safe_load(wf.read_text(encoding="utf-8"))


def test_entity_ids_are_pinned_without_live_text() -> None:
    """Entity IDs stay stable while dynamic names reflect live departures/disruptions."""
    coordinator = MagicMock()
    coordinator.data = {
        "departures": [
            {
                "line": "IC",
                "trip_number": "2834",
                "destination": "Amsterdam Centraal",
                "actual_time": datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc),
                "cancelled": False,
            }
        ],
        "disruptions": [
            {"id": "1", "title": "Seinstoring Utrecht - Amsterdam", "impact": 3}
        ],
    }
    entry = MagicMock()
    entry.entry_id = "entry-123"
    entry.data = {
        const.CONF_OPERATOR: const.STOP_TYPE_NS,
        const.CONF_STATION_NAME: "Rotterdam Centraal",
    }

    next_dep = sensor.NextDepartureSensor(coordinator, entry, "Rotterdam Centraal")
    time_to = sensor.TimeToNextDepartureSensor(coordinator, entry, "Rotterdam Centraal")
    disruption = binary_sensor.StationDisruptionSensor(
        coordinator, entry, "Rotterdam Centraal"
    )

    assert next_dep.entity_id == "sensor.ns_rotterdam_centraal_next_departure"
    assert "2834" in (next_dep.name or "")
    assert "2834" not in next_dep.entity_id
    assert time_to.entity_id == "sensor.ns_rotterdam_centraal_time_to_next_departure"
    assert disruption.entity_id == "binary_sensor.ns_rotterdam_centraal_disruptions"
    assert "Seinstoring" in (disruption.name or "")
    assert "seinstoring" not in disruption.entity_id


def test_markdown_relative_links_resolve() -> None:
    """Every relative markdown link in repo docs and skills must point to an existing path."""
    broken: list[str] = []
    for md_path in sorted(REPO_ROOT.rglob("*.md")):
        if any(part in SKIP_MD_DIRS for part in md_path.relative_to(REPO_ROOT).parts):
            continue
        if ".claude" in md_path.parts:
            continue
        text = md_path.read_text(encoding="utf-8")
        for target in MD_LINK_RE.findall(text):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            resolved = (md_path.parent / target).resolve()
            if not resolved.exists():
                broken.append(
                    f"{md_path.relative_to(REPO_ROOT)} -> {target}"
                )
    assert not broken, f"Broken relative markdown links: {broken}"


def test_clamp_int_option_rejects_bool_and_float() -> None:
    """Shared integer option clamping must never coerce booleans or truncate floats."""
    assert const.clamp_int_option(True, default=5, minimum=1, maximum=20) == 5
    assert const.clamp_int_option(False, default=5, minimum=1, maximum=20) == 5
    assert const.clamp_int_option(3.5, default=5, minimum=1, maximum=20) == 5
    assert const.clamp_int_option("bad", default=5, minimum=1, maximum=20) == 5
    assert const.clamp_int_option(None, default=5, minimum=1, maximum=20) == 5
    assert const.clamp_int_option(-10, default=5, minimum=1, maximum=20) == 1
    assert const.clamp_int_option(999, default=5, minimum=1, maximum=20) == 20
    assert const.clamp_int_option("12", default=5, minimum=1, maximum=20) == 12


@pytest.mark.asyncio
async def test_options_flow_and_coordinator_clamp_bool_and_float_identically() -> None:
    """Options form defaults and coordinator clamping must agree on bool and float inputs."""
    for raw in (True, False, 3.5, "invalid", -4, 99):
        expected = coordinator._clamped_max_departures(raw)
        entry = MagicMock()
        entry.data = {
            const.CONF_OPERATOR: const.STOP_TYPE_RET,
            const.CONF_STOP_ID: "beurs",
            const.CONF_STOP_NAME: "Beurs",
        }
        entry.options = {const.CONF_MAX_DEPARTURES: raw}
        flow = config_flow.RETNSOptionsFlow()
        with patch.object(
            config_flow.RETNSOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ):
            form = await flow.async_step_init(None)
        defaults = form["data_schema"]({})
        assert defaults[const.CONF_MAX_DEPARTURES] == expected


@pytest.mark.asyncio
async def test_options_flow_fields_match_translations_bidirectionally() -> None:
    """Every option field across RET and NS options forms matches options.step.init.data."""
    form_fields: set[str] = set()
    for op, base in (
        (const.STOP_TYPE_RET, {const.CONF_STOP_ID: "beurs", const.CONF_STOP_NAME: "Beurs"}),
        (
            const.STOP_TYPE_NS,
            {const.CONF_STATION_CODE: "RTD", const.CONF_STATION_NAME: "Rotterdam Centraal"},
        ),
    ):
        entry = MagicMock()
        entry.data = {const.CONF_OPERATOR: op, **base}
        entry.options = {}
        flow = config_flow.RETNSOptionsFlow()
        with patch.object(
            config_flow.RETNSOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ):
            form = await flow.async_step_init(None)
        form_fields.update(form["data_schema"]({}).keys())

    for lang in ("en.json", "nl.json"):
        data = json.loads((TRANSLATIONS_DIR / lang).read_text(encoding="utf-8"))
        translated = set(data["options"]["step"]["init"]["data"])
        assert translated == form_fields, (
            f"{lang} options.step.init.data out of sync with RETNSOptionsFlow: "
            f"missing={sorted(form_fields - translated)}, extra={sorted(translated - form_fields)}"
        )


def test_parsed_ns_departures_always_have_timezone_aware_datetimes() -> None:
    """API parsers must emit strictly timezone-aware datetimes."""
    client = api_ns.NSAPIClient(MagicMock(), "key")
    parsed = client._parse_departures(
        {
            "payload": {
                "departures": [
                    {
                        "name": "IC 2834",
                        "direction": "Amsterdam Centraal",
                        "plannedDateTime": "2026-12-04T10:00:00+0100",
                        "actualDateTime": "2026-12-04T10:02:00+0100",
                        "plannedTrack": "5",
                        "product": {"shortCategoryName": "IC", "number": "2834"},
                        "cancelled": False,
                    }
                ]
            }
        },
        5,
    )
    assert len(parsed) == 1
    assert parsed[0]["scheduled_time"].tzinfo is not None
    assert parsed[0]["actual_time"].tzinfo is not None
