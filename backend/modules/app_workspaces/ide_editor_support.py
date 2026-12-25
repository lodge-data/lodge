"""Editor-only TypeScript scaffolding for browser IDE sessions.

The IDE runs networkless, so a session directory never holds `node_modules`.
Without any project configuration the bundled TypeScript service reports every
import as unresolved and every JSX tag as untyped, which buries real mistakes
under hundreds of false errors.

Lodge writes two files into the session directory to describe the runtime the
preview actually provides: a `tsconfig.json` and ambient declarations for the
modules an app may import. Both carry a marker line and are dropped when the
session is saved, so they never enter the app's source. An app that ships its
own file at either path keeps it untouched.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

MARKER = "lodge:editor-scaffold"
TSCONFIG_PATH = "tsconfig.json"
TYPES_PATH = "lodge-app-env.d.ts"
SCAFFOLD_PATHS = (TSCONFIG_PATH, TYPES_PATH)
_MARKER_LINE = f"// {MARKER}"

_TSCONFIG = (
    _MARKER_LINE
    + """ - Lodge provides this file to the browser editor.
// It is not part of your app's saved source, and Lodge rewrites it each time
// the editor opens.
{
  "compilerOptions": {
    "target": "ES2022",
    "lib": ["ES2022", "DOM", "DOM.Iterable"],
    "module": "ESNext",
    "moduleResolution": "Bundler",
    "jsx": "react-jsx",
    "allowJs": true,
    "noEmit": true,
    "resolveJsonModule": true,
    "skipLibCheck": true,
    "strict": false,
    "types": []
  },
  // Every source file the app ships, wherever the author put it, so no
  // file falls back to an unconfigured project.
  "include": ["**/*.ts", "**/*.tsx", "**/*.js", "**/*.jsx"]
}
"""
)

_TYPES_HEADER = (
    _MARKER_LINE
    + """ - Lodge provides these declarations to the
// browser editor. They are not part of your app's saved source.
//
// The preview loads packages straight from their published ES modules, so
// most package types are not available offline. React 19 uses the declarations
// bundled with the editor; other dependencies resolve to `any` here.

declare namespace JSX {
  type Element = any;
  interface ElementClass {
    render?: unknown;
  }
  interface ElementAttributesProperty {
    props: unknown;
  }
  interface ElementChildrenAttribute {
    children: unknown;
  }
  interface IntrinsicAttributes {
    key?: string | number | null;
  }
  interface IntrinsicElements {
    [name: string]: any;
  }
}

// Lodge's own modules. The preview supplies both; they are never installed.
declare module "@lodge/sdk";
declare module "@lodge/network";
declare module "@lodge/maps";
declare module "@lodge/layout";

// The compiler resolves a relative import to .css and .json alongside
// the script extensions; nothing else is a source file here.
declare module "*.css";
"""
)


_REACT_JSX_DECLARATIONS = """\
declare module "react/jsx-runtime" {
  export const Fragment: any;
  export function jsx(type: any, props: any, key?: any): any;
  export function jsxs(type: any, props: any, key?: any): any;
  export import JSX = globalThis.JSX;
}

declare module "react/jsx-dev-runtime" {
  export const Fragment: any;
  export function jsxDEV(type: any, props: any, key?: any): any;
  export import JSX = globalThis.JSX;
}
"""


def editor_scaffold(
    dependencies: Mapping[str, str], *, bundled_react_types: bool = True
) -> dict[str, str]:
    """Return the editor-only files, keyed by their path in the session tree."""

    tsconfig = _TSCONFIG
    use_react_types = bundled_react_types and dependencies.get("react", "").split(".", 1)[0] == "19"
    if use_react_types:
        paths = {
            "react": ["/opt/openvscode-server/lodge-types/node_modules/@types/react/index.d.ts"],
            "react/*": ["/opt/openvscode-server/lodge-types/node_modules/@types/react/*"],
        }
        replacement = f'    "types": [],\n    "paths": {json.dumps(paths)}'
        tsconfig = tsconfig.replace('    "types": []', replacement)
    return {TSCONFIG_PATH: tsconfig, TYPES_PATH: _declarations(dependencies, use_react_types)}


def is_editor_scaffold(path: str, content: str) -> bool:
    """Report whether a scanned file is Lodge's scaffolding rather than source."""

    return path in SCAFFOLD_PATHS and content.startswith(_MARKER_LINE)


def _declarations(dependencies: Mapping[str, str], use_react_types: bool) -> str:
    lines = [_TYPES_HEADER]
    if not use_react_types:
        lines.append(_REACT_JSX_DECLARATIONS)
    for name in sorted(dependencies):
        if name == "react" and use_react_types:
            continue
        # `import "pkg"` and `import "pkg/subpath"` both reach esm.sh at build
        # time, so both resolve here. json.dumps quotes the specifier exactly.
        lines.append(f"declare module {json.dumps(name)};")
        lines.append(f"declare module {json.dumps(f'{name}/*')};")
    return "\n".join(lines) + "\n"


__all__ = [
    "SCAFFOLD_PATHS",
    "TSCONFIG_PATH",
    "TYPES_PATH",
    "editor_scaffold",
    "is_editor_scaffold",
]
