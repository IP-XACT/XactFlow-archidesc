"""expose(): a top-level port copied from an instance port, and connected to it."""

from pathlib import Path

import ipxact
import pytest
from xactflow import Library, link

from xactflow_archidesc import Design

LIBRARY = Path(__file__).parent / "fixtures" / "library"


@pytest.fixture
def design(library):
    return Design("example.org:soc:top:1.0", library)


@pytest.fixture
def a(design):
    return design.add_ip("a", "example.org:ip:vectors:1.0", parameters={"W": 12})


def _vectors(port):
    vectors = port.wire.vectors if port.wire is not None else port.structured.vectors
    return [(v.left.value, v.right.value) for v in vectors]


def test_expose_an_output(design, a):
    top = design.expose(a.irq_o)

    assert top.instance is None and top.name == "irq_o"
    [port] = design.build_component().model.ports
    assert (port.name, port.wire.direction, _vectors(port)) == ("irq_o", ipxact.Direction.OUT, [("3", "0")])
    [connection] = design.build().ad_hoc_connections
    assert connection.name == "a_irq_o_to_irq_o"
    assert [(r.component_instance_ref, r.port_ref) for r in connection.internal_port_references] == [("a", "irq_o")]
    assert [r.port_ref for r in connection.external_port_references] == ["irq_o"]


def test_expose_an_input_under_another_name(design, a):
    design.expose(a.irq_i, name="irq_pins_i")

    [port] = design.build_component().model.ports
    assert (port.name, port.wire.direction) == ("irq_pins_i", ipxact.Direction.IN)
    [connection] = design.build().ad_hoc_connections
    assert connection.name == "irq_pins_i_to_a_irq_i"


def test_widths_are_worked_out_with_the_instance_parameter_values(design, a):
    design.expose(a.wide_o)

    assert _vectors(design.build_component().model.ports[0]) == [("11", "0")]
    assert _vectors(a.wide_o.port) == [("W-1", "0")]


def test_expose_a_struct_port(design, a):
    design.expose(a.pads_o)

    [port] = design.build_component().model.ports
    assert port.wire is None
    assert port.structured == a.pads_o.port.structured
    assert port.structured.struct_port_type_defs[0].type_name == "pad_pkg::pad_t[7:0]"
    assert [p.name for p in port.structured.sub_ports] == ["pe", "ds"]


def test_an_exposed_input_counts_as_driven(design, a):
    b = design.add_ip("b", "example.org:ip:vectors:1.0")
    design.expose(a.irq_i)

    with pytest.raises(ValueError, match=r"a\.irq_i \(in\) is already driven by irq_i_to_a_irq_i"):
        design.connect(b.irq_o, a.irq_i)


@pytest.mark.parametrize(
    "port, error, message",
    [
        (lambda d, a: a.irq_o[1:0], ValueError, "expose a whole port, not some of its bits"),
        (lambda d, a: d.add_port("out", "top_o"), ValueError, "the port is already a top-level one"),
        (lambda d, a: d.add_ip("bridge", "example.org:ip:bridge:1.0").tlm_req, ValueError, "only a wire or structured port"),
        (lambda d, a: d.add_ip("debug", "example.org:ip:debug_module:1.0").sense_phantom, ValueError, "phantom"),
        (lambda d, a: "a.irq_o", TypeError, r"expose\(\): port"),
    ],
)
def test_invalid_expose_raises(design, a, port, error, message):
    with pytest.raises(error, match=message):
        design.expose(port(design, a))


def test_a_name_already_taken_raises_and_adds_nothing(design, a):
    design.add_port("in", "irq_o")

    with pytest.raises(ValueError, match="top-level port 'irq_o' already exists, added by add_port"):
        design.expose(a.irq_o)
    with pytest.raises(ValueError, match="name"):
        design.expose(a.irq_o, name="1irq")
    assert [p.name for p in design.build_component().model.ports] == ["irq_o"]


def test_a_failed_connection_adds_no_port(design, a):
    b = design.add_ip("b", "example.org:ip:vectors:1.0")
    design.connect(b.irq_o, a.irq_i)

    with pytest.raises(ValueError, match="is already driven"):
        design.expose(a.irq_i, name="irq_pins_i")
    assert design.build_component().model.ports == []
    design.expose(a.irq_o, name="irq_pins_o")


def test_a_design_with_exposed_ports_links():
    library = Library.scan(LIBRARY)
    design = Design("example.org:soc:top:1.0", library)
    a = design.add_ip("a", "example.org:ip:vectors:1.0", parameters={"W": 12})
    for port in (a.irq_i, a.irq_o, a.wide_o, a.pads_o):
        design.expose(port)
    library.add(design.build_component())
    library.add(design.build())

    assert link(design.build(), library).diagnostics == []
