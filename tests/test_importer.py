import dataclasses
import sys
from pathlib import Path
from typing import Optional

import ipxact
import pytest
from xactflow import SCR, Diagnostic, Library, Severity, discover_importers

from xactflow_archidesc import ArchiDescImporter, current_library

LIBRARY = Path(__file__).parent / "fixtures" / "library"

SCRIPT = f"""
from xactflow import Library
from xactflow_archidesc import Design

library = Library.scan({str(LIBRARY)!r})
design = Design("example.org:soc:top:1.0", library)
cpu = design.add_ip("cpu", "example.org:ip:cpu:1.0")
ic = design.add_ip("ic", "example.org:ip:interconnect:1.0")
debug = design.add_ip("debug", "example.org:ip:debug_module:1.0")
design.connect_bus(cpu, ic)
design.connect(debug.debug_req_o, cpu.debug_req_i)
"""

# SCRIPT looking its IPs up in the library it is imported into, instead of scanning its own.
CURRENT_LIBRARY_SCRIPT = SCRIPT.replace(
    "from xactflow_archidesc import Design", "from xactflow_archidesc import Design, current_library"
).replace(f"Library.scan({str(LIBRARY)!r})", "current_library()")

# Two ports that both require: Design.connect does not compare transactional ports, link() does.
BROKEN_SCRIPT = f"""
from xactflow import Library
from xactflow_archidesc import Design

design = Design("example.org:soc:top:1.0", Library.scan({str(LIBRARY)!r}))
a = design.add_ip("a", "example.org:ip:bridge:1.0")
b = design.add_ip("b", "example.org:ip:bridge:1.0")
design.connect(a.tlm_req, b.tlm_req)
"""


def _import(script: Path, library: Optional[Library] = None) -> ipxact.Design:
    """Run the importer on the script and return the design it added to the library, checking
    that the component containing it was added too."""
    library = Library() if library is None else library
    ArchiDescImporter().import_(script, library)
    component, design = library.targets()
    assert isinstance(component, ipxact.Component) and component.model.views[0].design_instantiation_ref
    return design


def test_importer_is_registered():
    assert discover_importers()["archidesc"] is ArchiDescImporter


def test_import_runs_the_script_and_adds_the_built_documents_as_targets(tmp_path):
    script = tmp_path / "top.py"
    script.write_text(SCRIPT)

    design = _import(script)

    assert isinstance(design, ipxact.Design)
    assert design.vlnv == ipxact.VLNV("example.org", "soc", "top.design", "1.0")
    assert [i.instance_name for i in design.component_instances] == ["cpu", "ic", "debug"]
    assert [i.name for i in design.interconnections] == ["cpu_to_ic"]
    assert [c.name for c in design.ad_hoc_connections] == ["debug_debug_req_o_to_cpu_debug_req_i"]


def test_import_records_the_script_as_the_source_of_both_documents(tmp_path):
    script = tmp_path / "top.py"
    script.write_text(SCRIPT)
    library = Library()

    _import(script, library)

    assert [entry.path for entry in library.entries.values()] == [script, script]


def test_import_leaves_the_documents_already_in_the_library_as_they_are(tmp_path):
    script = tmp_path / "top.py"
    script.write_text(SCRIPT)
    library = Library.scan(LIBRARY)
    looked_up = list(library.documents())

    _import(script, library)

    assert list(library.documents()) == looked_up + list(library.targets())
    assert library.diagnostics == []


def test_import_replaces_the_previous_output_of_the_script(tmp_path):
    script = tmp_path / "top.py"
    script.write_text(SCRIPT)
    library = Library.scan(LIBRARY)
    looked_up = list(library.documents())
    for kind, name in ((ipxact.Component, "top.component"), (ipxact.Design, "top.design")):
        library.add(kind(vlnv=ipxact.VLNV("example.org", "soc", name, "1.0")), tmp_path / f"{name}.xml")

    design = _import(script, library)

    assert design.component_instances
    assert list(library.documents()) == looked_up + list(library.targets())
    assert library.diagnostics == []


def test_import_reports_a_finding_of_both_add_and_link_once(tmp_path, monkeypatch):
    # Library.add and link() both run the single-doc checks on the design.
    finding = Diagnostic("a single-doc finding", Severity.WARNING, "example.org:soc:top.design:1.0")
    checks = SCR.run_single_doc_checks
    monkeypatch.setattr(
        SCR,
        "run_single_doc_checks",
        lambda document: checks(document) + ([finding] if isinstance(document, ipxact.Design) else []),
    )
    script = tmp_path / "top.py"
    script.write_text(SCRIPT)
    library = Library.scan(LIBRARY)

    _import(script, library)

    assert library.diagnostics == [finding]


def test_import_links_the_design_with_the_component_built_from_the_script(tmp_path):
    # Another component of the library instantiating the same design, e.g. an older output of
    # the script under another name, without the top-level port added since: the library alone
    # could not tell which one contains the design.
    script = tmp_path / "top.py"
    script.write_text(SCRIPT)
    library = Library.scan(LIBRARY)
    _import(script, library)
    [component] = library.targets(ipxact.Component)
    stale = dataclasses.replace(component, vlnv=ipxact.VLNV("example.org", "soc", "old_top.component", "1.0"))
    library.add(stale, tmp_path / "old_top.component.xml")
    script.write_text(SCRIPT + 'design.add_port("inout", "jtag_io", connect=debug.jtag_io)\n')

    _import(script, library)

    assert library.diagnostics == []


def test_import_reports_the_errors_of_the_link_without_raising(tmp_path):
    script = tmp_path / "top.py"
    script.write_text(BROKEN_SCRIPT)
    library = Library.scan(LIBRARY)

    _import(script, library)

    [error] = library.diagnostics
    assert error.severity is Severity.ERROR
    assert error.rule_id == "SCR 6.22"
    assert "both have initiative requires" in error.message


@pytest.mark.parametrize(
    "ending, message",
    [
        ("del design", "must define a module-level variable 'design'"),
        ("design = design.build()", "'design' must be a xactflow_archidesc.Design, got ipxact.schema.design.Design"),
    ],
)
def test_import_rejects_a_script_without_a_design(tmp_path, ending, message):
    script = tmp_path / "top.py"
    script.write_text(SCRIPT + ending + "\n")

    with pytest.raises(ValueError, match=message):
        _import(script)


def test_script_looks_its_ips_up_in_the_library_it_is_imported_into(tmp_path):
    script = tmp_path / "top.py"
    script.write_text(CURRENT_LIBRARY_SCRIPT)
    library = Library.scan(LIBRARY)
    looked_up = list(library.documents())

    design = _import(script, library)

    assert [i.instance_name for i in design.component_instances] == ["cpu", "ic", "debug"]
    assert list(library.documents()) == looked_up + list(library.targets())
    assert library.diagnostics == []


def test_script_does_not_find_its_ips_in_an_empty_library_it_is_imported_into(tmp_path):
    script = tmp_path / "top.py"
    script.write_text(CURRENT_LIBRARY_SCRIPT)

    with pytest.raises(ValueError, match="no document with VLNV example.org:ip:cpu:1.0 in the library"):
        _import(script)


def test_current_library_outside_a_script_raises():
    with pytest.raises(RuntimeError, match="only available in a design script run by the archidesc importer"):
        current_library()


def test_current_library_is_unset_once_the_script_has_run_even_if_it_raised(tmp_path):
    script = tmp_path / "top.py"
    script.write_text(CURRENT_LIBRARY_SCRIPT + "raise RuntimeError('boom')\n")

    with pytest.raises(RuntimeError, match="boom"):
        ArchiDescImporter().import_(script, Library.scan(LIBRARY))
    with pytest.raises(RuntimeError, match="only available in a design script"):
        current_library()


def test_script_can_import_a_module_next_to_it(tmp_path):
    (tmp_path / "helpers.py").write_text("TOP = 'example.org:soc:top:1.0'\n")
    script = tmp_path / "top.py"
    script.write_text("from helpers import TOP\n" + SCRIPT.replace('"example.org:soc:top:1.0"', "TOP"))

    assert _import(script).vlnv.name == "top.design"


def test_scripts_in_two_folders_each_get_their_own_helper_module(tmp_path):
    scripts = []
    for name in ("soc_a", "soc_b"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "helpers.py").write_text(f"TOP = 'example.org:soc:{name}:1.0'\n")
        scripts.append(folder / "top.py")
        scripts[-1].write_text("from helpers import TOP\n" + SCRIPT.replace('"example.org:soc:top:1.0"', "TOP"))

    assert [_import(script).vlnv.name for script in scripts] == ["soc_a.design", "soc_b.design"]


def test_a_package_installed_below_the_script_folder_stays_imported(tmp_path, monkeypatch):
    # A .venv next to the script: its packages are found through sys.path, not the script folder.
    site = tmp_path / ".venv" / "site"
    (site / "archidesc_test_pkg" / "sub").mkdir(parents=True)
    (site / "archidesc_test_pkg" / "__init__.py").write_text("")
    (site / "archidesc_test_pkg" / "sub" / "__init__.py").write_text("")
    monkeypatch.syspath_prepend(str(site))
    for name in ("archidesc_test_pkg", "archidesc_test_pkg.sub"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    script = tmp_path / "top.py"
    script.write_text("import archidesc_test_pkg.sub\n" + SCRIPT)

    _import(script)

    assert "archidesc_test_pkg.sub" in sys.modules


def test_the_script_error_is_raised_even_if_the_script_left_sys_path(tmp_path):
    script = tmp_path / "top.py"
    script.write_text("import os, sys\nsys.path.remove(os.path.dirname(__file__))\nraise RuntimeError('boom')\n")

    with pytest.raises(RuntimeError, match="boom"):
        ArchiDescImporter().import_(script, Library())


def test_import_rejects_a_path_that_is_not_a_file(tmp_path):
    with pytest.raises(ValueError, match="is not a file"):
        ArchiDescImporter().import_(tmp_path, Library())


def test_import_rejects_options(tmp_path):
    script = tmp_path / "top.py"
    script.write_text(SCRIPT)

    with pytest.raises(ValueError, match="takes no options, got: verbose"):
        ArchiDescImporter().import_(script, Library(), verbose="1")
