"""Local wood-program example. Print the portable proposal and leave saving explicit."""
import json

from workshop.wood.program import WoodProgram


def display_shelves():
    """Small three-level display stand, using actual millimetre stock dimensions."""
    p = WoodProgram(units="mm", material="oak", params={"width": 400, "side": 40})
    p.board("cheek", (0, 0, 0), ("=side", 120, 365), axes="zyx", role="side",
            material="ash", count=2, end=("=width-side", 0, 0))
    for name, y in (("front", 0), ("rear", 70)):
        p.board(name, (p.face("cheek-01.x+"), y, 40),
                (p.between("cheek-01.x+", "cheek-02.x-"), 50, 20),
                role="slat", count=3, step=(0, 0, 150))
        p.joint(name + "-pins", name, "cheek", kind="dowel", diameter=6, length=30,
                points=[[12, 10], [38, 10]], expect=12, basis="proposed")
    p.edge_profile("ease", "front", kind="roundover", face="z+", edges=["front"], radius=3)
    p.gap("cheek-01.x-", "cheek-02.x+", 400, id="overall")
    p.gap("front-01.z+", "front-02.z-", 130, id="lower")
    p.gap("front-02.z+", "front-03.z-", 130, id="upper")
    p.levels("slat", 3, per_level=2, min_clearance=130)
    p.expect(2, (365, 120, 40), material="ash").expect(6, (320, 50, 20), material="oak")
    p.board_lengths(1000)
    p.material_finish("ash", color="#282c2f", finish="stained", sheen="matte")
    p.material_finish("oak", color="#d6b576", finish="clear-coat", sheen="satin")
    return p


if __name__ == "__main__":
    design = display_shelves()
    result = design.check()
    if not result["ok"]:
        raise ValueError(result["issues"])
    print(json.dumps(design.document("Display shelves"), indent=2))
