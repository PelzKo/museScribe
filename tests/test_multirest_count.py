from types import SimpleNamespace as NS

from omrbench.pipeline import assemble as A


def test_count_corrects_range_with_lost_digit():
    # Anastasia 22 Trumpet: "81-84" under a "4" rest OCR'd as "1-84"
    sysobj = object()
    plan = NS(n=2, xs=[(0, 100), (100, 200)], evidence=[], mr={})
    line = NS(x=140, right=160)
    pt = NS(ranges=[(NS(system=sysobj, line=line), 1, 84)],
            numbers=[(NS(system=sysobj, line=line, above=True), 4)])
    A._multirest_evidence(pt, {id(sysobj): plan})
    assert plan.mr[1] == ("range", 81, 84)
