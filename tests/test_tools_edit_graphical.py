"""Tests for FBD/SFC support in the write tools."""

import pytest
from py_l5x import load

from l5x_mcp.registry import DEFAULT_OUTPUT_DIR, L5XError
from l5x_mcp.specs import from_py_spec
from l5x_mcp.tools.components import (
    create_program_file,
    create_routine_file,
    export_component,
)
from l5x_mcp.tools.definitions import get_spec, replace_aoi, replace_program
from l5x_mcp.tools.edit_logic import add_routine, set_routine_content

GFX = "graphical_example.L5X"
OUT = DEFAULT_OUTPUT_DIR + "/"

FBD_ROUTINES = [("ProcessSimulation", "MainFBD"), ("TankLevel", "MainRoutine")]
SFC_ROUTINES = [
    ("Recipe_Ops", "Recipe_Sweet_Cream_Op"),
    ("SFC_GearChange", "SimpleMotion"),
]


def _read(editable, rel):
    return load(str(editable.root / rel))


def _content(editable, program, name):
    spec = get_spec(editable, "routine", name, program=program, path=GFX)["spec"]
    return spec["content"]


class TestRoundTrip:
    @pytest.mark.parametrize(("program", "name"), FBD_ROUTINES + SFC_ROUTINES)
    def test_routine_spec_has_content(self, editable, program, name):
        spec = get_spec(editable, "routine", name, program=program, path=GFX)["spec"]
        assert spec["type"] in ("FBD", "SFC")
        assert spec["content"].startswith(f"<{spec['type']}Content")
        assert "rungs" not in spec
        assert "lines" not in spec

    @pytest.mark.parametrize(
        "program", ["ProcessSimulation", "Recipe_Ops", "SFC_GearChange", "TankLevel"]
    )
    def test_replace_program_unchanged(self, editable, program):
        spec = get_spec(editable, "program", program, path=GFX, max_chars=100000)[
            "spec"
        ]
        result = replace_program(editable, spec, output_path="p.L5X", path=GFX)
        before = load(str(editable.root / GFX)).programs[program]
        after = _read(editable, result["file"]).programs[program]
        assert list(before.routines) == list(after.routines)
        for name in before.routines:
            assert (
                before.routines[name].to_spec().content
                == after.routines[name].to_spec().content
            )
            assert before.routines[name].as_text() == after.routines[name].as_text()

    @pytest.mark.parametrize("aoi", ["LoopSimulation", "TankLevelSimulation"])
    def test_replace_aoi_unchanged(self, editable, aoi):
        spec = get_spec(editable, "aoi", aoi, path=GFX, max_chars=100000)["spec"]
        result = replace_aoi(editable, spec, output_path="a.L5X", path=GFX)
        before = load(str(editable.root / GFX)).aois[aoi].routines["Logic"]
        after = _read(editable, result["file"]).aois[aoi].routines["Logic"]
        assert before.type_ == "FBD"
        assert before.to_spec().content == after.to_spec().content

    def test_sfc_in_aoi_rejected(self, editable):
        spec = get_spec(editable, "aoi", "LoopSimulation", path=GFX, max_chars=100000)[
            "spec"
        ]
        sfc = get_spec(
            editable, "routine", "SimpleMotion", program="SFC_GearChange", path=GFX
        )["spec"]
        spec["routines"] = [{**sfc, "name": "Logic"}]
        with pytest.raises(L5XError, match="SFC"):
            replace_aoi(editable, spec, output_path="a.L5X", path=GFX)

    def test_py_spec_round_trip(self, editable):
        project = load(str(editable.root / GFX))
        spec = project.programs["SFC_GearChange"].routines["SimpleMotion"].to_spec()
        assert from_py_spec(spec)["content"] == spec.content


class TestAddRoutine:
    def test_add_fbd(self, editable):
        content = _content(editable, "TankLevel", "MainRoutine")
        result = add_routine(
            editable,
            "TankLevel",
            "CopyFbd",
            type="FBD",
            content=content,
            description="copy",
            output_path="o.L5X",
            path=GFX,
        )
        assert result["type"] == "FBD"
        assert result["sheet_count"] >= 1
        prog = _read(editable, result["file"]).programs["TankLevel"]
        new = prog.routines["CopyFbd"]
        assert new.type_ == "FBD"
        assert new.description == "copy"
        assert new.as_text() == prog.routines["MainRoutine"].as_text()

    def test_add_sfc(self, editable):
        content = _content(editable, "SFC_GearChange", "SimpleMotion")
        result = add_routine(
            editable,
            "SFC_GearChange",
            "CopySfc",
            type="SFC",
            content=content,
            output_path="o.L5X",
            path=GFX,
        )
        assert result["step_count"] >= 1
        new = (
            _read(editable, result["file"])
            .programs["SFC_GearChange"]
            .routines["CopySfc"]
        )
        assert new.type_ == "SFC"
        assert new.to_spec().content == content

    def test_content_on_rll_rejected(self, editable):
        with pytest.raises(L5XError, match="content is for FBD/SFC"):
            add_routine(
                editable, "TankLevel", "X", content="<FBDContent/>",
                output_path="o.L5X", path=GFX,
            )  # fmt: skip

    def test_missing_content(self, editable):
        with pytest.raises(L5XError, match="need content"):
            add_routine(
                editable, "TankLevel", "X", type="FBD", output_path="o.L5X", path=GFX
            )

    def test_rungs_on_fbd_rejected(self, editable):
        with pytest.raises(L5XError, match="not rungs or lines"):
            add_routine(
                editable,
                "TankLevel",
                "X",
                type="FBD",
                content="<FBDContent/>",
                rungs=[{"text": "NOP();"}],
                output_path="o.L5X",
                path=GFX,
            )

    def test_wrong_root(self, editable):
        content = _content(editable, "SFC_GearChange", "SimpleMotion")
        with pytest.raises(L5XError, match="root must be <FBDContent>"):
            add_routine(
                editable,
                "TankLevel",
                "X",
                type="FBD",
                content=content,
                output_path="o.L5X",
                path=GFX,
            )

    def test_malformed_xml(self, editable):
        with pytest.raises(L5XError, match="not well-formed"):
            add_routine(
                editable,
                "TankLevel",
                "X",
                type="SFC",
                content="<SFCContent><Step>",
                output_path="o.L5X",
                path=GFX,
            )

    def test_duplicate_name(self, editable):
        content = _content(editable, "TankLevel", "MainRoutine")
        with pytest.raises(L5XError):
            add_routine(
                editable,
                "TankLevel",
                "MainRoutine",
                type="FBD",
                content=content,
                output_path="o.L5X",
                path=GFX,
            )


class TestSetRoutineContent:
    def test_modify_sfc(self, editable):
        content = _content(editable, "SFC_GearChange", "SimpleMotion")
        assert "<Condition" in content
        marker = next(
            (
                line
                for line in content.splitlines()
                if "Operand=" in line and "Step" in line
            ),
            None,
        )
        assert marker is not None
        first = marker.split('Operand="')[1].split('"')[0]
        new = content.replace(f'Operand="{first}"', 'Operand="ChangedStep"', 1)
        assert new != content
        result = set_routine_content(
            editable,
            "SFC_GearChange",
            "SimpleMotion",
            new,
            output_path="o.L5X",
            path=GFX,
        )
        assert result["type"] == "SFC"
        before = load(str(editable.root / GFX)).programs["SFC_GearChange"]
        after = _read(editable, result["file"]).programs["SFC_GearChange"]
        routine = after.routines["SimpleMotion"]
        assert "ChangedStep" in routine.to_spec().content
        assert routine.to_spec().content == new
        assert list(after.routines) == list(before.routines)
        assert after.main_routine_name == before.main_routine_name

    def test_replace_fbd(self, editable):
        content = _content(editable, "TankLevel", "MainRoutine")
        other = _content(editable, "ProcessSimulation", "MainFBD")
        result = set_routine_content(
            editable, "TankLevel", "MainRoutine", other, output_path="o.L5X", path=GFX
        )
        after = _read(editable, result["file"]).programs["TankLevel"]
        assert after.routines["MainRoutine"].to_spec().content == other
        assert other != content

    def test_refuses_rll_in_example(self, editable):
        with pytest.raises(L5XError, match="not FBD or SFC"):
            set_routine_content(
                editable, "MainProgram", "MainRoutine", "<FBDContent/>",
                output_path="o.L5X", path="example.L5X",
            )  # fmt: skip

    def test_wrong_root(self, editable):
        sfc = _content(editable, "SFC_GearChange", "SimpleMotion")
        with pytest.raises(L5XError, match="root must be <FBDContent>"):
            set_routine_content(
                editable, "TankLevel", "MainRoutine", sfc,
                output_path="o.L5X", path=GFX,
            )  # fmt: skip

    def test_malformed(self, editable):
        with pytest.raises(L5XError, match="not well-formed"):
            set_routine_content(
                editable, "TankLevel", "MainRoutine", "<FBDContent>",
                output_path="o.L5X", path=GFX,
            )  # fmt: skip

    def test_empty(self, editable):
        with pytest.raises(L5XError, match="need content"):
            set_routine_content(
                editable, "TankLevel", "MainRoutine", " ",
                output_path="o.L5X", path=GFX,
            )  # fmt: skip


class TestComponents:
    @pytest.mark.parametrize(("program", "name"), [FBD_ROUTINES[0], SFC_ROUTINES[1]])
    def test_export_routine(self, editable, program, name):
        result = export_component(
            editable, "routine", "e.L5X", names=[name], program=program, path=GFX
        )
        _read(editable, result["file"])  # parses as a project
        text = (editable.root / result["file"]).read_text()
        original = _content(editable, program, name)
        assert original.split(">")[0].split()[0] in text
        assert f'Name="{name}"' in text

    def test_export_aoi(self, editable):
        result = export_component(
            editable, "aoi", "e.L5X", names=["LoopSimulation"], path=GFX
        )
        text = (editable.root / result["file"]).read_text()
        assert "<FBDContent" in text

    def test_create_routine_file(self, editable):
        content = _content(editable, "SFC_GearChange", "SimpleMotion")
        result = create_routine_file(
            editable,
            "SFC_GearChange",
            {"name": "NewSfc", "type": "SFC", "content": content},
            "r.L5X",
            context_path=GFX,
        )
        text = (editable.root / result["file"]).read_text()
        assert 'Name="NewSfc" Type="SFC"' in text
        assert "<SFCContent" in text

    def test_create_routine_file_errors(self, editable):
        with pytest.raises(L5XError, match="need content"):
            create_routine_file(
                editable, "TankLevel", {"name": "N", "type": "FBD"}, "r.L5X",
                context_path=GFX,
            )  # fmt: skip
        with pytest.raises(L5XError, match="root must be"):
            create_routine_file(
                editable,
                "TankLevel",
                {"name": "N", "type": "FBD", "content": "<SFCContent/>"},
                "r.L5X",
                context_path=GFX,
            )

    def test_create_program_file_with_fbd(self, editable):
        content = _content(editable, "TankLevel", "MainRoutine")
        result = create_program_file(
            editable,
            {
                "name": "NewProg",
                "routines": [{"name": "Main", "type": "FBD", "content": content}],
                "main_routine": "Main",
            },
            "pf.L5X",
        )
        text = (editable.root / result["file"]).read_text()
        assert 'Name="Main" Type="FBD"' in text
        assert "<FBDContent" in text


def test_get_spec_default_budget_for_largest(editable):
    """The default max_chars handles the large SFC routines."""
    for program, name in SFC_ROUTINES:
        get_spec(editable, "routine", name, program=program, path=GFX)


FBD_SCRAMBLED = """<FBDContent SheetSize="Letter" SheetOrientation="Landscape">
<Sheet Number="1">
<Wire FromID="1" ToID="2" ToParam="In"/>
<Block Type="ADD" ID="2" X="300" Y="100" Operand="Add_01"/>
<ORef ID="3" X="500" Y="100" Operand="Out_Tag"/>
<IRef ID="1" X="100" Y="100" Operand="In_Tag"/>
<Description>
<![CDATA[A <sheet> & note]]>
</Description>
</Sheet>
</FBDContent>"""

SFC_SCRAMBLED = """<SFCContent SheetSize="Letter" SheetOrientation="Landscape">
<DirectedLink FromID="0" ToID="1" Show="true"/>
<Transition ID="1" X="10" Y="100" Operand="Tran_000">
<Condition>
<STContent>
<Line Number="0">
<![CDATA[a > 1]]>
</Line>
</STContent>
</Condition>
</Transition>
<Step ID="0" X="10" Y="10" Operand="Step_000" InitialStep="true"/>
</SFCContent>"""

SHEET_ORDER = ["Description", "IRef", "ORef", "Block", "Wire"]


def _tags(routine):
    spec = routine.to_spec().content
    from xml.etree import ElementTree as ET

    root = ET.fromstring(spec)
    return root


def _check_fbd(routine):
    root = _tags(routine)
    assert [c.tag for c in root.find("Sheet")] == SHEET_ORDER
    content = routine.to_spec().content
    assert "<![CDATA[A <sheet> & note]]>" in content


def _check_sfc(routine):
    root = _tags(routine)
    assert [c.tag for c in root] == ["Step", "Transition", "DirectedLink"]
    assert "<![CDATA[a > 1]]>" in routine.to_spec().content


class TestSchemaOrder:
    def test_add_routine(self, editable):
        for kind, text, check in (
            ("FBD", FBD_SCRAMBLED, _check_fbd),
            ("SFC", SFC_SCRAMBLED, _check_sfc),
        ):
            result = add_routine(
                editable, "TankLevel", f"R{kind}", type=kind, content=text,
                output_path=f"{kind}.L5X", path=GFX,
            )  # fmt: skip
            prog = _read(editable, result["file"]).programs["TankLevel"]
            check(prog.routines[f"R{kind}"])

    def test_set_routine_content(self, editable):
        result = set_routine_content(
            editable, "TankLevel", "MainRoutine", FBD_SCRAMBLED,
            output_path="a.L5X", path=GFX,
        )  # fmt: skip
        _check_fbd(
            _read(editable, result["file"])
            .programs["TankLevel"]
            .routines["MainRoutine"]
        )
        result = set_routine_content(
            editable, "SFC_GearChange", "SimpleMotion", SFC_SCRAMBLED,
            output_path="b.L5X", path=GFX,
        )  # fmt: skip
        _check_sfc(
            _read(editable, result["file"])
            .programs["SFC_GearChange"]
            .routines["SimpleMotion"]
        )

    def test_create_routine_file(self, editable):
        result = create_routine_file(
            editable, "TankLevel",
            {"name": "N", "type": "FBD", "content": FBD_SCRAMBLED},
            "c.L5X", context_path=GFX,
        )  # fmt: skip
        text = (editable.root / result["file"]).read_text()
        assert text.index("<IRef") < text.index("<ORef") < text.index("<Block")
        assert text.index("<Block") < text.index("<Wire")

    def test_replace_program(self, editable):
        spec = get_spec(editable, "program", "TankLevel", path=GFX, max_chars=100000)[
            "spec"
        ]
        spec["routines"] = [
            *spec["routines"],
            {"name": "Scr", "type": "FBD", "content": FBD_SCRAMBLED},
            {"name": "ScrS", "type": "SFC", "content": SFC_SCRAMBLED},
        ]
        result = replace_program(editable, spec, output_path="p.L5X", path=GFX)
        prog = _read(editable, result["file"]).programs["TankLevel"]
        _check_fbd(prog.routines["Scr"])
        _check_sfc(prog.routines["ScrS"])

    def test_spec_malformed_content_is_l5x_error(self, editable):
        spec = get_spec(editable, "program", "TankLevel", path=GFX, max_chars=100000)[
            "spec"
        ]
        spec["routines"][0]["content"] = "<FBDContent>"
        with pytest.raises(L5XError, match="not well-formed"):
            replace_program(editable, spec, output_path="p.L5X", path=GFX)

    @pytest.mark.parametrize(("program", "name"), FBD_ROUTINES + SFC_ROUTINES)
    def test_in_order_content_is_byte_identical(self, editable, program, name):
        content = _content(editable, program, name)
        result = set_routine_content(
            editable, program, name, content, output_path="i.L5X", path=GFX
        )
        routine = _read(editable, result["file"]).programs[program].routines[name]
        assert routine.to_spec().content == content
