from cad_egd.core.bom import ExtraRow, build_bom, primary_of
from cad_egd.core.model import Assembly, BBox, Occurrence, PartProps, Vec3


def test_bbox_union_and_size():
    a = BBox(Vec3(0, 0, 0), Vec3(1, 1, 1))
    b = BBox(Vec3(-1, 0.5, 0), Vec3(0.5, 2, 3))
    u = a.union(b)
    assert (u.lo, u.hi) == (Vec3(-1, 0, 0), Vec3(1, 2, 3))
    assert u.size == Vec3(2, 2, 3)
    assert len(a.corners()) == 8


def test_primary_of_mirror_names():
    assert primary_of("Bar_mir.par") == "Bar.par"
    assert primary_of("Bar_mir1.par") == "Bar.par"
    assert primary_of("Hinge bracket_mir2.par") == "Hinge bracket.par"
    assert primary_of("Bar.par") is None
    assert primary_of("mirror.par") is None


def test_bom_merges_mirrors_skips_reference_and_adds_extras():
    asm = Assembly("x.asm", [
        Occurrence("a", "C:\\cad\\Bar.par"),
        Occurrence("b", "C:\\cad\\Bar_mir.par"),
        Occurrence("c", "Plate.par"),
        Occurrence("d", "Floor.par", reference_only=True),
        Occurrence("e", "Hidden.par", include_in_bom=False),
    ])
    props = {"bar.par": PartProps(title="Side bar", material_text="6061 Aluminium SHS 30 x 30")}
    rows = build_bom(asm, props, [ExtraRow("M8 nut", "A2", "4")])
    assert [r.as_tuple() for r in rows] == [
        (1, "Side bar", "6061 Aluminium SHS 30 x 30", "2"),
        (2, "plate.par", "", "1"),
        (3, "M8 nut", "A2", "4"),
    ]


def test_bom_without_mirror_merging_keeps_separate_rows():
    asm = Assembly("x.asm", [Occurrence("a", "Bar.par"), Occurrence("b", "Bar_mir.par")])
    rows = build_bom(asm, {}, merge_mirrors=False)
    assert [r.qty for r in rows] == ["1", "1"]


def test_walk_is_depth_first():
    asm = Assembly("x.asm", [Occurrence("s", "Sub.asm", children=[Occurrence("p", "P.par")]), Occurrence("q", "Q.par")])
    assert [o.name for o in asm.walk()] == ["s", "p", "q"]
