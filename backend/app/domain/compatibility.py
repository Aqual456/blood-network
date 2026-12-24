"""ABO/RhD compatibility policy: pure functions, no I/O.

A match here means "eligible to be offered". It never means "safe to transfuse": final
eligibility needs a crossmatch / antibody screen and a qualified clinician.

Principles
  red cells   donor ANTIGENS must not meet recipient ANTIBODIES -> O is the universal donor
  plasma      donor ANTIBODIES must not meet recipient ANTIGENS -> AB is the universal donor
  whole blood carries both, so ABO must be identical
  platelets   ABO-identical preferred; plasma-compatible accepted; the rest need review
  cryo        published guidance differs (some accept any ABO, some use plasma rules);
              we automate only the stricter reading and send the rest to review
RhD-positive cells for an RhD-negative recipient are a clinical decision (anti-D risk),
so red cells, whole blood and platelets go to REVIEW and are never auto-reserved.

The database holds the same matrix in bn.compatibility_rule; a test asserts they are equal.
"""

from itertools import product
from typing import Literal

Abo = Literal["O", "A", "B", "AB"]
Rhd = Literal["POS", "NEG"]
Component = Literal["WHOLE_BLOOD", "RED_CELLS", "PLATELETS", "PLASMA", "CRYO"]
Verdict = Literal["IDENTICAL", "COMPATIBLE", "REVIEW"]

ABOS: tuple[Abo, ...] = ("O", "A", "B", "AB")
RHDS: tuple[Rhd, ...] = ("POS", "NEG")
COMPONENTS: tuple[Component, ...] = ("WHOLE_BLOOD", "RED_CELLS", "PLATELETS", "PLASMA", "CRYO")
SHELF_LIFE_DAYS = {"WHOLE_BLOOD": 35, "RED_CELLS": 42, "PLATELETS": 5, "PLASMA": 365, "CRYO": 365}


def _antigens(group: str) -> set[str]:
    return set() if group == "O" else set(group)


def red_cell_ok(recipient: str, unit: str) -> bool:
    return _antigens(unit) <= _antigens(recipient)


def plasma_ok(recipient: str, unit: str) -> bool:
    return _antigens(recipient) <= _antigens(unit)


def verdict(
    component: str, r_abo: str, r_rhd: str, u_abo: str, u_rhd: str, *, special_phenotype: bool = False
) -> Verdict | None:
    """Return the policy verdict, or None when incompatible."""
    if special_phenotype:  # e.g. Bombay (Oh): types as O but reacts with all O cells
        return None
    same_abo = r_abo == u_abo
    same_rhd = r_rhd == u_rhd
    rhd_risk = r_rhd == "NEG" and u_rhd == "POS"

    if component == "WHOLE_BLOOD":
        if not same_abo:
            return None
    elif component == "RED_CELLS":
        if not red_cell_ok(r_abo, u_abo):
            return None
    elif component == "PLASMA":
        if not plasma_ok(r_abo, u_abo):
            return None
        return "IDENTICAL" if same_abo and same_rhd else "COMPATIBLE"
    elif component == "PLATELETS":
        if not plasma_ok(r_abo, u_abo):
            return "REVIEW"
    elif component == "CRYO":
        if not plasma_ok(r_abo, u_abo):
            return "REVIEW"
        return "IDENTICAL" if same_abo and same_rhd else "COMPATIBLE"
    else:
        raise ValueError(f"unknown component {component!r}")

    if rhd_risk:
        return "REVIEW"
    return "IDENTICAL" if same_abo and same_rhd else "COMPATIBLE"


def matrix() -> list[tuple[str, str, str, str, str, str]]:
    return [
        (c, ra, rr, ua, ur, v)
        for c, ra, rr, ua, ur in product(COMPONENTS, ABOS, RHDS, ABOS, RHDS)
        if (v := verdict(c, ra, rr, ua, ur))
    ]
