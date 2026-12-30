"""The Claude Code and Codex plugin, and the marketplaces that list it, must not drift."""

from __future__ import annotations

import json
import struct
import tomllib
from pathlib import Path

import jsonschema
import yaml

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "opendata-atlas"
SKILL = "skills/curate-portal"
AGENT_PLUGINS_SPEC_VERSION = "1.1.0"
AGENT_PLUGINS_PLUGIN_SCHEMA_URL = (
    f"https://agent-plugins.org/schemas/{AGENT_PLUGINS_SPEC_VERSION}/plugin.schema.json"
)
AGENT_PLUGINS_MCP_SCHEMA_URL = (
    f"https://agent-plugins.org/schemas/{AGENT_PLUGINS_SPEC_VERSION}/mcp.schema.json"
)

#: Official Agent Plugins 1.1.0 JSON Schema for plugin.json.
AGENT_PLUGINS_PLUGIN_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {
        "$schema": {"const": AGENT_PLUGINS_PLUGIN_SCHEMA_URL},
        "name": {
            "type": "string",
            "minLength": 1,
            "maxLength": 64,
            "pattern": "^[a-z0-9]",
            "not": {"pattern": "[^a-z0-9.-]|[.-]$|--|[.][.]"},
        },
        "version": {"type": "string"},
        "displayName": {"type": "string"},
        "description": {"type": "string"},
        "author": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "email": {"type": "string"},
                "url": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "homepage": {"type": "string"},
        "repository": {"type": "string"},
        "license": {"type": "string"},
        "privacyPolicyUrl": {"type": "string"},
        "termsOfServiceUrl": {"type": "string"},
        "keywords": {"type": "array", "items": {"type": "string"}},
        "extensions": {
            "type": "object",
            "additionalProperties": {"type": "object"},
        },
    },
    "required": ["$schema", "name"],
    "additionalProperties": False,
}

#: Official Agent Plugins 1.1.0 JSON Schema for mcp.json.
AGENT_PLUGINS_MCP_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {
        "$schema": {"const": AGENT_PLUGINS_MCP_SCHEMA_URL},
        "mcpServers": {
            "type": "object",
            "additionalProperties": {"$ref": "#/$defs/server"},
        },
    },
    "required": ["$schema", "mcpServers"],
    "additionalProperties": False,
    "$defs": {
        "server": {
            "oneOf": [
                {"$ref": "#/$defs/stdioServer"},
                {"$ref": "#/$defs/streamableHttpServer"},
                {"$ref": "#/$defs/sseServer"},
            ]
        },
        "stdioServer": {
            "type": "object",
            "properties": {
                "type": {"const": "stdio"},
                "command": {"type": "string", "minLength": 1},
                "args": {"type": "array", "items": {"type": "string"}},
                "env": {
                    "type": "object",
                    "propertyNames": {"not": {"enum": ["PLUGIN_ROOT", "PLUGIN_DATA"]}},
                    "additionalProperties": {"type": "string"},
                },
                "cwd": {
                    "type": "string",
                    "anyOf": [
                        {"pattern": r"^\./"},
                        {"const": "${PLUGIN_ROOT}"},
                        {"pattern": r"^\$\{PLUGIN_ROOT\}/"},
                        {"const": "${PLUGIN_DATA}"},
                        {"pattern": r"^\$\{PLUGIN_DATA\}/"},
                    ],
                },
                "extensions": {"$ref": "#/$defs/extensions"},
            },
            "required": ["type", "command"],
            "additionalProperties": False,
        },
        "streamableHttpServer": {
            "type": "object",
            "properties": {
                "type": {"const": "streamable-http"},
                "url": {"type": "string", "minLength": 1},
                "headers": {"$ref": "#/$defs/headers"},
                "extensions": {"$ref": "#/$defs/extensions"},
            },
            "required": ["type", "url"],
            "additionalProperties": False,
        },
        "sseServer": {
            "type": "object",
            "properties": {
                "type": {"const": "sse"},
                "url": {"type": "string", "minLength": 1},
                "headers": {"$ref": "#/$defs/headers"},
                "extensions": {"$ref": "#/$defs/extensions"},
            },
            "required": ["type", "url"],
            "additionalProperties": False,
        },
        "extensions": {
            "type": "object",
            "additionalProperties": {"type": "object"},
        },
        "headers": {
            "type": "object",
            "additionalProperties": {"type": "string"},
        },
    },
}
#: Each catalog, by the tool that reads it.
CATALOGS = {
    "claude-code": ROOT / ".claude-plugin" / "marketplace.json",
    "codex": ROOT / ".agents" / "plugins" / "marketplace.json",
}
#: Each plugin manifest and the MCP file the same tool reads beside it.
PACKAGES = {
    "claude-code": (PLUGIN / ".claude-plugin" / "plugin.json", PLUGIN / ".mcp.json"),
    "codex": (PLUGIN / "plugin.json", PLUGIN / "mcp.json"),
}


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]


def _frontmatter(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8").split("---\n")[1])


def test_plugin_skill_follows_the_clones_skill():
    """A copy would freeze at the plugin's release; the stub reads the clone's file instead."""
    stub = PLUGIN / SKILL / "SKILL.md"
    assert _frontmatter(stub)["name"] == _frontmatter(ROOT / SKILL / "SKILL.md")["name"]
    text = stub.read_text(encoding="utf-8")
    assert f"`{SKILL}/SKILL.md`" in text
    assert 'name = "opendata-atlas"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '`name = "opendata-atlas"`' in text
    assert sorted(
        p.relative_to(PLUGIN / SKILL).as_posix() for p in (PLUGIN / SKILL).rglob("*")
    ) == [
        "SKILL.md",
        "agents",
        "agents/openai.yaml",
    ]


def test_codex_starts_curate_portal_only_when_named():
    """It commits and can start paid eval runs, so Codex must not pick it on its own."""
    path = PLUGIN / SKILL / "agents" / "openai.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert config["policy"]["allow_implicit_invocation"] is False
    assert "$curate-portal" in config["interface"]["default_prompt"]


def test_plugin_ships_only_the_curate_portal_skill():
    assert sorted(p.name for p in (PLUGIN / "skills").iterdir()) == ["curate-portal"]


def test_every_version_and_server_pin_is_the_project_version():
    version = _version()
    for tool, (manifest, mcp) in PACKAGES.items():
        assert _json(manifest)["version"] == version, tool
        (server,) = _json(mcp)["mcpServers"].values()
        assert server["command"] == "uvx", tool
        assert server["args"] == [f"opendata-atlas=={version}"], tool
    for tool, catalog in CATALOGS.items():
        for entry in _json(catalog)["plugins"]:
            assert entry.get("version", version) == version, tool


def test_catalogs_list_the_plugin_by_its_manifest_name():
    names = {tool: _json(manifest)["name"] for tool, (manifest, _) in PACKAGES.items()}
    assert set(names.values()) == {"opendata-atlas"}, names
    for tool, catalog in CATALOGS.items():
        (entry,) = _json(catalog)["plugins"]
        assert entry["name"] == names[tool], tool
        source = entry["source"]
        path = source if isinstance(source, str) else source["path"]
        assert (ROOT / path).resolve() == PLUGIN, tool


def test_agent_plugins_1_1_0_schemas():
    """The portable plugin.json and mcp.json validate against Agent Plugins 1.1.0."""
    manifest = _json(PLUGIN / "plugin.json")
    mcp = _json(PLUGIN / "mcp.json")
    jsonschema.Draft202012Validator(AGENT_PLUGINS_PLUGIN_SCHEMA).validate(manifest)
    jsonschema.Draft202012Validator(AGENT_PLUGINS_MCP_SCHEMA).validate(mcp)
    assert manifest["displayName"] == "Open Data Atlas"
    assert manifest["$schema"] == AGENT_PLUGINS_PLUGIN_SCHEMA_URL
    assert mcp["$schema"] == AGENT_PLUGINS_MCP_SCHEMA_URL


def test_plugin_assets_match_canonical_icons():
    """Portable plugin icons live under assets/ and stay byte-identical to the repo's icons."""
    assets = PLUGIN / "assets"
    assert sorted(p.name for p in assets.iterdir()) == ["icon.png", "icon.svg"]

    png = (assets / "icon.png").read_bytes()
    assert png == (ROOT / "icon.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", png[16:24])
    assert (width, height) == (512, 512)

    svg = (assets / "icon.svg").read_bytes()
    assert svg == (ROOT / "src" / "opendata_atlas" / "assets" / "icon.svg").read_bytes()
