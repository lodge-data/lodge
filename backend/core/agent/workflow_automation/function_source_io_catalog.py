"""What function source may not reach, keyed by the module or method that reaches it.

The static function policy is target-aware: a call is refused because of what
its receiver resolves to, never because of its attribute name alone. This
module holds the data the analyzer in ``function_source_ast_policy`` consults:

* ``MODULE_CALLS``: functions of importable modules (the safe stdlib roots and
  the approved/requestable packages) that open a path or URL, read a pickle,
  spawn a process, or evaluate a string, keyed by ``(import root, name)`` so
  the rule holds whichever submodule path reaches the function.
* ``METHOD_CALLS``: methods that write or read a path when called on a value,
  such as ``DataFrame.to_csv`` or ``Image.save``.
* Segment and attribute denylists that close module re-exports
  (``gzip.builtins``) and interpreter reflection (``len.__self__``).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

BOUNDARY_IMPORT_ROOTS = frozenset(
    {
        "aiohttp",
        "boto3",
        "botocore",
        "duckdb",
        "ftplib",
        "glob",
        "http",
        "httpx",
        "imaplib",
        "mysql",
        "os",
        "pathlib",
        "poplib",
        "psycopg",
        "psycopg2",
        "pymongo",
        "pymysql",
        "redis",
        "requests",
        "s3fs",
        "shutil",
        "smtplib",
        "socket",
        "snowflake",
        "sqlalchemy",
        "sqlite3",
        "subprocess",
        "tempfile",
        "urllib",
        "urllib3",
    }
)


class Rule(Enum):
    ALWAYS = "always"
    TARGET = "target"
    YAML_LOADER = "yaml_loader"
    ATTR_LOOKUP = "attr_lookup"
    FORWARD_REF = "forward_ref"
    PARSER_OPTIONS = "parser_options"
    STRING_EXPR = "string_expr"


# Keywords that name the path, URL, or buffer a reader or writer uses.
TARGET_KEYWORDS = (
    "buf",
    "docx",
    "excel_writer",
    "f",
    "file",
    "file_name",
    "filename",
    "filepath_or_buffer",
    "fname",
    "fp",
    "image_file",
    "io",
    "movie_file",
    "path",
    "path_or_buf",
    "path_or_buffer",
    "pptx",
    "source",
    "stream",
    "stylesheet",
)


@dataclass(frozen=True)
class CallSpec:
    rule: Rule
    reason: str
    position: int | None = 0
    keywords: tuple[str, ...] = TARGET_KEYWORDS
    # Lists of lines (``np.loadtxt(text.splitlines())``) are data, not paths.
    accepts_lines: bool = False
    # The result wraps its target, so it is a safe buffer when the target is.
    yields_stream: bool = False


_READS = "reads a file path or URL"
_WRITES = "writes to a file path"
_STREAM_OPENS = "opens a file path"


def _target(
    reason: str,
    *,
    position: int | None = 0,
    keywords: tuple[str, ...] = TARGET_KEYWORDS,
    accepts_lines: bool = False,
    yields_stream: bool = False,
) -> CallSpec:
    return CallSpec(Rule.TARGET, reason, position, keywords, accepts_lines, yields_stream)


def _always(reason: str) -> CallSpec:
    return CallSpec(Rule.ALWAYS, reason, position=None, keywords=())


_PANDAS_READERS = (
    "ExcelFile",
    "read_csv",
    "read_excel",
    "read_feather",
    "read_fwf",
    "read_html",
    "read_json",
    "read_orc",
    "read_parquet",
    "read_sas",
    "read_stata",
    "read_table",
    "read_xml",
)
_PANDAS_ALWAYS = {
    "HDFStore": "opens an HDF5 file path",
    "read_clipboard": "reads the system clipboard through a subprocess",
    "read_gbq": "queries BigQuery over the network",
    "read_hdf": "reads an HDF5 file path",
    "read_pickle": "unpickles data, which can run arbitrary code",
    "read_spss": "reads an SPSS file path",
    "read_sql": "queries a database",
    "read_sql_query": "queries a database",
    "read_sql_table": "queries a database",
}
_SCIPY_FILE_FUNCTIONS = (
    "FortranFile",
    "hb_read",
    "hb_write",
    "loadarff",
    "loadmat",
    "mminfo",
    "mmread",
    "mmwrite",
    "netcdf_file",
    "read",
    "readsav",
    "savemat",
    "whosmat",
    "write",
)
_COMPRESSION_OPENERS = {
    ("gzip", "open"): ("filename",),
    ("gzip", "GzipFile"): ("filename",),
    ("bz2", "open"): ("filename",),
    ("bz2", "BZ2File"): ("filename",),
    ("lzma", "open"): ("filename",),
    ("lzma", "LZMAFile"): ("filename",),
}

MODULE_CALLS: dict[tuple[str, str], CallSpec] = {
    ("io", "open"): _always("opens a file path"),
    ("io", "open_code"): _always("opens a file path"),
    ("io", "FileIO"): _always("opens a file path"),
    **{
        key: _target(_STREAM_OPENS, keywords=keywords, yields_stream=True)
        for key, keywords in _COMPRESSION_OPENERS.items()
    },
    **{("pandas", name): _target(_READS) for name in _PANDAS_READERS},
    **{("pandas", name): _always(reason) for name, reason in _PANDAS_ALWAYS.items()},
    ("pandas", "ExcelWriter"): _target(_WRITES, yields_stream=True),
    ("pandas", "to_pickle"): _target(_WRITES, position=1),
    ("pandas", "eval"): CallSpec(Rule.STRING_EXPR, "evaluates an expression string"),
    ("numpy", "DataSource"): _always("opens file paths and URLs"),
    ("numpy", "fromfile"): _target(_READS),
    ("numpy", "fromregex"): _target(_READS),
    ("numpy", "genfromtxt"): _target(_READS, accepts_lines=True),
    ("numpy", "load"): _target(_READS),
    ("numpy", "loadtxt"): _target(_READS, accepts_lines=True),
    ("numpy", "memmap"): _target("maps a file path into memory"),
    ("numpy", "open_memmap"): _target("maps a file path into memory"),
    ("numpy", "save"): _target(_WRITES),
    ("numpy", "savetxt"): _target(_WRITES),
    ("numpy", "savez"): _target(_WRITES),
    ("numpy", "savez_compressed"): _target(_WRITES),
    **{("scipy", name): _target("reads or writes a file path") for name in _SCIPY_FILE_FUNCTIONS},
    ("PIL", "open"): _target(_READS),
    ("PIL", "getOpenProfile"): _target(_READS),
    ("PIL", "load_path"): _target(_READS),
    ("PIL", "truetype"): _target(_READS, keywords=("font",)),
    ("lxml", "parse"): _target(_READS),
    ("lxml", "iterparse"): _target(_READS),
    ("lxml", "DTD"): _target(_READS, keywords=("file",)),
    ("lxml", "XMLSchema"): _target(_READS, position=None, keywords=("file",)),
    ("lxml", "RelaxNG"): _target(_READS, position=None, keywords=("file",)),
    ("lxml", "Schematron"): _target(_READS, position=None, keywords=("file",)),
    ("lxml", "XSLT"): _always("runs a stylesheet that can read and write files"),
    ("lxml", "XInclude"): _always("includes documents from file paths and URLs"),
    ("lxml", "open_in_browser"): _always("starts a browser process"),
    ("lxml", "submit_form"): _always("submits a form over the network"),
    **{
        ("lxml", name): CallSpec(Rule.PARSER_OPTIONS, "can load external entities")
        for name in (
            "ETCompatXMLParser",
            "HTMLParser",
            "HTMLPullParser",
            "XMLParser",
            "XMLPullParser",
        )
    },
    ("openpyxl", "load_workbook"): _target(_READS),
    ("openpyxl", "ExcelReader"): _target(_READS),
    ("openpyxl", "save_workbook"): _target(_WRITES, position=1),
    ("docx", "Document"): _target(_READS),
    ("pptx", "Presentation"): _target(_READS),
    ("pypdf", "PdfReader"): _target(_READS),
    ("pypdf", "PdfWriter"): _target(_WRITES, keywords=("fileobj", "clone_from")),
    ("yaml", "load"): CallSpec(Rule.YAML_LOADER, "can construct arbitrary Python objects"),
    ("yaml", "load_all"): CallSpec(Rule.YAML_LOADER, "can construct arbitrary Python objects"),
    **{
        ("yaml", name): _always("constructs arbitrary Python objects")
        for name in (
            "Constructor",
            "FullConstructor",
            "FullLoader",
            "Loader",
            "UnsafeConstructor",
            "UnsafeLoader",
            "full_load",
            "full_load_all",
            "unsafe_load",
            "unsafe_load_all",
        )
    },
    ("dateutil", "tzfile"): _target(_READS),
    ("pydantic", "load_file"): _always("reads a file path and can unpickle it"),
    ("pydantic", "parse_file_as"): _always("reads a file path"),
    ("operator", "attrgetter"): CallSpec(Rule.ATTR_LOOKUP, "looks up attributes by name"),
    ("operator", "methodcaller"): CallSpec(Rule.ATTR_LOOKUP, "looks up a method by name"),
    ("typing", "ForwardRef"): CallSpec(Rule.FORWARD_REF, "evaluates a type expression string"),
}

SAFE_YAML_LOADERS = frozenset({"BaseLoader", "CBaseLoader", "CSafeLoader", "SafeLoader"})

# Methods called on values (receiver type is unknown statically). A method that
# takes a target is allowed with no target, ``None``, or an in-memory buffer.
METHOD_CALLS: dict[str, CallSpec] = {
    **{
        name: _target(_WRITES)
        for name in (
            "dump",
            "save",
            "to_csv",
            "to_excel",
            "to_feather",
            "to_html",
            "to_json",
            "to_latex",
            "to_markdown",
            "to_orc",
            "to_parquet",
            "to_pickle",
            "to_stata",
            "to_string",
            "to_xml",
            "tofile",
        )
    },
    "add_movie": _target(_READS),
    "add_picture": _target(_READS),
    "to_clipboard": _always("writes the system clipboard through a subprocess"),
    "to_hdf": _always("writes an HDF5 file path"),
    "to_sql": _always("writes to a database"),
    "download_grids": _always("downloads projection grids over the network"),
    "parse_file": _always("reads a file path"),
    "xinclude": _always("includes documents from file paths and URLs"),
    "eval": CallSpec(Rule.STRING_EXPR, "evaluates an expression string"),
    "query": CallSpec(Rule.STRING_EXPR, "evaluates an expression string"),
}
# ``write`` is ordinary on buffers (``io.StringIO().write(text)``); it reaches a
# path only on XML trees and PDF writers, so it is checked on those receivers.
DOCUMENT_WRITE_METHODS: dict[str, CallSpec] = {
    name: _target(_WRITES) for name in ("write", "write_c14n", "write_output")
}
DOCUMENT_WRITE_ROOTS = frozenset({"lxml", "pypdf"})

STREAM_CONSTRUCTORS = frozenset({("io", "BytesIO"), ("io", "StringIO")})
STREAM_WRAPPERS = frozenset(
    {
        ("io", "BufferedRandom"),
        ("io", "BufferedReader"),
        ("io", "BufferedWriter"),
        ("io", "TextIOWrapper"),
    }
)

# Builtins removed from the function runtime (``_function_runner``) and refused
# here so the author sees the reason before a run.
BLOCKED_BUILTINS: dict[str, str] = {
    "breakpoint": "starts an interactive debugger",
    "compile": "compiles code from a string",
    "eval": "runs code from a string",
    "exec": "runs code from a string",
    "globals": "exposes the module namespace and its builtins",
    "input": "reads from the terminal",
    "locals": "exposes the interpreter namespace",
    "open": "opens a file path",
}
REFLECTION_BUILTINS = frozenset({"delattr", "getattr", "hasattr", "setattr", "vars"})
# ``str.format`` and ``string.Formatter`` resolve ``{0.attr}`` and ``{0[key]}``
# fields by name, so their templates are checked like attribute lookups.
FORMAT_METHODS = frozenset({"format", "format_map", "vformat"})
REFLECTION_NAMES = frozenset({"__builtins__", "__import__", "__loader__", "__spec__"})

# Attributes that reach interpreter internals from any value: ``len.__self__``
# is the real builtins module, ``f.__globals__`` a module namespace, and frames
# and code objects lead to both.
REFLECTION_ATTRS = frozenset(
    {
        "__base__",
        "__bases__",
        "__builtins__",
        "__closure__",
        "__code__",
        "__func__",
        "__getattribute__",
        "__globals__",
        "__import__",
        "__loader__",
        "__mro__",
        "__objclass__",
        "__reduce__",
        "__reduce_ex__",
        "__self__",
        "__spec__",
        "__subclasses__",
        "ag_code",
        "ag_frame",
        "cr_code",
        "cr_frame",
        "ctypes",
        "f_back",
        "f_builtins",
        "f_code",
        "f_globals",
        "f_locals",
        "gi_code",
        "gi_frame",
        "get_field",
        "tb_frame",
    }
)

# Module re-exports that would hand a function a module it may not import,
# e.g. ``gzip.builtins.open`` or ``typing.sys.modules``.
BLOCKED_MODULE_SEGMENTS = BOUNDARY_IMPORT_ROOTS | frozenset(
    {
        "_thread",
        "asyncio",
        "atexit",
        "builtins",
        "cffi",
        "code",
        "codeop",
        "concurrent",
        "ctypes",
        "ctypeslib",
        "datasets",
        "dbm",
        "distutils",
        "extbuild",
        "f2py",
        "faulthandler",
        "fcntl",
        "gc",
        "ImageGrab",
        "ImageShow",
        "importlib",
        "inspect",
        "linecache",
        "marshal",
        "mmap",
        "multiprocessing",
        "nt",
        "pickle",
        "pkgutil",
        "posix",
        "pty",
        "pydoc",
        "resource",
        "runpy",
        "select",
        "selectors",
        "setuptools",
        "shelve",
        "signal",
        "ssl",
        "sys",
        "tarfile",
        "threading",
        "types",
        "webbrowser",
        "zipfile",
        "zipimport",
    }
)
BLOCKED_MODULE_SEGMENTS_BY_ROOT: dict[str, frozenset[str]] = {
    "bz2": frozenset({"io"}),
    "gzip": frozenset({"io"}),
    "lzma": frozenset({"io"}),
    "pyproj": frozenset({"datadir", "network", "sync"}),
}
ALLOWED_MODULE_DUNDERS = frozenset({"__all__", "__doc__", "__name__", "__version__"})
