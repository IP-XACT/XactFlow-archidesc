import ipxact
import pytest
from xactflow_design import DesignExporter

from xactflow import Library
from xactflow_archidesc import Design

_E = ipxact.Expression


@pytest.fixture
def design(library):
    return Design("example.org:soc:top:1.0", library)


@pytest.fixture
def a(design):
    return design.add_ip("a", "example.org:ip:vectors:1.0")


@pytest.fixture
def b(design):
    return design.add_ip("b", "example.org:ip:vectors:1.0")


def _selected(left, right):
    return ipxact.PartSelect(range=ipxact.Range(left=_E(left), right=_E(right)))


def _connection(design, name):
    return next(c for c in design.build().ad_hoc_connections if c.name == name)


def test_connect_selected_bits(design, a, b):
    design.connect(a.irq_o[3:0], b.irq_i[7:4])

    [connection] = design.build().ad_hoc_connections
    assert connection.name == "a_irq_o_3_0_to_b_irq_i_7_4"
    assert connection.internal_port_references == [
        ipxact.InternalPortReference(component_instance_ref="a", port_ref="irq_o", part_select=_selected("3", "0")),
        ipxact.InternalPortReference(component_instance_ref="b", port_ref="irq_i", part_select=_selected("7", "4")),
    ]


def test_a_single_bit_and_a_whole_port(design, a, b):
    design.connect(a.scalar_o, b.irq_i[5])

    [connection] = design.build().ad_hoc_connections
    assert connection.name == "a_scalar_o_to_b_irq_i_5"
    assert [r.part_select for r in connection.internal_port_references] == [None, _selected("5", "5")]


def test_expression_bounds_are_kept_as_written_and_left_out_of_the_name(design, a, b):
    design.connect(a.wide_o["W-1":0], b.wide_i["W - 1":"0"])

    [connection] = design.build().ad_hoc_connections
    assert connection.name == "a_wide_o_to_b_wide_i"
    assert [r.part_select for r in connection.internal_port_references] == [
        _selected("W-1", "0"),
        _selected("W - 1", "0"),
    ]


def test_bits_of_a_top_level_port(design, a):
    hash_o = design.add_port("out", "hash_o", 16)
    design.connect(a.data_o[7:0], hash_o[15:8])

    [connection] = design.build().ad_hoc_connections
    assert connection.external_port_references == [
        ipxact.ExternalPortReference(port_ref="hash_o", part_select=_selected("15", "8"))
    ]


def test_each_bit_of_an_input_can_have_its_own_driver(design, a, b):
    for bit in range(4):
        design.connect(a.irq_o[bit], b.irq_i[bit])
    design.connect(a.data_o[3:0], b.irq_i[7:4])

    assert len(design.build().ad_hoc_connections) == 5


@pytest.mark.parametrize(
    "first, second",
    [
        ((3, 0), (4, 2)),  # overlapping ranges
        ((3, 0), (3, 3)),
        (None, (1, 1)),  # the whole port first
        ((1, 1), None),  # the whole port second
    ],
)
def test_bits_already_driven_are_refused(design, a, b, first, second):
    def bits(port, select):
        return port if select is None else port[select[0] : select[1]]

    design.connect(bits(a.irq_o, (3, 0)), bits(b.irq_i, first), name="first")

    with pytest.raises(ValueError, match=r"b\.irq_i.* \(in\) is already driven by first"):
        design.connect(bits(a.irq_o, (3, 0)), bits(b.irq_i, second))


def test_expression_selections_conflict_only_when_written_the_same(design, a, b):
    design.connect(a.wide_o["W-1":0], b.wide_i["W-1":0])

    with pytest.raises(ValueError, match="is already driven"):
        design.connect(a.data_o["W-1":0], b.wide_i["W-1":0])
    design.connect(a.irq_o[0], b.wide_i[0])  # not comparable with W-1:0, so accepted


@pytest.mark.parametrize(
    "select, error, message",
    [
        (lambda p: p.irq_i[8], ValueError, r"a\.irq_i\[8\]: the port is \[7:0\]"),
        (lambda p: p.irq_i[0:3], ValueError, r"the bounds go the other way: \[3:0\]"),
        (lambda p: p.low_first_i[7:0], ValueError, r"the bounds go the other way: \[0:7\]"),
        (lambda p: p.scalar_i[0], ValueError, "is a single bit: connect it whole"),
        (lambda p: p.multi_i[1], ValueError, "has more than one vector"),
        (lambda p: p.irq_i[3:0][1], TypeError, "bits are already selected"),
        (lambda p: p.irq_i[3:0:1], TypeError, r"select bits as \[left:right\] or \[bit\]"),
        (lambda p: p.irq_i[:0], TypeError, r"select bits as \[left:right\] or \[bit\]"),
        (lambda p: p.irq_i[-1], ValueError, "a bit must not be negative"),
        (lambda p: p.irq_i[True], TypeError, "a bit must be an int or an expression string"),
        (lambda p: p.irq_i[" "], ValueError, "a bit must not be an empty expression"),
    ],
)
def test_invalid_selection_raises(a, select, error, message):
    with pytest.raises(error, match=message):
        select(a)


def test_only_a_wire_port_bits_can_be_selected(design):
    bridge = design.add_ip("bridge", "example.org:ip:bridge:1.0")

    with pytest.raises(ValueError, match="only a wire port's bits can be selected"):
        bridge.tlm_req[0]


def test_low_first_port_is_selected_the_same_way_round(design, a, b):
    design.connect(a.irq_o[3:0], b.low_first_i[0:3])

    [connection] = design.build().ad_hoc_connections
    assert connection.internal_port_references[1].part_select == _selected("0", "3")


def test_connection_name(design, a, b):
    design.connect(a.irq_o[0], b.irq_i[0], name="irq0")

    assert design.build().ad_hoc_connections[0].name == "irq0"
    with pytest.raises(ValueError, match="a connection is already named 'irq0'"):
        design.connect(a.irq_o[1], b.irq_i[1], name="irq0")
    with pytest.raises(ValueError, match="name"):
        design.connect(a.irq_o[1], b.irq_i[1], name="1irq")


def test_an_automatic_name_does_not_take_a_given_one(design, a, b):
    design.connect(a.irq_o[0], b.irq_i[0], name="a_irq_o_1_to_b_irq_i_1")
    design.connect(a.irq_o[1], b.irq_i[1])

    assert [c.name for c in design.build().ad_hoc_connections] == ["a_irq_o_1_to_b_irq_i_1", "a_irq_o_1_to_b_irq_i_1_2"]


def test_tie(design, a):
    design.tie(a.irq_i[0], 0, name="irq_tied_low")
    design.tie(a.irq_i[7:1], "7'b1010101")

    assert design.build().ad_hoc_connections == [
        ipxact.AdHocConnection(
            name="irq_tied_low",
            tied_value=_E("0"),
            internal_port_references=[
                ipxact.InternalPortReference(component_instance_ref="a", port_ref="irq_i", part_select=_selected("0", "0"))
            ],
        ),
        ipxact.AdHocConnection(
            name="a_irq_i_7_1_tied",
            tied_value=_E("7'b1010101"),
            internal_port_references=[
                ipxact.InternalPortReference(component_instance_ref="a", port_ref="irq_i", part_select=_selected("7", "1"))
            ],
        ),
    ]


def test_tie_a_top_level_output_and_an_inout(design, a):
    design.tie(design.add_port("out", "unused_o", 4), 0)
    design.tie(a.bus_io, "4'hf")

    tied = design.build().ad_hoc_connections
    assert tied[0].external_port_references == [ipxact.ExternalPortReference(port_ref="unused_o")]
    assert tied[1].internal_port_references[0].port_ref == "bus_io"


@pytest.mark.parametrize(
    "port, value, error, message",
    [
        (lambda d, a: a.irq_o, 0, ValueError, "only a port the design drives can be tied"),
        (lambda d, a: d.add_port("in", "x_i"), 0, ValueError, "only a port the design drives can be tied"),
        (lambda d, a: a.irq_i, True, TypeError, "the value must be an int or an expression string"),
        (lambda d, a: a.irq_i, 1.5, TypeError, "the value must be an int or an expression string"),
        (lambda d, a: a.irq_i, " ", ValueError, "must not be empty"),
        (lambda d, a: "a.irq_i", 0, TypeError, "tie\\(\\): port"),
    ],
)
def test_invalid_tie_raises(design, a, port, value, error, message):
    with pytest.raises(error, match=message):
        design.tie(port(design, a), value)


def test_tied_bits_cannot_be_driven_again(design, a, b):
    design.tie(b.irq_i[0], 0, name="tied")

    with pytest.raises(ValueError, match=r"b\.irq_i\[0\] \(in\) is already driven by tied"):
        design.connect(a.irq_o[0], b.irq_i[0])
    with pytest.raises(ValueError, match="is already driven by tied"):
        design.tie(b.irq_i[3:0], 1)
    design.connect(a.irq_o[1], b.irq_i[1])


def test_selections_and_ties_export_as_valid_ip_xact(tmp_path, design, a, b):
    hash_o = design.add_port("out", "hash_o", 16)
    design.connect(a.data_o[7:0], hash_o[15:8], name="hash")
    design.connect(a.irq_o[2:0], b.irq_i[7:5])
    design.tie(b.irq_i[4:0], "5'b0", name="low_bits")
    library = Library()
    library.add(design.build(), target=True)
    DesignExporter().export(library, tmp_path)

    (written,) = tmp_path.glob("*.xml")
    assert ipxact.validate(written) == []
