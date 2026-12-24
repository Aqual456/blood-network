# Medical matching policy

**Written by engineers from published tables. A transfusion-medicine specialist must review it before any real use.**

The rules are in `backend/app/domain/compatibility.py`, with an identical copy in the database. A test checks that both agree.

| Component | Reserved automatically | Sent to a clinician (never automatic) |
|---|---|---|
| Whole blood | Same ABO; RhD-negative to anyone, RhD-positive to RhD-positive | RhD-positive for an RhD-negative patient |
| Red cells | O to all, A to A/AB, B to B/AB, AB to AB; RhD as above | RhD-positive for an RhD-negative patient |
| Plasma | AB to all, A to A/O, B to B/O, O to O | None; RhD is not used |
| Platelets | Plasma-compatible, RhD as above | Other ABO combinations, or an RhD mismatch |
| Cryoprecipitate | Plasma-compatible | Other ABO combinations |

- **Sources disagree on platelets and cryoprecipitate.** [Versiti](https://versiti.org/file-download/462d4db6-4ae3-4579-8275-c3bb718ed7f7) accepts any ABO group for cryoprecipitate; the [Royal Children's Hospital Melbourne](https://www.rch.org.au/bloodtrans/about_blood_products/Blood_Groups_and_Compatibilities) applies plasma rules. We automate the stricter reading.
- **Bombay (Oh) phenotype** types as group O, but [group O red cells can be fatal](https://pmc.ncbi.nlm.nih.gov/articles/PMC3613675) for these patients. It is reported at [about 1 in 10,000 people in India](https://www.ncbi.nlm.nih.gov/books/NBK2268/). The special-phenotype flag turns automatic matching off. The system cannot detect an unflagged case; crossmatching does.
- **Shelf life:** red cells 42 days (additive solution), platelets 5, whole blood 35, plasma and cryoprecipitate 365. These are defaults; the unit's label is authoritative. Packed cells without additive solution last 35 days, which this version does not model.
- **Minimum life left when reserving** (24 h, or 6 h for platelets) is our own logistics setting, not a clinical standard.
- Not modelled: antibody screens, crossmatch results, irradiated or CMV-negative units, neonatal rules, Kell and other groups.
