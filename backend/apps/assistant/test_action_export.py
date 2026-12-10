from .management.commands.export_handy_actions import action_schema


def test_action_export_excludes_unapproved_operations_and_resolves_only_used_components():
    source = {
        "openapi": "3.0.3",
        "info": {"version": "1"},
        "paths": {
            "/api/v1/assistant/rooms/": {
                "post": {
                    "x-agent": {"enabled": True},
                    "requestBody": {"$ref": "#/components/schemas/Room"},
                },
                "get": {"x-agent": {"enabled": True}},
            },
            "/api/v1/assistant/disabled/": {"post": {}},
            "/api/v1/payments/private/": {"post": {"x-agent": {"enabled": True}}},
        },
        "components": {
            "schemas": {
                "Room": {"$ref": "#/components/schemas/RoomName"},
                "RoomName": {"type": "string"},
                "PrivateSettings": {"type": "object"},
            },
            "securitySchemes": {"HandyAgentBearer": {"type": "http", "scheme": "bearer"}},
        },
    }
    exported = action_schema(source)
    assert set(exported["paths"]) == {"/api/v1/assistant/rooms/"}
    assert set(exported["paths"]["/api/v1/assistant/rooms/"]) == {"post"}
    assert set(exported["components"]["schemas"]) == {"Room", "RoomName"}
    assert exported["servers"] == [{"url": "https://app.dwella.properties/test"}]
