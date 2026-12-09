"""The full flow on the worked example: run the script through the importer into a library,
link the result against it, export the design and the component containing it to IP-XACT files,
and read them back. Then the same through the xactflow CLI."""

from dataclasses import fields, is_dataclass
from pathlib import Path
from xml.etree.ElementTree import canonicalize

import ipxact
import pytest
from xactflow import Library, link
from xactflow.cli import main
from xactflow_component import ComponentExporter
from xactflow_design import DesignExporter

from xactflow_archidesc import ArchiDescImporter

SCRIPT = Path(__file__).parent / "fixtures" / "soc.py"
OUTPUTS = ["example.org_soc_example.component_0.1.xml", "example.org_soc_example.design_0.1.xml"]


def _canonical(value):
    """The value as plain lists and dicts, with every vendor extension in canonical form.

    Reading a file back adds the namespaces in scope to each vendor extension string, which
    does not change what it says.
    """
    if is_dataclass(value):
        return {
            f.name: [canonicalize(e) for e in value.vendor_extensions]
            if f.name == "vendor_extensions"
            else _canonical(getattr(value, f.name))
            for f in fields(value)
        }
    if isinstance(value, list):
        return [_canonical(item) for item in value]
    if isinstance(value, dict):
        return {key: _canonical(item) for key, item in value.items()}
    return value


def test_worked_example_imports_links_exports_and_reads_back(tmp_path):
    library = Library.scan(SCRIPT.parent / "library")
    ArchiDescImporter().import_(SCRIPT, library)
    [component, design] = library.targets()

    assert [i.instance_name for i in design.component_instances] == ["cpu", "uart", "timer", "debug", "bus"]
    assert [i.name for i in design.interconnections] == ["cpu_to_bus", "bus_to_uart", "bus_to_timer"]
    assert [c.name for c in design.ad_hoc_connections] == [
        "debug_debug_req_o_to_cpu_debug_req_i",
        "cpu_debug_resp_o_to_debug_debug_resp_i",
        "jtag_io_to_debug_jtag_io",
        "irq_o_to_uart_irq_o",
    ]
    assert [port.name for port in component.model.ports] == ["jtag_io", "irq_o"]

    linked = link(design, library)
    assert linked.diagnostics == []
    assert linked.component is component
    assert len(linked.instances) == 5
    assert len(linked.interconnections) == 3
    assert len(linked.ad_hoc_external_ports) == 2

    DesignExporter().export(library, tmp_path)
    ComponentExporter().export(library, tmp_path)
    for document in (design, component):
        path = tmp_path / f"example.org_soc_{document.vlnv.name}_0.1.xml"
        assert _canonical(ipxact.parse_file(path)) == _canonical(document)


@pytest.mark.parametrize("extra, written", [([], OUTPUTS), (["--no-xml"], [])])
def test_cli_writes_the_component_and_the_design_unless_no_xml(tmp_path, extra, written):
    argv = ["archidesc", str(SCRIPT), "--lib", str(SCRIPT.parent / "library"), "--output", str(tmp_path)]

    assert main(argv + extra) == 0
    assert sorted(path.name for path in tmp_path.iterdir()) == written


def test_cli_gives_the_script_the_library_of_lib_file(tmp_path):
    # A build system passes its own file list, the script only names the IPs it uses.
    script = tmp_path / "soc.py"
    script.write_text(
        SCRIPT.read_text()
        .replace("from xactflow_archidesc import Design", "from xactflow_archidesc import Design, current_library")
        .replace('Library.scan(Path(__file__).parent / "library")', "current_library()")
    )
    lib_files = [str(path) for path in sorted((SCRIPT.parent / "library").glob("*.xml"))]
    output = tmp_path / "out"
    argv = ["archidesc", str(script), "--output", str(output), "--lib-file", *lib_files]

    assert main(argv) == 0
    assert sorted(path.name for path in output.iterdir()) == OUTPUTS


def test_cli_writes_nothing_when_the_design_does_not_link(tmp_path, capsys):
    # Two ports that both require: Design.connect does not compare transactional ports, link() does.
    script = tmp_path / "top.py"
    script.write_text(
        "from xactflow import Library\n"
        "from xactflow_archidesc import Design\n"
        f"design = Design('example.org:soc:top:1.0', Library.scan({str(SCRIPT.parent / 'library')!r}))\n"
        "a = design.add_ip('a', 'example.org:ip:bridge:1.0')\n"
        "b = design.add_ip('b', 'example.org:ip:bridge:1.0')\n"
        "design.connect(a.tlm_req, b.tlm_req)\n"
    )
    output = tmp_path / "out"
    argv = ["archidesc", str(script), "--lib", str(SCRIPT.parent / "library"), "--output", str(output)]

    assert main(argv) == 1
    assert list(output.glob("*")) == []
    printed = capsys.readouterr()
    assert "[SCR 6.22]" in printed.out + printed.err
    assert "not exporting" in printed.err
