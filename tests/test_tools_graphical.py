"""Tests for FBD/SFC support in the read tools (graphical_example.L5X)."""

from l5x_mcp.tools.aois import get_aoi
from l5x_mcp.tools.programs import (
    get_program,
    get_routine_logic,
    list_routines,
)
from l5x_mcp.tools.search import find_references, instruction_usage

P = "graphical_example.L5X"


def fbd(registry, **kw):
    return get_routine_logic(registry, "MainRoutine", program="TankLevel", path=P, **kw)


def sfc(registry, **kw):
    return get_routine_logic(
        registry, "SimpleMotion", program="SFC_GearChange", path=P, **kw
    )


def numbers(result):
    return [item["number"] for item in result["lines"]]


def test_fbd_full_matches_as_text(registry):
    project = registry.get(P)
    text = project.programs["TankLevel"].routines["MainRoutine"].as_text()
    result = fbd(registry)
    assert result["type"] == "FBD"
    assert result["total_lines"] == len(text.splitlines())
    assert [i["text"] for i in result["lines"]] == text.splitlines()
    assert numbers(result) == list(range(result["total_lines"]))
    assert "set_routine_content" in result["note"]
    assert "get_spec" in result["note"]


def test_fbd_operands(registry):
    result = fbd(registry)
    assert set(result["operands"]) == {
        "PIDE_01",
        "LoopSimulation_01",
        "TankLevelSimulation_01",
    }
    assert "Elements" not in result["operands"]


def test_fbd_operands_off_and_outline(registry):
    assert "operands" not in fbd(registry, include_operands=False)
    assert "operands" not in fbd(registry, detail="outline")


def test_fbd_outline_keeps_sheet_headers_and_text(registry):
    result = get_routine_logic(
        registry,
        "MainFBD",
        program="ProcessSimulation",
        path=P,
        detail="outline",
    )
    texts = [i["text"] for i in result["lines"]]
    assert [t for t in texts if t.startswith("Sheet ")] == [
        "Sheet 1: Level_control_and_simulation",
        "Sheet 2: Agitator_control",
    ]
    assert not any("Block" in t or "->" in t for t in texts)
    assert numbers(result)[0] == 0
    assert numbers(result)[1] > 1  # gaps keep original numbering


def test_fbd_logic_drops_text_section(registry):
    full = get_routine_logic(registry, "MainFBD", program="ProcessSimulation", path=P)
    logic = get_routine_logic(
        registry, "MainFBD", program="ProcessSimulation", path=P, detail="logic"
    )
    full_texts = [i["text"] for i in full["lines"]]
    logic_texts = [i["text"] for i in logic["lines"]]
    if "Text" in full_texts:
        assert "Text" not in logic_texts
    assert "Wires" in logic_texts
    assert not any(t == "" for t in logic_texts)
    assert len(logic_texts) <= len(full_texts)


def test_fbd_range_and_pagination(registry):
    result = fbd(registry, start_rung=2, end_rung=4)
    assert numbers(result) == [2, 3, 4]
    small = get_routine_logic(
        registry,
        "MainFBD",
        program="ProcessSimulation",
        path=P,
        max_chars=1000,
    )
    assert small["truncated"] is True
    nxt = small["next_start_rung"]
    assert nxt == numbers(small)[-1] + 1
    page2 = get_routine_logic(
        registry,
        "MainFBD",
        program="ProcessSimulation",
        path=P,
        max_chars=1000,
        start_rung=nxt,
    )
    assert numbers(page2)[0] == nxt


def test_aoi_fbd_logic(registry):
    result = get_routine_logic(
        registry, "Logic", aoi="LoopSimulation", path=P, include_values=False
    )
    assert result["type"] == "FBD"
    assert result["container"] == {"kind": "aoi", "name": "LoopSimulation"}
    texts = [i["text"] for i in result["lines"]]
    assert "  Block 7: DEDT(DEDT_01) StorageArray=DeadtimeArray" in texts
    assert {"Bias", "Gain", "DEDT_01"} <= set(result["operands"])


def test_sfc_full_and_operands(registry):
    result = sfc(registry)
    assert result["type"] == "SFC"
    assert result["total_lines"] == 97
    assert "gear_ratio" in result["operands"]
    assert "ServosOn" in result["operands"]
    assert "Step" not in result["operands"]


def test_sfc_operands_from_st_blocks(registry):
    result = sfc(registry, start_rung=3, end_rung=3)
    assert [i["text"] for i in result["lines"]] == ["    gear_ratio - .5;"]
    assert list(result["operands"]) == ["gear_ratio"]


def test_sfc_outline(registry):
    result = sfc(registry, detail="outline")
    texts = [i["text"] for i in result["lines"]]
    assert texts[0] == "Step 0: Increment_ratio_dwn"
    assert "Text" in texts
    before_text = texts[: texts.index("Text")]
    assert not any(t.startswith(" ") for t in before_text)
    assert "Links" not in texts
    assert not any(t.startswith("  Action") for t in texts)


def test_sfc_logic_has_links_but_no_text(registry):
    texts = [i["text"] for i in sfc(registry, detail="logic")["lines"]]
    assert "Links" in texts
    assert "Text" not in texts
    assert not any("TextBox" in t for t in texts)


def test_sfc_pagination(registry):
    result = sfc(registry, max_chars=1000)
    assert result["truncated"] is True
    assert result["next_start_rung"] == numbers(result)[-1] + 1


def test_counts(registry):
    prog = get_program(registry, "SFC_GearChange", path=P)
    rtn = {r["name"]: r for r in prog["routines"]}["SimpleMotion"]
    assert rtn["step_count"] == 7
    assert rtn["transition_count"] == 9
    routines = list_routines(registry, program="ProcessSimulation", path=P)
    by_name = {r["name"]: r for r in routines["routines"]}
    assert by_name["MainFBD"]["sheet_count"] == 2
    assert "rung_count" in by_name["MainLD"]


def test_get_aoi_fbd_counts_logic_and_instances(registry):
    result = get_aoi(registry, "LoopSimulation", include_logic=True, path=P)
    assert result["routines"][0]["sheet_count"] == 1
    assert "Block 7: DEDT(DEDT_01)" in result["logic"]["Logic"]
    assert {
        "container_type": "program",
        "container": "TankLevel",
        "routine": "MainRoutine",
        "sheet": 1,
        "element": 1,
        "operand": "LoopSimulation_01",
    } in result["instances"]


def test_find_references_fbd_and_sfc(registry):
    result = find_references(registry, "PIDE_01", path=P)
    hits = [m for m in result["matches"] if m["routine_type"] == "FBD"]
    assert {m["line"] for m in hits} == {2, 6, 7}
    assert all("usage" not in m for m in hits)
    result = find_references(registry, "gear_ratio", path=P)
    assert result["summary"] == {"SFC_GearChange/SimpleMotion": 6}
    assert {m["routine_type"] for m in result["matches"]} == {"SFC"}


def test_find_references_skips_text_boxes_unless_text(registry):
    assert not find_references(registry, "Warranty", path=P)["matches"]
    assert find_references(registry, "Warranty", kind="text", path=P)["matches"]


def test_find_references_instruction_fbd(registry):
    result = find_references(
        registry, "PIDE", kind="instruction", program="TankLevel", path=P
    )
    assert [m["line"] for m in result["matches"]] == [2]


def test_instruction_usage_counts_fbd(registry):
    names = {i["name"]: i for i in instruction_usage(registry, path=P)["instructions"]}
    assert names["PIDE"]["count"] >= 1
    assert names["LoopSimulation"] == {
        "name": "LoopSimulation",
        "count": 1,
        "aoi": True,
    }
    only = instruction_usage(registry, program="TankLevel", path=P)["instructions"]
    assert {i["name"]: i["count"] for i in only} == {
        "PIDE": 1,
        "LoopSimulation": 1,
        "TankLevelSimulation": 1,
    }
