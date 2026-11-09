"""Layout check for the shipped plugin folder.

Dev tooling; never shipped. `check_layout` returns `{"findings": [...]}`. The
CLI follows the shipped script contract: it prints that value as one compact
JSON line, or `{"error": "findings", ...}` and exit 1 when it has findings.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Dict, FrozenSet, List, Optional, Set, Tuple

_SCRIPTS = Path(__file__).resolve().parents[2] / "plugin" / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from script_result import fail, ok, run  # noqa: E402

# Union of the standard-library module names of Python 3.9 to 3.15 (the newest
# version CI runs): 3.9 from its library folder, 3.10 and later from
# `sys.stdlib_module_names`. Names removed in 3.10 (`formatter`, `parser`,
# `symbol`) stay, so the check gives the same result on every version. When a
# newer Python adds a module, add its name here.
STDLIB_NAMES: FrozenSet[str] = frozenset(
    {
        "__future__",
        "__phello__.foo",
        "_abc",
        "_aix_support",
        "_android_support",
        "_apple_support",
        "_ast",
        "_ast_unparse",
        "_asyncio",
        "_bisect",
        "_blake2",
        "_bootlocale",
        "_bootsubprocess",
        "_bz2",
        "_codecs",
        "_codecs_cn",
        "_codecs_hk",
        "_codecs_iso2022",
        "_codecs_jp",
        "_codecs_kr",
        "_codecs_tw",
        "_collections",
        "_collections_abc",
        "_colorize",
        "_compat_pickle",
        "_compression",
        "_contextvars",
        "_crypt",
        "_csv",
        "_ctypes",
        "_ctypes_test",
        "_curses",
        "_curses_panel",
        "_datetime",
        "_dbm",
        "_decimal",
        "_elementtree",
        "_frozen_importlib",
        "_frozen_importlib_external",
        "_functools",
        "_gdbm",
        "_hashlib",
        "_heapq",
        "_hmac",
        "_imp",
        "_interpchannels",
        "_interpqueues",
        "_interpreters",
        "_io",
        "_ios_support",
        "_json",
        "_locale",
        "_lsprof",
        "_lzma",
        "_markupbase",
        "_math_integer",
        "_md5",
        "_msi",
        "_multibytecodec",
        "_multiprocessing",
        "_opcode",
        "_opcode_metadata",
        "_operator",
        "_osx_support",
        "_overlapped",
        "_peg_parser",
        "_pickle",
        "_posixshmem",
        "_posixsubprocess",
        "_py_abc",
        "_py_warnings",
        "_pydatetime",
        "_pydecimal",
        "_pyio",
        "_pylong",
        "_pyrepl",
        "_queue",
        "_random",
        "_remote_debugging",
        "_scproxy",
        "_sha1",
        "_sha2",
        "_sha256",
        "_sha3",
        "_sha512",
        "_signal",
        "_sitebuiltins",
        "_socket",
        "_sqlite3",
        "_sre",
        "_ssl",
        "_stat",
        "_statistics",
        "_string",
        "_strptime",
        "_struct",
        "_suggestions",
        "_symtable",
        "_sysconfig",
        "_sysconfigdata__darwin_darwin",
        "_testbuffer",
        "_testcapi",
        "_testimportmultiple",
        "_testinternalcapi",
        "_testmultiphase",
        "_thread",
        "_threading_local",
        "_tkinter",
        "_tokenize",
        "_tracemalloc",
        "_types",
        "_typing",
        "_uuid",
        "_warnings",
        "_weakref",
        "_weakrefset",
        "_winapi",
        "_wmi",
        "_xxsubinterpreters",
        "_xxtestfuzz",
        "_zoneinfo",
        "_zstd",
        "abc",
        "aifc",
        "annotationlib",
        "antigravity",
        "argparse",
        "array",
        "ast",
        "asynchat",
        "asyncio",
        "asyncore",
        "atexit",
        "audioop",
        "base64",
        "bdb",
        "binascii",
        "binhex",
        "bisect",
        "builtins",
        "bz2",
        "cProfile",
        "calendar",
        "cgi",
        "cgitb",
        "chunk",
        "cmath",
        "cmd",
        "code",
        "codecs",
        "codeop",
        "collections",
        "colorsys",
        "compileall",
        "compression",
        "concurrent",
        "configparser",
        "contextlib",
        "contextvars",
        "copy",
        "copyreg",
        "crypt",
        "csv",
        "ctypes",
        "curses",
        "dataclasses",
        "datetime",
        "dbm",
        "decimal",
        "difflib",
        "dis",
        "distutils",
        "doctest",
        "email",
        "encodings",
        "ensurepip",
        "enum",
        "errno",
        "faulthandler",
        "fcntl",
        "filecmp",
        "fileinput",
        "fnmatch",
        "formatter",
        "fractions",
        "ftplib",
        "functools",
        "gc",
        "genericpath",
        "getopt",
        "getpass",
        "gettext",
        "glob",
        "graphlib",
        "grp",
        "gzip",
        "hashlib",
        "heapq",
        "hmac",
        "html",
        "http",
        "idlelib",
        "imaplib",
        "imghdr",
        "imp",
        "importlib",
        "inspect",
        "io",
        "ipaddress",
        "itertools",
        "json",
        "keyword",
        "lib2to3",
        "linecache",
        "locale",
        "logging",
        "lzma",
        "mailbox",
        "mailcap",
        "marshal",
        "math",
        "mimetypes",
        "mmap",
        "modulefinder",
        "msilib",
        "msvcrt",
        "multiprocessing",
        "netrc",
        "nis",
        "nntplib",
        "nt",
        "ntpath",
        "nturl2path",
        "numbers",
        "opcode",
        "operator",
        "optparse",
        "os",
        "ossaudiodev",
        "parser",
        "pathlib",
        "pdb",
        "pickle",
        "pickletools",
        "pipes",
        "pkgutil",
        "platform",
        "plistlib",
        "poplib",
        "posix",
        "posixpath",
        "pprint",
        "profile",
        "profiling",
        "pstats",
        "pty",
        "pwd",
        "py_compile",
        "pyclbr",
        "pydoc",
        "pydoc_data",
        "pyexpat",
        "queue",
        "quopri",
        "random",
        "re",
        "readline",
        "reprlib",
        "resource",
        "rlcompleter",
        "runpy",
        "sched",
        "secrets",
        "select",
        "selectors",
        "shelve",
        "shlex",
        "shutil",
        "signal",
        "site",
        "smtpd",
        "smtplib",
        "sndhdr",
        "socket",
        "socketserver",
        "spwd",
        "sqlite3",
        "sre_compile",
        "sre_constants",
        "sre_parse",
        "ssl",
        "stat",
        "statistics",
        "string",
        "stringprep",
        "struct",
        "subprocess",
        "sunau",
        "symbol",
        "symtable",
        "sys",
        "sysconfig",
        "syslog",
        "tabnanny",
        "tarfile",
        "telnetlib",
        "tempfile",
        "termios",
        "textwrap",
        "this",
        "threading",
        "time",
        "timeit",
        "tkinter",
        "token",
        "tokenize",
        "tomllib",
        "trace",
        "traceback",
        "tracemalloc",
        "tty",
        "turtle",
        "turtledemo",
        "types",
        "typing",
        "unicodedata",
        "unittest",
        "urllib",
        "uu",
        "uuid",
        "venv",
        "warnings",
        "wave",
        "weakref",
        "webbrowser",
        "winreg",
        "winsound",
        "wsgiref",
        "xdrlib",
        "xml",
        "xmlrpc",
        "xxlimited",
        "xxsubtype",
        "zipapp",
        "zipfile",
        "zipimport",
        "zlib",
        "zoneinfo",
    }
)

_STDLIB_LOWER: FrozenSet[str] = frozenset(n.lower() for n in STDLIB_NAMES)

# Shipped scripts that may open network connections, by file name.
NETWORK_ALLOWED: FrozenSet[str] = frozenset()
_NETWORK_MODULES = frozenset(
    {
        "urllib",
        "http",
        "socket",
        "ssl",
        "ftplib",
        "smtplib",
        "imaplib",
        "poplib",
        "telnetlib",
        "xmlrpc",
    }
)
# Modules of those packages that only parse, by full dotted name.
_NETWORK_FREE = frozenset({"urllib.parse"})


def _network_imports(path: Path) -> Set[str]:
    """The network modules a script imports (none when it does not parse)."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return set()
    names: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(
                alias.name.split(".")[0]
                for alias in node.names
                if alias.name not in _NETWORK_FREE
            )
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            if node.module not in _NETWORK_FREE:
                names.add(node.module.split(".")[0])
    return names & _NETWORK_MODULES


_MARKER_SEGMENTS = frozenset(
    {
        "test",
        "tests",
        "__tests__",
        "eval",
        "evals",
        "fixture",
        "fixtures",
        "mocks",
        "conftest.py",
    }
)


def _is_marker(name: str) -> bool:
    """Test-only marker: a segment name, `test_*`, `*_test.py`, `*.test.*`, `*.spec.*`."""
    name = name.lower()
    if (
        name in _MARKER_SEGMENTS
        or name.startswith("test_")
        or name.endswith("_test.py")
    ):
        return True
    return any(part in ("test", "spec") for part in name.split(".")[1:-1])


def _skills_in_manifest(root: Path) -> Set[str]:
    manifest = root / ".claude-plugin" / "plugin.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    listed = data.get("skills") if isinstance(data, dict) else None
    if not isinstance(listed, list):
        return set()
    return {PurePosixPath(item).name for item in listed if isinstance(item, str)}


def _dir_allowed(parts: Tuple[str, ...], skills: Set[str]) -> bool:
    if parts in ((".claude-plugin",), ("skills",), ("scripts",)):
        return True
    if len(parts) == 2 and parts[0] == "skills":
        return parts[1] in skills
    return (
        len(parts) == 3
        and parts[0] == "skills"
        and parts[1] in skills
        and parts[2] in ("references", "scripts")
    )


def _is_module_file(name: str) -> bool:
    return name.endswith(".py") and name != "__init__.py"


def _file_allowed(parts: Tuple[str, ...], skills: Set[str]) -> bool:
    if parts in ((".claude-plugin", "plugin.json"), (".mcp.json",)):
        return True
    if len(parts) == 2 and parts[0] == "scripts":
        return _is_module_file(parts[1])
    if len(parts) >= 3 and parts[0] == "skills" and parts[1] in skills:
        if parts[2:] == ("SKILL.md",):
            return True
        if len(parts) == 4 and parts[2] == "references":
            return parts[3].endswith(".md")
        if len(parts) == 4 and parts[2] == "scripts":
            return _is_module_file(parts[3])
    return False


def _tracked_files(root: Path) -> List[str]:
    """Paths under root that git tracks, relative to root. Empty outside a repo."""
    try:
        done = subprocess.run(
            ["git", "ls-files", "-z", "--", "."],
            cwd=root,
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return []
    return [p for p in done.stdout.decode("utf-8", "replace").split("\0") if p]


def _is_bytecode(rel: str) -> bool:
    return "__pycache__" in PurePosixPath(rel).parts or rel.endswith(".pyc")


def check_layout(root: Path) -> Dict[str, List[Dict[str, str]]]:
    """Check the plugin folder against the allowlist and the other layout rules."""
    root = Path(root)
    skills = _skills_in_manifest(root)
    findings: List[Dict[str, str]] = []
    python_files: Dict[str, List[str]] = {}

    def add(rule: str, rel: str, message: str) -> None:
        path = f"{root.name}/{rel}"
        findings.append({"rule": rule, "path": path, "message": message})

    def walk(directory: Path, prefix: Tuple[str, ...]) -> None:
        with os.scandir(directory) as scan:
            entries = sorted(scan, key=lambda e: e.name)
        for entry in entries:
            parts = prefix + (entry.name,)
            rel = "/".join(parts)
            if entry.is_symlink():
                add("symlink", rel, "symbolic links are not allowed in the plugin")
                continue
            is_dir = entry.is_dir(follow_symlinks=False)
            if is_dir and entry.name == "__pycache__":
                continue
            if not is_dir and entry.name.endswith(".pyc"):
                continue
            if _is_marker(entry.name):
                add("test-only-marker", rel, f"{entry.name} is a test-only name")
            if is_dir:
                if _dir_allowed(parts, skills):
                    walk(Path(entry.path), parts)
                else:
                    add(
                        "outside-definition",
                        rel,
                        "folder is outside the plugin definition",
                    )
                continue
            if not _file_allowed(parts, skills):
                add("outside-definition", rel, "file is outside the plugin definition")
            if entry.name.endswith(".py"):
                python_files.setdefault(entry.name.lower(), []).append(rel)
                stem = entry.name[:-3]
                if stem.lower() in _STDLIB_LOWER:
                    add("stdlib-name", rel, f"{stem} is a standard-library module name")
                network = _network_imports(Path(entry.path))
                if network and entry.name not in NETWORK_ALLOWED:
                    used = ", ".join(sorted(network))
                    add("network-import", rel, f"imports {used} without being allowed")

    walk(root, ())

    for paths in python_files.values():
        if len(paths) > 1:
            both = " and ".join(f"{root.name}/{p}" for p in paths)
            add("duplicate-name", paths[0], f"file name used twice: {both}")

    for rel in _tracked_files(root):
        if _is_bytecode(rel):
            add("bytecode", rel, "bytecode is tracked by git")

    return {"findings": findings}


def main(argv: Optional[List[str]] = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    result = check_layout(Path(args[0] if args else "plugin"))
    if result["findings"]:
        fail("findings", **result)
    ok(result)


if __name__ == "__main__":
    run(main)
