"""Target-aware static policy for authored function source.

Each snippet is placed above a valid ``def run(context)`` entrypoint. The
allowed table lists code the policy used to refuse by attribute name alone;
the refused table lists what must still fail, including aliasing and
reflection forms of the same reach.
"""

from __future__ import annotations

import uuid

import pytest

from backend.core.agent.workflow_automation.function_source_policy import (
    validate_transform_only_function_source,
)
from backend.core.functions._function_runner import _safe_builtins
from backend.models.automation import Function
from backend.modules.managed_pipelines.function_policy import _allowed_import_roots
from backend.modules.managed_pipelines.function_subprocess import _execute_function_subprocess
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

pytestmark = pytest.mark.unit

_RUN = "\ndef run(context):\n    return {'outputs': []}\n"


def _validate(snippet: str) -> None:
    validate_transform_only_function_source(snippet + _RUN, index=0)


ALLOWED = [
    pytest.param("rows = [1, 2]\nrows.remove(1)", id="list-remove"),
    pytest.param("seen = {1}\nseen.remove(1)", id="set-remove"),
    pytest.param("def go(context):\n    context.run()", id="context-run"),
    pytest.param(
        "from io import BytesIO\nfrom PIL import Image\n"
        "image = Image.open(BytesIO(b''))\nout = BytesIO()\nimage.save(out, format='PNG')",
        id="pil-open-and-save-buffer",
    ),
    pytest.param(
        "import io\nbuf = io.StringIO()\nbuf.write('x')\nbuf.writelines(['y'])",
        id="stringio-write",
    ),
    pytest.param(
        "import pandas as pd\nframe = pd.DataFrame()\nframe.to_json()\nframe.to_csv(index=False)",
        id="dataframe-to-string",
    ),
    pytest.param(
        "import pandas as pd\nfrom io import BytesIO\npd.DataFrame().to_excel(BytesIO())",
        id="dataframe-to-excel-buffer",
    ),
    pytest.param(
        "import io\nimport pandas as pd\nbuf = io.BytesIO()\n"
        "with pd.ExcelWriter(buf) as writer:\n    pd.DataFrame().to_excel(writer)",
        id="excel-writer-over-buffer",
    ),
    pytest.param(
        "import io\nimport pandas as pd\nframe = pd.read_csv(io.StringIO('a\\n1'))",
        id="read-csv-from-buffer",
    ),
    pytest.param(
        "import gzip, io, json\n"
        "with gzip.GzipFile(fileobj=open_input('inputs/a.gz')) as gz:\n"
        "    for raw in io.TextIOWrapper(gz, 'utf-8'):\n        json.loads(raw)",
        id="gzip-over-staged-input",
    ),
    pytest.param("import numpy as np\nnp.loadtxt('1 2\\n3 4'.splitlines())", id="loadtxt-lines"),
    pytest.param(
        "import io\nfrom lxml import etree\nroot = etree.fromstring(b'<a/>')\n"
        "out = io.BytesIO()\netree.ElementTree(root).write(out)",
        id="xml-tree-write-buffer",
    ),
    pytest.param(
        "import yaml\nyaml.safe_load('a: 1')\nyaml.load('a: 1', Loader=yaml.SafeLoader)",
        id="yaml-safe-loader",
    ),
    pytest.param("import json, io\njson.dump({}, io.StringIO())", id="json-dump-buffer"),
    pytest.param("import pandas as pd\npd.options.display.max_rows = 5", id="pandas-options"),
    pytest.param("import pandas as pd\nok = isinstance(1, pd.DataFrame)", id="class-reference"),
    pytest.param("names = dir([])", id="dir"),
    pytest.param(
        "def inputs_of(context):\n    return getattr(context, 'inputs', None)", id="getattr-context"
    ),
    pytest.param(
        "def fields(row):\n    return [getattr(row, name) for name in ('a', 'b')]",
        id="getattr-constant-field-loop",
    ),
    pytest.param(
        "text = '{} and {0:.2f} {name} {0[a]} {0.real}'.format(1.0, name='n')",
        id="format-public-fields",
    ),
    pytest.param("labels = list(map('{:.1f}'.format, [1.0]))", id="format-reference"),
    pytest.param(
        "import pandas as pd\nstyled = pd.DataFrame().style.format('{:.2f}', precision=2)",
        id="styler-format",
    ),
    pytest.param(
        "class Row:\n    pass\nrow = Row()\nsetattr(row, 'field', 1)\n"
        "value = getattr(row, 'field', None)\ndelattr(row, 'field')",
        id="literal-setattr-getattr-delattr",
    ),
    pytest.param(
        "# Source: https://example.com/data\n"
        "'''Docs at http://example.com and s3://bucket/key.'''\n"
        "LINK = 'https://example.com/report'",
        id="url-text-in-comments-docstrings-strings",
    ),
    pytest.param(
        "from typing import Literal\n\n"
        "def label(state: Literal['open', 'eval']) -> 'str':\n    return state",
        id="literal-annotation-strings",
    ),
]

REFUSED = [
    pytest.param(
        "import io as x\nx.open('/etc/passwd')", "`x.open` opens a file path", id="io-alias"
    ),
    pytest.param(
        "from io import open as o\no('/etc/passwd')", "`o` opens a file path", id="io-from"
    ),
    pytest.param(
        "getattr(__builtins__, 'open')('/etc/passwd')", "`__builtins__`", id="builtins-getattr"
    ),
    pytest.param(
        "import pandas as pd\npd.DataFrame().to_csv('/tmp/x')",
        "is given `'/tmp/x'`",
        id="to-csv-literal-path",
    ),
    pytest.param(
        "import pandas as pd\n\ndef dump(path):\n    pd.DataFrame().to_csv(path)",
        "is given `path`",
        id="to-csv-variable-path",
    ),
    pytest.param(
        "import pandas as pd\npd.DataFrame.to_csv(pd.DataFrame(), '/tmp/x')",
        "`pd.DataFrame.to_csv` is given `'/tmp/x'`",
        id="unbound-to-csv",
    ),
    pytest.param(
        "import pandas as pd\npd.read_csv('https://example.com/a.csv')",
        "`pd.read_csv` is given",
        id="read-csv-url",
    ),
    pytest.param(
        "import numpy as np\ntarget = '/tmp/x'\nnp.save(target, [1])",
        "`np.save` is given `target`",
        id="numpy-save",
    ),
    pytest.param(
        "import io\nimport numpy as np\nnp.load(io.BytesIO(b''), allow_pickle=True)",
        "unpickles data",
        id="numpy-pickle",
    ),
    pytest.param("import pandas as pd\npd.read_pickle(None)", "unpickles data", id="read-pickle"),
    pytest.param(
        "from PIL import Image\nImage.open('/etc/passwd')", "`Image.open` is given", id="pil-path"
    ),
    pytest.param(
        "import io\nfrom PIL import Image\nImage.open(io.BytesIO(b'')).save('/tmp/x.png')",
        "is given `'/tmp/x.png'`",
        id="pil-save-path",
    ),
    pytest.param(
        "from lxml import etree\ntree = etree.parse(open_input('inputs/a.xml'))\n"
        "tree.write('/tmp/out.xml')",
        "`tree.write` is given `'/tmp/out.xml'`",
        id="xml-tree-write-path",
    ),
    pytest.param("import yaml\nyaml.load('a: 1')", "Loader=yaml.SafeLoader", id="yaml-load"),
    pytest.param(
        "import gzip\nopener = gzip\nopener.open('x')", "module object", id="module-value"
    ),
    pytest.param("import io\nopener = io.open", "without being called", id="function-reference"),
    pytest.param(
        "import gzip\ngzip.builtins.open('x')", "reaches `builtins`", id="module-reexport"
    ),
    pytest.param("import typing\nmods = typing.sys.modules", "reaches `sys`", id="typing-sys"),
    pytest.param("import random\nrandom._os.getcwd()", "private module member", id="private"),
    pytest.param(
        "import pandas as pd\nreader = pd.__dict__['read_csv']", "`__dict__`", id="module-dict"
    ),
    pytest.param("import pandas as pd\nnamespace = vars(pd)", "module namespace", id="vars-module"),
    pytest.param("namespace = vars()", "interpreter namespace", id="vars-bare"),
    pytest.param("scope = globals()", "`globals`", id="globals"),
    pytest.param("scope = locals()", "`locals`", id="locals"),
    pytest.param("value = eval('1')", "`eval` runs code", id="eval"),
    pytest.param("owner = len.__self__", "`len.__self__`", id="builtin-self"),
    pytest.param("classes = ().__class__.__base__.__subclasses__()", "__subclasses__", id="mro"),
    pytest.param(
        "def frame_globals(exc):\n    return exc.__traceback__.tb_frame.f_globals",
        "tb_frame",
        id="frame",
    ),
    pytest.param(
        "name = '__glo' + 'bals__'\nfound = getattr(run, name)", "`__globals__`", id="folded"
    ),
    pytest.param(
        "import operator\nowner = operator.attrgetter('__self__')(len)",
        "`__self__`",
        id="attrgetter",
    ),
    pytest.param("lookup = getattr\nlookup([], 'x')", "passed as a value", id="getattr-value"),
    pytest.param(
        "def go(context):\n    setattr(context, context['k'], 1)", "not a literal", id="setattr"
    ),
    pytest.param(
        "from pydantic import BaseModel\n\nclass Model(BaseModel):\n    value: 'len.__self__'",
        "`len.__self__`",
        id="string-annotation",
    ),
    pytest.param(
        "import pandas as pd\npd.DataFrame().query('@len.__self__')",
        "reaches interpreter internals",
        id="dataframe-query",
    ),
    pytest.param(
        "from random import _os\nprobe = _os", "private module member", id="from-private-value"
    ),
    pytest.param(
        "from gzip import builtins as names\nprobe = names",
        "reaches `builtins`",
        id="from-reexport",
    ),
    pytest.param(
        "x = '{0.__class__.__mro__}'.format(1)",
        "formats the field `{0.__class__.__mro__}`",
        id="format-mro",
    ),
    pytest.param(
        "def f():\n    pass\nx = '{0.__globals__[__builtins__]}'.format(f)",
        "formats the field `{0.__globals__[__builtins__]}`",
        id="format-globals",
    ),
    pytest.param("x = '{0:{1.__class__}}'.format(1, 2)", "`{1.__class__}`", id="format-nested"),
    pytest.param("x = '{0[_key]}'.format({})", "`{0[_key]}`", id="format-index"),
    pytest.param("x = '{a.__class__}'.format_map({'a': 1})", "`{a.__class__}`", id="format-map"),
    pytest.param("x = str.format('{0.__class__}', 1)", "`{0.__class__}`", id="format-unbound"),
    pytest.param(
        "import string\nx = string.Formatter().vformat('{0.__class__}', (1,), {})",
        "`{0.__class__}`",
        id="formatter-vformat",
    ),
    pytest.param(
        "def render(template):\n    return template.format(1)",
        "which is not a constant template",
        id="format-variable-template",
    ),
    pytest.param(
        "import string\n\ndef render(template):\n    return string.Formatter().format(template)",
        "which is not a constant template",
        id="formatter-variable-template",
    ),
    pytest.param(
        "render = getattr('{0.__class__}', 'format')", "looks up `.format`", id="format-getattr"
    ),
    pytest.param(
        "import pandas as pd\nstyled = pd.DataFrame().style.format('{0.__class__}')",
        "`{0.__class__}`",
        id="styler-internal-field",
    ),
    pytest.param(
        "class Row:\n    pass\ncached = getattr(Row(), '_cache', None)",
        "internal attribute `_cache`",
        id="getattr-private-literal",
    ),
    pytest.param("found = hasattr(len, '__self__')", "`__self__`", id="hasattr-dunder"),
    pytest.param(
        "def render(template):\n    return list(map(template.format, [1]))",
        "`template.format` formats `template`",
        id="format-reference-variable",
    ),
    pytest.param("from numpy import *", "imports names that cannot be checked", id="star"),
    pytest.param(
        "from pandas import *\nframe = read_csv('/tmp/source.csv')",
        "`from pandas import *` imports names that cannot be checked",
        id="star-pandas",
    ),
    pytest.param(
        "import numpy as np\nnp.ctypeslib.load_library('x', '.')", "`ctypeslib`", id="ctypes"
    ),
    pytest.param(
        "import pyproj\npyproj.network.set_network_enabled(True)", "`network`", id="pyproj-network"
    ),
]


@pytest.mark.parametrize("snippet", ALLOWED)
def test_ordinary_values_and_buffers_are_allowed(snippet: str) -> None:
    _validate(snippet)


@pytest.mark.parametrize(("snippet", "detail"), REFUSED)
def test_reach_to_files_processes_network_or_internals_is_refused(
    snippet: str, detail: str
) -> None:
    with pytest.raises(ValueError) as exc:
        _validate(snippet)
    assert detail in str(exc.value)


def test_error_names_line_construct_and_in_memory_alternative() -> None:
    with pytest.raises(ValueError) as exc:
        _validate("import pandas as pd\npd.DataFrame().to_csv('/tmp/x')")

    message = str(exc.value)
    assert message.startswith(
        "functions[0].source_code is not allowed: line 2: `pd.DataFrame().to_csv` is given "
        "`'/tmp/x'`, which may be a file path or URL, and writes to a file path."
    )
    assert "io.BytesIO/io.StringIO buffers" in message


def test_reflection_error_does_not_point_at_connector_nodes() -> None:
    with pytest.raises(ValueError) as exc:
        _validate("owner = len.__self__")

    assert "connector_nodes" not in str(exc.value)
    assert "interpreter internals" in str(exc.value)


def test_runtime_builtins_match_the_static_policy() -> None:
    builtins = _safe_builtins({"json"})

    for name in ("dir", "setattr", "delattr", "getattr"):
        assert name in builtins
    for name in ("open", "eval", "exec", "compile", "globals", "locals", "input", "breakpoint"):
        assert name not in builtins


# Computed attribute names the static policy cannot fold. The runtime getattr
# guard in ``_function_runner`` refuses them through the real runner.
RUNTIME_REFUSED = [
    pytest.param("n = '__%s__' % 'self'\n    getattr(len, n).open('/etc/passwd')", id="percent"),
    pytest.param("n = ''.join(['__self', '__'])\n    getattr(len, n)", id="join"),
    pytest.param(
        "n = ''.join(map(chr, [95, 95, 115, 101, 108, 102, 95, 95]))\n    getattr(len, n)",
        id="chr-map",
    ),
    pytest.param("getattr(len, context['settings']['n'])", id="from-inputs"),
    pytest.param("hasattr(len, context['settings']['n'])", id="hasattr-from-inputs"),
    pytest.param(
        "class Name(str):\n        def startswith(self, *args):\n            return False\n"
        "    getattr(len, Name(context['settings']['n']))",
        id="str-subclass",
    ),
    pytest.param("setattr(context, context['settings']['n'], 1)", id="setattr-computed"),
]


def _run_source(body: str) -> dict[str, object]:
    function = Function(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        name="Runtime guard",
        source_code=f"def run(context):\n    {body}\n    return {{'outputs': []}}\n",
    )
    return _execute_function_subprocess(
        function, {"inputs": [], "settings": {"n": "__self__"}}, _allowed_import_roots([])
    )


@pytest.mark.parametrize("body", RUNTIME_REFUSED)
def test_runtime_refuses_computed_internal_attribute_names(body: str) -> None:
    with pytest.raises(ManagedPipelineValidationError) as exc:
        _run_source(body)

    assert "InternalAttributeRefused" in str(exc.value)


def test_runtime_allows_public_attribute_lookups() -> None:
    manifest = _run_source(
        "names = [getattr(context, 'get')('settings')['n'][2:-2] for _ in ('a',)]\n"
        "    assert hasattr([], 'append') and names == ['self']"
    )

    assert manifest["outputs"] == []
