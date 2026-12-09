__version__ = "0.4.2"

import runpy
import sys
from contextvars import ContextVar
from pathlib import Path
from typing import Set

from xactflow import Importer, Library, link

from .design import BusInterfaceRef, Design, IPInstance, PortRef

# The library ArchiDescImporter.import_() is running a script with, see current_library().
_current_library: ContextVar[Library] = ContextVar("xactflow_archidesc_current_library")


def current_library() -> Library:
    """Return the Library the archidesc importer runs the current design script with.

    From the XactFlow CLI, that is the library read from --lib and --lib-file, so a script can
    look its IPs up in the IP-XACT files the caller gives (e.g. a build system's file list)
    instead of finding them itself:

        design = Design("example.org:soc:top:1.0", current_library())

    Raises RuntimeError when no script is being run by ArchiDescImporter.import_().
    """
    try:
        return _current_library.get()
    except LookupError:
        raise RuntimeError(
            "current_library() is only available in a design script run by the archidesc importer"
        ) from None


class ArchiDescImporter(Importer):
    """Runs a Python design description script and adds the ipxact.Design it describes, and the
    ipxact.Component containing it, to a Library, as targets.

    The script must define a module-level variable named `design`, holding a Design. It runs
    like `python script.py` would: its own folder is importable while it runs. It can build
    its own Library, or get the one it is imported into with current_library().

    Both are regenerated from the script on every run, so they replace a document with the same
    VLNV already in the library, e.g. the previous output scanned from a --lib folder.

    The design is then linked against the library and the component, and the findings of the
    link are added to the library's diagnostics, like those of the library itself. A design
    that does not link is not an exception: its errors are reported there, and the XactFlow
    CLI exports nothing when the library reports an error.

    import_() writes no file. The XactFlow CLI writes both documents to --output with the
    "component" and "design" exporters, named in default_exporters, unless --no-xml is given.
    """

    name = "archidesc"
    default_exporters = ("component", "design")

    def import_(self, source_path: Path, library: Library, **options: object) -> None:
        if options:
            raise ValueError(f"the archidesc importer takes no options, got: {', '.join(options)}")
        source_path = Path(source_path)
        if not source_path.is_file():
            raise ValueError(f"{source_path} is not a file")
        folder = str(source_path.parent)
        modules_before = set(sys.modules)
        sys.path.insert(0, folder)
        token = _current_library.set(library)
        try:
            namespace = runpy.run_path(str(source_path))
        finally:
            _current_library.reset(token)
            _forget_modules_from(source_path.parent, modules_before)
            if folder in sys.path:  # the script may have removed it itself
                sys.path.remove(folder)
        if "design" not in namespace:
            raise ValueError(f"{source_path} must define a module-level variable 'design'")
        design = namespace["design"]
        if not isinstance(design, Design):
            kind = type(design)
            raise ValueError(
                f"{source_path}: 'design' must be a xactflow_archidesc.Design, got {kind.__module__}.{kind.__qualname__}"
            )
        component, design_document = design.build_component(), design.build()
        for document in (component, design_document):
            library.add(document, source_path, replace=True, target=True)
        # The component built from the script is given to link(), so the top level resolves
        # against it rather than against a component the library would find, e.g. a stale one
        # read from --lib. link() runs again the single-doc checks add() ran, whose findings
        # are already in the diagnostics: they are not reported twice.
        for diagnostic in link(design_document, library, component=component).diagnostics:
            if diagnostic not in library.diagnostics:
                library.diagnostics.append(diagnostic)


def _forget_modules_from(folder: Path, modules_before: Set[str]) -> None:
    """Remove from sys.modules the modules the script imported from its own folder.

    Otherwise a later script in another folder importing a module of the same name would get
    this one. Only the modules found through the folder itself are removed: <name>.py next to
    the script, or a <name>/ package there. A package installed below the folder (in a .venv,
    for example) is left alone.
    """
    folder = folder.resolve()
    for name in set(sys.modules) - modules_before:
        file = getattr(sys.modules[name], "__file__", None)
        if file is None:
            continue
        top = name.partition(".")[0]
        path = Path(file).resolve()
        if path == folder / f"{top}.py" or path.is_relative_to(folder / top):
            del sys.modules[name]


__all__ = ["__version__", "ArchiDescImporter", "BusInterfaceRef", "Design", "IPInstance", "PortRef", "current_library"]
