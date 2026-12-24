import pytest

from app.domain.compatibility import ABOS, COMPONENTS, matrix, verdict


def ok(component, recipient):
    """ABO groups we would reserve automatically, RhD held equal."""
    return {u for u in ABOS if verdict(component, recipient, "POS", u, "POS") in ("IDENTICAL", "COMPATIBLE")}


# Written out by hand from published tables (see docs/MEDICAL_POLICY.md), NOT derived from the code.
RED = {"O": {"O"}, "A": {"A", "O"}, "B": {"B", "O"}, "AB": {"A", "B", "AB", "O"}}
PLASMA = {"O": {"O", "A", "B", "AB"}, "A": {"A", "AB"}, "B": {"B", "AB"}, "AB": {"AB"}}


@pytest.mark.parametrize("r", ABOS)
def test_abo_tables(r):
    assert ok("RED_CELLS", r) == RED[r]
    assert ok("PLASMA", r) == PLASMA[r]
    assert ok("PLATELETS", r) == PLASMA[r]
    assert ok("CRYO", r) == PLASMA[r]
    assert ok("WHOLE_BLOOD", r) == {r}


@pytest.mark.parametrize("c", ["RED_CELLS", "WHOLE_BLOOD", "PLATELETS"])
@pytest.mark.parametrize("r", ABOS)
def test_rhd_positive_cells_are_never_automatic_for_rhd_negative(c, r):
    assert all(verdict(c, r, "NEG", u, "POS") in (None, "REVIEW") for u in ABOS)


def test_special_phenotype_never_matches():
    assert all(verdict(c, "O", "POS", u, "POS", special_phenotype=True) is None for c in COMPONENTS for u in ABOS)


def test_database_matrix_equals_code(db):
    rows = {tuple(r) for r in db.execute("SELECT component::text,recipient_abo::text,recipient_rhd::text,unit_abo::text,unit_rhd::text,verdict::text FROM bn.compatibility_rule")}
    assert rows == set(matrix())
