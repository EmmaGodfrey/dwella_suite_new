"""Export only explicitly enabled assistant actions and their schema dependencies."""

import hashlib
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from django.conf import settings
from django.core.management.base import BaseCommand
from django.urls import include, path
from drf_spectacular.generators import SchemaGenerator


def action_schema(schema):
    paths = {
        path: {
            method: operation
            for method, operation in operations.items()
            if method == "post" and operation.get("x-agent", {}).get("enabled") is True
        }
        for path, operations in schema["paths"].items()
        if path.startswith("/api/v1/assistant/")
    }
    paths = {path: operations for path, operations in paths.items() if operations}
    components = {}

    def include(value):
        if isinstance(value, dict):
            reference = value.get("$ref", "")
            if reference.startswith("#/components/"):
                section, name = reference[len("#/components/") :].split("/", 1)
                target = components.setdefault(section, {})
                if name not in target:
                    target[name] = schema["components"][section][name]
                    include(target[name])
            for child in value.values():
                include(child)
        elif isinstance(value, list):
            for child in value:
                include(child)

    include(paths)
    components["securitySchemes"] = {
        "HandyAgentBearer": schema["components"]["securitySchemes"]["HandyAgentBearer"]
    }
    return {
        "openapi": schema["openapi"],
        "info": {"title": "Dwella TEST Handy actions", "version": schema["info"]["version"]},
        "servers": [{"url": "https://app.dwella.properties/test"}],
        "paths": paths,
        "components": components,
    }


class Command(BaseCommand):
    help = (
        "Export TEST Handy action JSON and knowledge ZIP without accessing provider configuration."
    )

    def add_arguments(self, parser):
        parser.add_argument("--output-dir", required=True, type=Path)

    def handle(self, *args, **options):
        target = options["output_dir"]
        target.mkdir(parents=True, exist_ok=True)
        generator = SchemaGenerator(
            patterns=[path("api/v1/assistant/", include("apps.assistant.urls"))]
        )
        schema = action_schema(generator.get_schema(request=None, public=True))
        output = target / "handy-test-actions.json"
        output.write_text(json.dumps(schema, indent=2, ensure_ascii=False), encoding="utf-8")
        knowledge = Path(settings.BASE_DIR).parent / "docs" / "handy-agent-knowledge"
        with ZipFile(target / "handy-knowledge.zip", "w", ZIP_DEFLATED) as bundle:
            for source in sorted(knowledge.glob("*.md")):
                if source.is_file() and not source.is_symlink():
                    bundle.writestr(source.name, source.read_bytes())
        manifest = {
            "environment": "test",
            "operations": len(schema["paths"]),
            "provider_configuration_updated": False,
            "files": {
                path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in [output, target / "handy-knowledge.zip"]
            },
        }
        (target / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        self.stdout.write(
            f"Exported {len(schema['paths'])} TEST actions and knowledge; provider unchanged."
        )
