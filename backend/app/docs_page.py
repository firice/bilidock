from __future__ import annotations

import html
from typing import Any

from fastapi.openapi.docs import get_swagger_ui_html

SWAGGER_STATIC_URL = "/static/swagger"
SWAGGER_JS_URL = f"{SWAGGER_STATIC_URL}/swagger-ui-bundle.js"
SWAGGER_CSS_URL = f"{SWAGGER_STATIC_URL}/swagger-ui.css"
SWAGGER_FAVICON_URL = f"{SWAGGER_STATIC_URL}/favicon-32x32.png"


METHOD_ORDER = ("get", "post", "put", "patch", "delete", "head", "options", "trace")


_SWAGGER_SKIN = """
    html { background: #0b0c0f; }
    body {
      margin: 0;
      background: #0b0c0f;
      color: #e9ebf2;
      font: 15px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    }
    .bd-docs-bar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 12px 20px;
      padding: 14px 28px;
      border-bottom: 1px solid #242733;
    }
    .bd-docs-bar .brand { display: flex; align-items: center; gap: 10px; color: #e9ebf2; text-decoration: none; font-weight: 600; }
    .bd-docs-bar .mark {
      display: grid; place-items: center; width: 30px; height: 30px; border-radius: 10px;
      background: linear-gradient(140deg, #ff5c8a, #b23d68); color: #fff; font-weight: 700;
    }
    .bd-docs-bar .sub { color: #8a90a2; font-weight: 400; font-size: 13px; }
    .bd-docs-bar nav { display: flex; gap: 8px; margin-left: auto; }
    .bd-docs-bar nav a {
      padding: 6px 14px; border: 1px solid #242733; border-radius: 999px;
      color: #e9ebf2; text-decoration: none; font-size: 13px;
    }
    .bd-docs-bar nav a:hover { border-color: #ff5c8a; color: #ff5c8a; }
    .swagger-ui {
      filter: invert(1) hue-rotate(180deg);
      background: #f4f3f0;
      border-radius: 16px;
      padding: 4px 22px 22px;
      max-width: 1400px;
      margin: 20px auto;
    }
    @media (max-width: 720px) { .bd-docs-bar { padding: 12px 16px; } .swagger-ui { margin: 12px 10px; padding: 2px 12px 16px; } }
"""

_SWAGGER_HEADER = """    <header class="bd-docs-bar">
      <a class="brand" href="/"><span class="mark">B</span>BiliDock<span class="sub">Swagger UI</span></a>
      <nav>
        <a href="/api-docs">接口速查</a>
        <a href="/openapi.json">OpenAPI</a>
        <a href="/api/agent/manifest">Agent 清单</a>
      </nav>
    </header>"""


def swagger_ui_page(*, openapi_url: str, title: str) -> str:

    response = get_swagger_ui_html(
        openapi_url=openapi_url,
        title=f"{title} - Swagger UI",
        swagger_js_url=SWAGGER_JS_URL,
        swagger_css_url=SWAGGER_CSS_URL,
        swagger_favicon_url=SWAGGER_FAVICON_URL,
        swagger_ui_parameters={"validatorUrl": None},
    )

    body = response.body.decode("utf-8")
    body = body.replace("<html>", '<html lang="zh-CN">', 1)
    body = body.replace("<head>", f'<head>\n    <meta charset="utf-8">\n    <style>{_SWAGGER_SKIN}</style>', 1)
    body = body.replace("<body>", f"<body>\n{_SWAGGER_HEADER}", 1)
    return body


def _escape(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _schema_type(schema: Any) -> str:

    if not isinstance(schema, dict):
        return "any"
    ref = schema.get("$ref")
    if isinstance(ref, str):
        return ref.rsplit("/", 1)[-1]
    for key in ("anyOf", "oneOf", "allOf"):
        variants = schema.get(key)
        if isinstance(variants, list) and variants:
            return " | ".join(_schema_type(item) for item in variants)
    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        return " | ".join(str(item) for item in schema_type)
    if schema_type:
        fmt = schema.get("format")
        return f"{schema_type}({fmt})" if fmt else str(schema_type)
    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        return " | ".join(str(item) for item in enum[:4])
    return "any"


def _render_param_row(param: dict[str, Any]) -> str:
    name = _escape(param.get("name"))
    location = _escape(param.get("in"))
    schema = param.get("schema") if isinstance(param.get("schema"), dict) else {}
    default = schema.get("default")
    kind = _escape(_schema_type(schema))
    if default is not None:
        kind += f" = {_escape(default)}"
    required = '<span class="req">必填</span>' if param.get("required") else '<span class="opt">可选</span>'
    note = _escape(param.get("description"))
    return f"              <tr><td><code>{name}</code></td><td>{location}</td><td>{kind}</td><td>{required}</td><td>{note}</td></tr>"


def _render_request_body(body: dict[str, Any]) -> str:
    content = body.get("content")
    media = ", ".join(content.keys()) if isinstance(content, dict) and content else "application/json"
    flag = "必填" if body.get("required") else "可选"
    note = _escape(body.get("description"))
    tail = f" · {note}" if note else ""
    return f'          <p class="line"><span class="label">请求体</span>{_escape(media)}（{flag}）{tail}</p>'


def _render_responses(responses: Any) -> str:
    if not isinstance(responses, dict) or not responses:
        return ""
    items = []
    for status, detail in responses.items():
        desc = detail.get("description") if isinstance(detail, dict) else ""
        items.append(f"<code>{_escape(status)}</code> {_escape(desc)}")
    return '          <p class="line"><span class="label">响应</span>' + " · ".join(items) + "</p>"


def _render_operation(method: str, path: str, operation: dict[str, Any]) -> str:
    summary = operation.get("summary") or operation.get("operationId") or ""
    description = operation.get("description") or ""
    tags = [str(tag) for tag in operation.get("tags") or []]
    search = " ".join([method, path, str(summary), str(description), *tags]).lower()

    blocks: list[str] = []
    if description:
        blocks.append(f'          <p class="desc">{_escape(description)}</p>')

    params = [item for item in operation.get("parameters") or [] if isinstance(item, dict)]
    if params:
        rows = "\n".join(_render_param_row(item) for item in params)
        blocks.append(
            "          <h3>参数</h3>\n"
            "          <table>\n"
            "            <thead><tr><th>名称</th><th>位置</th><th>类型</th><th>必填</th><th>说明</th></tr></thead>\n"
            f"            <tbody>\n{rows}\n            </tbody>\n"
            "          </table>"
        )
    else:
        blocks.append('          <p class="muted">无参数</p>')

    request_body = operation.get("requestBody")
    if isinstance(request_body, dict):
        blocks.append(_render_request_body(request_body))
    responses = _render_responses(operation.get("responses"))
    if responses:
        blocks.append(responses)

    body = "\n".join(blocks)
    return (
        f'      <details class="op" data-search="{_escape(search)}">\n'
        "        <summary>\n"
        f'          <span class="method {method}">{method.upper()}</span>\n'
        f'          <code class="path">{_escape(path)}</code>\n'
        f'          <span class="summary">{_escape(summary)}</span>\n'
        "        </summary>\n"
        '        <div class="body">\n'
        f"{body}\n"
        "        </div>\n"
        "      </details>"
    )


def _render_group(tag: str, description: str, operations: list[tuple[str, str, dict[str, Any]]]) -> str:
    ops = "\n".join(_render_operation(method, path, operation) for method, path, operation in operations)
    desc_html = f'\n      <p class="tag-desc">{_escape(description)}</p>' if description else ""
    return (
        f'  <section class="group" data-tag="{_escape(tag)}">\n'
        f'    <h2>{_escape(tag)} <span class="count">{len(operations)}</span>{desc_html}</h2>\n'
        '    <div class="ops">\n'
        f"{ops}\n"
        "    </div>\n"
        "  </section>"
    )


def _collect_groups(spec: dict[str, Any]) -> list[tuple[str, str, list[tuple[str, str, dict[str, Any]]]]]:

    descriptions: dict[str, str] = {}
    for tag in spec.get("tags") or []:
        if isinstance(tag, dict) and tag.get("name"):
            descriptions[str(tag["name"])] = str(tag.get("description") or "")

    buckets: dict[str, list[tuple[str, str, dict[str, Any]]]] = {}
    for path, item in (spec.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        for method in METHOD_ORDER:
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            tags = [str(tag) for tag in operation.get("tags") or []]
            tag = tags[0] if tags else "default"
            buckets.setdefault(tag, []).append((method, str(path), operation))

    groups: list[tuple[str, str, list[tuple[str, str, dict[str, Any]]]]] = []
    order_index = {method: index for index, method in enumerate(METHOD_ORDER)}
    for tag, operations in buckets.items():
        operations.sort(key=lambda entry: (entry[1], order_index[entry[0]]))
        groups.append((tag, descriptions.get(tag, ""), operations))

    declared = [name for name in descriptions if name in buckets]
    index = {name: position for position, name in enumerate(declared)}
    groups.sort(key=lambda entry: (index.get(entry[0], len(index)), entry[0]))
    return groups


def render_api_docs_page(spec: dict[str, Any], *, title: str) -> str:

    info = spec.get("info") if isinstance(spec.get("info"), dict) else {}
    app_name = str(info.get("title") or title)
    version = str(info.get("version") or "")
    groups = _collect_groups(spec)
    total = sum(len(operations) for _, _, operations in groups)
    sections = "\n".join(_render_group(tag, description, operations) for tag, description, operations in groups)
    subtitle = f"{app_name} · v{version} · {len(groups)} 组 / {total} 个接口" if version else app_name
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_escape(app_name)} · 接口速查</title>
<style>
{_CSS}
</style>
</head>
<body>
<header class="top">
  <div class="brand">
    <span class="logo">B</span>
    <div>
      <h1>接口速查</h1>
      <p class="sub">{_escape(subtitle)}</p>
    </div>
  </div>
  <nav class="links">
    <a href="/docs">Swagger UI</a>
    <a href="/openapi.json">OpenAPI</a>
    <a href="/api/agent/manifest">Agent 清单</a>
  </nav>
  <label class="search">
    <input id="q" type="search" placeholder="搜索路径 / 摘要 / 方法…（按 / 聚焦）" autocomplete="off" aria-label="搜索接口">
  </label>
</header>
<main>
{sections}
  <p class="empty" id="empty" hidden>没有匹配的接口</p>
</main>
<footer>
  <p>本页由 <code>app.openapi()</code> 实时生成，不引用任何外部资源；完整交互请用 <a href="/docs">Swagger UI</a>。</p>
</footer>
<script>
{_JS}
</script>
</body>
</html>
"""


_CSS = """\
:root {
  --bg: #0b0c0f;
  --card: #14161c;
  --card-hover: #171a21;
  --line: #242733;
  --text: #e9ebf2;
  --muted: #8a90a2;
  --accent: #ff5c8a;
  --get: #4cc38a;
  --post: #ff5c8a;
  --put: #e6b450;
  --delete: #ff6b6b;
}
* {
  box-sizing: border-box;
}
[hidden] {
  display: none !important;
}
html {
  background: var(--bg);
  color-scheme: dark;
}
body {
  margin: 0;
  min-height: 100vh;
  background:
    radial-gradient(1100px 520px at 18% -12%, rgba(255, 92, 138, 0.14), transparent 62%),
    var(--bg);
  color: var(--text);
  font: 15px/1.65 -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB",
    "Microsoft YaHei", sans-serif;
}
a {
  color: var(--accent);
  text-decoration: none;
}
a:hover {
  text-decoration: underline;
}
code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.92em;
}
.top {
  position: sticky;
  top: 0;
  z-index: 9;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 16px 24px;
  padding: 18px 32px;
  background: rgba(11, 12, 15, 0.9);
  backdrop-filter: blur(14px);
  border-bottom: 1px solid var(--line);
}
.brand {
  display: flex;
  align-items: center;
  gap: 14px;
}
.logo {
  display: grid;
  place-items: center;
  width: 42px;
  height: 42px;
  border-radius: 14px;
  background: linear-gradient(140deg, var(--accent), #b23d68);
  color: #fff;
  font-weight: 700;
  font-size: 20px;
}
h1 {
  margin: 0;
  font-size: 19px;
  letter-spacing: 0.2px;
}
.sub {
  margin: 2px 0 0;
  color: var(--muted);
  font-size: 13px;
}
.links {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.links a {
  padding: 7px 14px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--card);
  color: var(--text);
  font-size: 13px;
}
.links a:hover {
  border-color: var(--accent);
  color: var(--accent);
  text-decoration: none;
}
.search input {
  width: min(340px, 60vw);
  padding: 10px 16px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--card);
  color: var(--text);
  font: inherit;
  font-size: 14px;
  outline: none;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.search input::placeholder {
  color: var(--muted);
}
.search input:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px rgba(255, 92, 138, 0.18);
}
main {
  max-width: 1080px;
  margin: 0 auto;
  padding: 28px 32px 56px;
  display: grid;
  gap: 22px;
}
.group {
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 16px;
  padding: 20px 24px 12px;
}
.group h2 {
  margin: 0 0 14px;
  font-size: 16px;
  letter-spacing: 0.4px;
}
.group h2 .count {
  margin-left: 8px;
  padding: 1px 9px;
  border-radius: 999px;
  background: rgba(255, 92, 138, 0.14);
  color: var(--accent);
  font-size: 12px;
  font-weight: 600;
}
.tag-desc {
  margin: 6px 0 0;
  color: var(--muted);
  font-size: 13px;
  font-weight: 400;
  letter-spacing: 0;
}
.ops {
  display: grid;
  gap: 8px;
}
.op {
  border: 1px solid transparent;
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.02);
  scroll-margin-top: 120px;
  transition: border-color 0.15s ease, background 0.15s ease;
}
.op:hover {
  border-color: var(--line);
  background: var(--card-hover);
}
.op[open] {
  border-color: rgba(255, 92, 138, 0.35);
  background: var(--card-hover);
}
.op summary {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 11px 14px;
  cursor: pointer;
  list-style: none;
}
.op summary::-webkit-details-marker {
  display: none;
}
.method {
  flex: 0 0 auto;
  min-width: 62px;
  padding: 2px 8px;
  border-radius: 8px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.6px;
  text-align: center;
  background: rgba(255, 255, 255, 0.06);
}
.method.get {
  color: var(--get);
  background: rgba(76, 195, 138, 0.14);
}
.method.post {
  color: var(--post);
  background: rgba(255, 92, 138, 0.16);
}
.method.put,
.method.patch {
  color: var(--put);
  background: rgba(230, 180, 80, 0.14);
}
.method.delete {
  color: var(--delete);
  background: rgba(255, 107, 107, 0.14);
}
.path {
  flex: 0 0 auto;
  color: var(--text);
}
.summary {
  flex: 1 1 auto;
  color: var(--muted);
  font-size: 13.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.body {
  padding: 4px 16px 16px 16px;
  border-top: 1px dashed var(--line);
}
.desc {
  margin: 10px 0 0;
  color: var(--muted);
  font-size: 13.5px;
  white-space: pre-wrap;
}
.body h3 {
  margin: 16px 0 8px;
  font-size: 13px;
  letter-spacing: 0.6px;
  color: var(--muted);
  text-transform: uppercase;
}
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
th,
td {
  padding: 8px 10px;
  text-align: left;
  border-bottom: 1px solid var(--line);
  vertical-align: top;
}
th {
  color: var(--muted);
  font-weight: 500;
  font-size: 12px;
}
td code {
  color: var(--text);
}
.req {
  color: var(--accent);
}
.opt {
  color: var(--muted);
}
.line {
  margin: 12px 0 0;
  color: var(--muted);
  font-size: 13px;
}
.label {
  display: inline-block;
  margin-right: 10px;
  padding: 1px 9px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.06);
  color: var(--text);
  font-size: 12px;
}
.muted {
  margin: 12px 0 0;
  color: var(--muted);
  font-size: 13px;
}
.empty {
  margin: 40px 0;
  text-align: center;
  color: var(--muted);
}
footer {
  max-width: 1080px;
  margin: 0 auto;
  padding: 0 32px 48px;
  color: var(--muted);
  font-size: 12.5px;
}
footer code {
  color: var(--text);
}
@media (max-width: 720px) {
  .top,
  main,
  footer {
    padding-left: 16px;
    padding-right: 16px;
  }
  .summary {
    display: none;
  }
}

"""

_JS = """\
(function () {
  var input = document.getElementById("q");
  var ops = Array.prototype.slice.call(document.querySelectorAll("details.op"));
  var groups = Array.prototype.slice.call(document.querySelectorAll("section.group"));
  var empty = document.getElementById("empty");
  function apply() {
    var term = input.value.trim().toLowerCase();
    ops.forEach(function (op) {
      var hit = !term || (op.getAttribute("data-search") || "").indexOf(term) !== -1;
      op.hidden = !hit;
      op.open = Boolean(term) && hit;
    });
    var visible = 0;
    groups.forEach(function (group) {
      var matched = group.querySelector("details.op:not([hidden])");
      group.hidden = !matched;
      if (matched) visible += 1;
    });
    if (empty) empty.hidden = visible > 0;
  }
  input.addEventListener("input", apply);
  document.addEventListener("keydown", function (event) {
    if (event.key === "/" && document.activeElement !== input) {
      event.preventDefault();
      input.focus();
    }
  });
  apply();
})();

"""
