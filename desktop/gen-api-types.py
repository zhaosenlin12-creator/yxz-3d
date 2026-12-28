#!/usr/bin/env python
"""从 FastAPI 的 OpenAPI 生成前端可用的 TypeScript 类型（P2）。

用法（在仓库任意目录）：
    python desktop/gen-api-types.py
输出：
    airi/packages/stage-ui/src/api-types/yxz-api.ts

只生成 components.schemas 的接口（请求/响应模型）；路由表不生成，避免把 70 多个
路径塞进前端。生成结果是一个独立文件，前端可以按需 import type，不影响现有代码。
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
BACKEND = os.path.join(PROJECT, "cartoon-print-studio", "backend")
OUT = os.path.join(PROJECT, "airi", "packages", "stage-ui", "src", "api-types", "yxz-api.ts")


def _ts_type(schema: dict) -> str:
    if not isinstance(schema, dict):
        return "unknown"
    if "$ref" in schema:
        return schema["$ref"].split("/")[-1]
    if "anyOf" in schema or "oneOf" in schema:
        parts = schema.get("anyOf") or schema.get("oneOf") or []
        return " | ".join(_ts_type(p) for p in parts) or "unknown"
    typ = schema.get("type")
    if typ == "array":
        return f"{_ts_type(schema.get('items', {}))}[]"
    if typ == "object":
        props = schema.get("properties") or {}
        if not props:
            return "Record<string, unknown>"
        lines = ["{"]
        for name, sub in props.items():
            optional = name not in (schema.get("required") or [])
            lines.append(f"  {name}{'?' if optional else ''}: {_ts_type(sub)}")
        lines.append("}")
        return "\n".join(lines)
    if typ == "string":
        return "string"
    if typ in ("integer", "number"):
        return "number"
    if typ == "boolean":
        return "boolean"
    if typ == "null":
        return "null"
    if "enum" in schema:
        return " | ".join(json.dumps(v, ensure_ascii=False) for v in schema["enum"])
    return "unknown"


def generate() -> str:
    os.environ.setdefault("CARTOON_ROOT", os.path.dirname(BACKEND))
    os.environ.setdefault("CARTOON_FRONTEND_DIR", os.path.join(os.path.dirname(BACKEND), "frontend"))
    sys.path.insert(0, BACKEND)
    import server  # noqa: E402

    spec = server.app.openapi()
    schemas = (spec.get("components") or {}).get("schemas") or {}

    lines = [
        "/* eslint-disable */",
        "// 自动生成，请勿手改：python desktop/gen-api-types.py",
        "// 来源：FastAPI app.openapi() -> components.schemas",
        "",
    ]
    for name in sorted(schemas):
        schema = schemas[name]
        body = _ts_type(schema)
        if schema.get("type") == "object" and schema.get("properties"):
            lines.append(f"export interface {name} {{")
            for prop, sub in schema["properties"].items():
                optional = prop not in (schema.get("required") or [])
                lines.append(f"  {prop}{'?' if optional else ''}: {_ts_type(sub)}")
            lines.append("}")
        elif schema.get("enum"):
            lines.append(f"export type {name} = {_ts_type(schema)}")
        else:
            lines.append(f"export type {name} = {body}")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    text = generate()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    n = text.count("\nexport ")
    print(f"wrote {OUT} ({n} types)")
