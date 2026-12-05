"""The core must run unchanged on every OS: no OS, hardware, GUI or web library in it."""
import ast
from pathlib import Path

CORE = Path(__file__).resolve().parent.parent / "cyanmanager" / "core"
FORBIDDEN = {
    "ctypes", "winreg", "win32api", "win32gui", "win32process", "win32con", "pywintypes", "pythoncom",
    "wmi", "comtypes", "pycaw", "pywinctl", "dbus_next", "dbus_fast", "jeepney", "subprocess", "psutil",
    "PySide6", "PyQt5", "PyQt6", "fastapi", "uvicorn", "keyboard", "mouse", "sounddevice", "screeninfo",
    "cyanmanager.platform", "cyanmanager.api", "cyanmanager.services", "cyanmanager.build",
    "ntpath", "posixpath", "winreg",
}


def imports(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module


def test_core_imports_nothing_os_specific():
    bad = []
    for path in CORE.rglob("*.py"):
        for name in imports(path):
            if any(name == f or name.startswith(f + ".") for f in FORBIDDEN):
                bad.append(f"{path.name}: {name}")
    assert not bad, "OS-specific imports in core/: " + ", ".join(bad)


OS_WORDS = {"linux", "win32", "darwin", "kde", "kwin", ".exe", "python3", "flatpak"}   # "windows": also a window list


def test_core_has_no_os_in_its_code():
    """The OS is only named in docstrings and comments: never a literal the code acts on."""
    bad = []
    for path in CORE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = {id(n.body[0].value) for n in ast.walk(tree)
                if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
                if any(w in node.value.casefold() for w in OS_WORDS):
                    bad.append(f"{path.name}:{node.lineno}: {node.value!r}")
    assert not bad, "OS named in core/: " + ", ".join(bad)


SERVICES = CORE.parent / "services"


def test_services_import_no_platform_and_no_os_library():
    """A service is logic: what it needs from the OS comes as its backend (port.py)."""
    allowed = {"fastapi", "uvicorn"}    # a service's web API (the API server runs its own)
    bad = []
    for path in SERVICES.rglob("*.py"):
        for name in imports(path):
            if any(name == f or name.startswith(f + ".") for f in FORBIDDEN - allowed - {"cyanmanager.services"}):
                bad.append(f"{path.relative_to(SERVICES)}: {name}")
    assert not bad, "OS-specific imports in services/: " + ", ".join(bad)


PACKAGE = CORE.parent
OUTSIDE_PLATFORM = [p for p in PACKAGE.rglob("*.py") if "platform" not in p.relative_to(PACKAGE).parts]
OS_FILES = {".sh", ".ps1", ".bat", ".cmd", ".exe", ".dll", ".so", ".desktop", ".reg", ".service"}


def _literals(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node


def test_nothing_outside_platform_names_an_os():
    """The services, the API, the command line: the OS is named only in docstrings and comments
    (the platform's name, for a choice of backend, is the one word allowed)."""
    words = OS_WORDS | {"pactl", "pipewire", "kscreen", "ddcutil", "powershell", "winreg", "wayland", "xcb",
                        "appdata", "programfiles", "registry", "hkcu", "plasma"}
    allowed = {"force a backend (fake, linux_kde, windows)"}
    bad = [f"{p.relative_to(PACKAGE)}:{n.lineno}: {n.value!r}" for p in OUTSIDE_PLATFORM for n in _literals(p)
           if n.value not in allowed and any(w in n.value.casefold() for w in words)]
    assert not bad, "OS named outside platform/: " + ", ".join(bad)


def test_no_os_specific_file_outside_platform():
    """Install scripts, programs, OS configuration: each in its platform's folder."""
    bad = [str(p.relative_to(PACKAGE)) for p in PACKAGE.rglob("*") if p.is_file()
           and p.suffix.lower() in OS_FILES and "platform" not in p.relative_to(PACKAGE).parts]
    assert not bad, "OS-specific files outside platform/: " + ", ".join(bad)


def test_both_platforms_give_the_same_backends():
    """Whatever a service finds on one OS it finds on the other."""
    import re
    def keys(path):
        s = path.read_text(encoding="utf-8")
        block = s[s.index("backends = {"):]
        return set(re.findall(r"^\s+([A-Z_]+):", block[:block.index("}")], re.M))
    linux = keys(PACKAGE / "platform" / "linux_kde" / "__init__.py")
    windows = keys(PACKAGE / "platform" / "windows" / "__init__.py")
    assert linux == windows, f"only on Linux: {linux - windows}, only on Windows: {windows - linux}"
