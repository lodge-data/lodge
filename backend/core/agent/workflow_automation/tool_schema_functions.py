"""JSON schema for Automation Builder generated function specs."""

from __future__ import annotations

from backend.core.agent.workflow_automation.tool_schema_helpers import (
    _static_input_assets_schema,
)


def _functions_schema() -> dict:
    return {
        "type": "array",
        "description": (
            "Generated function specs. Each function needs key and name. Use "
            "function_template='fill_workbook' for a plain operator request "
            "such as 'do this every Monday and send it to me' when an "
            "attached XLSX/XLSM workbook should become a completed workbook "
            "output; Lodge will create the governed openpyxl source code and "
            "bind the uploaded workbook as a static input. Otherwise provide "
            "source_code that defines exactly `def run(context): ...`, or "
            "source_code_path for exact UTF-8 source already staged in this "
            "conversation's run_python workspace. Never provide both. The "
            "function runtime passes context as a plain dict. Start custom code with "
            "`inputs = context.get('inputs', [])`; inputs is a list of input "
            "asset dicts, not a mapping. Do not use context.inputs, getattr, "
            "inputs.values(), inputs.items(), or inputs.keys(). Find an input by "
            "role, upstream_node_key, or asset_kind, then read rows with "
            "`input_asset.get('rows', [])`. A file/document input provides its "
            "bytes one of two ways: small inputs carry `content_base64` (decode "
            "with base64.b64decode); large inputs instead carry "
            "`staged_path` (a relative path like 'inputs/data.jsonl.gz' the "
            "runtime wrote to disk for you). `open` is blocked; to read a staged "
            "input call the provided `open_input(staged_path, mode='rb')` builtin, "
            "which returns a streaming file handle confined to the staged inputs. "
            "When staged_path is present, STREAM it and never load the whole file "
            "into memory, e.g. for a .jsonl.gz: `import gzip, io, json` then "
            "`with gzip.GzipFile(fileobj=open_input(item['staged_path'])) as gz:\n"
            "    for raw in io.TextIOWrapper(gz, 'utf-8'):\n        rec = "
            "json.loads(raw)` and process one record at a time. Reading the "
            "provided staged_path via open_input is the only filesystem access "
            "allowed and is required for large files. Only "
            "transform workflow inputs and settings into declared outputs here. "
            "Do not call external APIs, read or write other filesystem paths, "
            "spawn processes, access environment variables, "
            "import database/cloud clients, or implement ingestion/writeback. Use "
            "connector_nodes and writeback_nodes for system boundaries. "
            "Readers and writers such as pd.read_csv, DataFrame.to_csv, "
            "Image.open, Image.save, and np.save must take an io.BytesIO or "
            "io.StringIO buffer or open_input(...), never a path or URL. "
            "Ordinary methods on your own values are fine, e.g. list.remove, "
            "StringIO.write, DataFrame.to_csv() with no path, and getattr(row, "
            "'field', None). Attribute names starting with '_' are refused, and "
            "str.format needs a constant template. "
            "input_schema and output_schema may be lists "
            "of field objects or JSON-schema object shapes. Every function must "
            "return a manifest dict with outputs[]; never return a bare DataFrame, "
            "list, or rows object. For a LARGE FAN-OUT (e.g. one document per page "
            "from a big file), do NOT accumulate every output in the returned "
            "outputs[] list (that is capped and will OOM): instead call the "
            "provided `emit_output(output_dict)` builtin once per item as you "
            "produce it (it streams each output to disk), and return "
            "`{'outputs': []}`. Streamed and returned outputs are merged. "
            "Correct minimal table pattern: "
            "`def run(context):\n    inputs = context.get('inputs', [])\n    "
            "source = next((item for item in inputs if item.get('asset_kind') == "
            "'datatable'), {})\n    rows = source.get('rows', [])\n    output_rows "
            "= [{'symbol': row.get('symbol'), 'price': row.get('price')} for row "
            "in rows]\n    return {'outputs': [{'asset_kind': 'datatable', "
            "'role': 'normalized_prices', 'display_name': 'Normalized Prices', "
            "'columns': ['symbol', 'price'], 'rows': output_rows}]}`. The runtime "
            "materializes these rows through Lodge's governed DataTable writer. "
            "Correct minimal "
            "file pattern: build bytes in memory, then return "
            "`{'outputs': [{'asset_kind': 'file', 'role': 'generated_report', "
            "'display_name': 'Audit Report', 'filename': 'audit-report.docx', "
            "'content_type': 'application/vnd.openxmlformats-officedocument."
            "wordprocessingml.document', "
            "'content_base64': base64.b64encode(data).decode('ascii'), "
            "'text': extracted_text}]}`. The runtime materializes file "
            "outputs as governed File assets with blobs and lineage. A PNG or "
            "WebP file output may add `'geo_overlay': {'key': 'noise', 'label': "
            "'Modelled noise (dBA)', 'bounds': [west, south, east, north], "
            "'opacity': 0.7, 'draw_order': 10, 'legend': {'title': 'dBA', "
            "'stops': [{'color': '#fde725', 'label': '55'}]}}` to publish it as "
            "a project map overlay; a re-run replaces it under the same key. "
            "Never return placeholder file outputs, TODO text, or a file "
            "manifest without content_base64. Correct workbook pattern for XLSX/XLSM "
            "templates: `import base64\\nfrom io import BytesIO\\nfrom openpyxl "
            "import load_workbook\\ndef run(context):\\n    inputs = "
            "context.get('inputs', [])\\n    source = next(item for item in inputs "
            "if item.get('asset_kind') in {'file', 'document'} "
            "and item.get('content_base64'))\\n"
            "    workbook = load_workbook(BytesIO(base64.b64decode(source['content_base64'])), "
            "keep_vba=True)\\n    workbook.active['A1'] = workbook.active['A1'].value or "
            "'Completed'\\n    out = BytesIO()\\n    workbook.save(out)\\n    return "
            "{'outputs': [{'asset_kind': 'file', 'filename': 'completed.xlsm', "
            "'content_type': 'application/vnd.ms-excel.sheet.macroenabled.12', "
            "'content_base64': base64.b64encode(out.getvalue()).decode('ascii'), "
            "'text': 'Completed workbook generated.'}]}`."
        ),
        "items": {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "name": {"type": "string"},
                "description": {"type": "string"},
                "function_id": {
                    "type": "string",
                    "description": (
                        "Existing function UUID to update in place. Its name must "
                        "match; omitted schemas and package requirements are preserved."
                    ),
                },
                "source_code": {"type": "string"},
                "source_code_path": {
                    "type": "string",
                    "description": (
                        "Conversation run_python workspace-relative path containing "
                        "exact UTF-8 function source. Mutually exclusive with source_code."
                    ),
                },
                "function_template": {
                    "type": "string",
                    "enum": ["fill_workbook"],
                    "description": (
                        "Optional Lodge-generated function source template. "
                        "Use fill_workbook for attached XLSX/XLSM files when "
                        "the user asks to fill the file out. Do not ask the "
                        "operator for source code or workbook internals."
                    ),
                },
                "output_filename": {
                    "type": "string",
                    "description": (
                        "Optional filename for function_template fill_workbook "
                        "or generated file outputs."
                    ),
                },
                "settings_schema": {"type": "object"},
                "settings": {
                    "type": "object",
                    "description": (
                        "Initial function settings stored on the generated "
                        "function node. Must satisfy settings_schema before run."
                    ),
                },
                "input_schema": {
                    "description": (
                        "List of input fields/assets, JSON-schema object, JSON "
                        "string, or a single output/input name string."
                    ),
                    "oneOf": [
                        {"type": "array", "items": {"type": "object"}},
                        {"type": "object"},
                        {"type": "string"},
                    ],
                },
                "input_assets": _static_input_assets_schema(
                    "Optional static Lodge assets, usually omitted because "
                    "chat attachments are auto-bound. Use for document or "
                    "datatable inputs that should be hydrated directly into "
                    "context['inputs']; document blobs include content_base64. "
                    "Every entry must use asset_id (never id) plus asset_kind. "
                    "Static inputs are hydrated independently of dependencies, "
                    "so a validation function may inspect an existing table "
                    "and return {'outputs': []} without creating a copy."
                ),
                "output_schema": {
                    "description": (
                        "List of output fields/assets, JSON-schema object, JSON "
                        "string, or a single output/input name string."
                    ),
                    "oneOf": [
                        {"type": "array", "items": {"type": "object"}},
                        {"type": "object"},
                        {"type": "string"},
                    ],
                },
                "package_requirements": {
                    "description": (
                        "Python package requirements as a list; use a list when "
                        "versions or extras contain commas."
                    ),
                    "oneOf": [
                        {"type": "array", "items": {"type": "string"}},
                        {"type": "string"},
                    ],
                },
                "dependencies": {
                    "type": "array",
                    "description": (
                        "Optional DAG dependencies. Items may be node keys, "
                        "function keys, or dependency objects with node_key/key "
                        "and optional required/on_failure/include_upstream."
                    ),
                },
                "depends_on": {
                    "type": "array",
                    "description": "Alias for dependencies.",
                },
            },
            "required": ["key", "name"],
        },
    }
