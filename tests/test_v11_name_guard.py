"""v1.1 Task 10 (TXT-10 to TXT-12): names with digits. Pure: no database, no engine. Synthetic names only."""
from __future__ import annotations

import unicodedata
from types import SimpleNamespace

import pytest

from phase_b.contracts.ir import Filter, IRv1
from phase_b.contracts.user import UserContext
from phase_b.flow.name_guard import FILL, is_protectable, protect, protected_names, raw_names
from phase_b.flow.naming import ColumnInfo
from phase_b.index import policy
from tests.conftest import FIXTURES
from tests.fixtures import helpers as h

NAMES = frozenset({"A2B", "Ward 7B", "3X"})


def hidden(text: str, *names: str) -> str:
    out = protect(text, frozenset(names))
    assert len(out) == len(text)                    # positions stay correct
    return out.replace(FILL, "#")


@pytest.mark.parametrize("text", ["A2B led.", "a2b led.", "Ward 7B led.", "Ward 7-B led.", "Ward 7 B led.",
                                  "WARD 7b led.", "3X led.", "(A2B) led.", "A2B's share led."])
def test_a_name_with_digits_is_hidden(text):
    assert not any(c.isdigit() for c in protect(text, NAMES))


@pytest.mark.parametrize("name", ["25", "2.5", "2.5 K", "500 m", "500m", "10%", "$5", "2024", "00123", "18-25", "7B",
                                  "EUR 5", "5EUR", "30 days", "Over 65", "Top 5", "Up 5", "May 5", "A 5"])
def test_a_plain_number_is_never_a_name(name):
    text = f"The total was {name}."
    assert protect(text, frozenset({name})) == text


@pytest.mark.parametrize("text", ["A2BC led.", "XA2B led.", "A2B5 led.", "A2B\u0301 led.", "_A2B led."])
def test_a_part_of_a_longer_word_is_not_the_name(text):
    assert protect(text, frozenset({"A2B"})) == text


@pytest.mark.parametrize("text", ["Ward 7.5 led.", "Ward 7,500 led.", "Ward 7% led.", "Ward 7 M led.", "Ward 7 million led.",
                                  "Ward 70 led.", "Ward 7-10 led.", "Ward 7 $ led."])
def test_a_name_never_hides_a_part_of_an_amount(text):
    assert protect(text, frozenset({"Ward 7"})) == text


@pytest.mark.parametrize("text", ["The 3x rise.", "Sales grew 3X.", "Sales were 3X more.", "It lost $3X.", "It was 1.3X.",
                                  "It rose by 3X."])
def test_a_factor_is_not_the_category_3x(text):
    assert protect(text, frozenset({"3X"})) == text


def test_a_short_name_is_not_an_amount_with_an_article():
    assert protect("A 5 point rise, a 5 K rise.", frozenset({"A5"})) == "A 5 point rise, a 5 K rise."
    assert hidden("a5 rose.", "A5") == "## rose."


def test_the_longest_name_wins_and_a_number_beside_a_name_stays():
    assert hidden("Ward 7B had 45, Ward 7 had 7.", "Ward 7", "Ward 7B") == "####### had 45, ###### had 7."


def test_the_units_of_the_tenant_are_amounts():
    assert is_protectable("7crore") and not is_protectable("7crore", {"crore"})
    assert protect("Ward 7 crore led.", frozenset({"Ward 7"}), {"crore"}) == "Ward 7 crore led."


@pytest.mark.parametrize("name", ["Größe 7B", "Café7", "قسم 7", "מחלקה 7ב", "Zone (7B)*", "A.2+[B", "L\\7"])
def test_other_scripts_accents_and_special_characters(name):
    for form in ("NFC", "NFD"):
        assert not any(c.isdigit() for c in protect(unicodedata.normalize(form, f"{name} led."), frozenset({name})))


def test_long_names_and_long_lists_do_not_break():
    long = "Zone " + "x" * 5000 + " 7B"
    names = frozenset({long, *(f"Unit {i}B" for i in range(5000))})
    assert hidden(f"{long} and Unit 4999B had 4999.", *names).endswith(" had 4999.")


# ---------- which names ----------
def _world(role="role_all", *, rows=(), columns=(), filters=(), question=""):
    doc = h.clone(h.read_doc(FIXTURES / "alpha" / "model.yaml"))
    ds = next(d for d in doc["datasets"] if d["name"] == "events_a")
    item = next(x for x in ds["metrics"] if x["name"] == "measure_a")
    item["label"], item["ai_context"] = "Volume V2X", {"synonyms": ["Load L9Q"]}
    info = policy.ModelInfo(doc)
    ir = IRv1(view=next(iter(info.views)), measures=["events_a.measure_a"], filters=list(filters))
    shaped = SimpleNamespace(rows=list(rows), columns=list(columns), run=SimpleNamespace(ir=ir))
    return info, protected_names(info, [shaped], question, UserContext(tenant_id="t", user_id="u", roles=[role]))


def _column(name="Group", kind="dimension", key="k"):
    return ColumnInfo(key, None, name, None, kind, None, None)


def test_names_come_from_categories_filters_labels_and_synonyms():
    _, names = _world(rows=[{"k": "Ward 7B"}, {"k": None}, {"k": "North"}, {"k": "2024"}, {"k": 100}],
                      columns=[_column()], filters=[Filter(member="events_a.region_code", op="eq", values=["R2D", 5])])
    assert {"Ward 7B", "R2D", "Volume V2X", "Load L9Q"} <= names
    assert not names & {"North", "2024", "100", "5"}


def test_a_measure_value_is_never_a_name_and_a_category_that_reads_as_an_amount_is_not():
    _, names = _world(rows=[{"k": "Amount 100", "m": 100}], columns=[_column(), _column("Amount", "measure", "m")])
    assert not names & {"Amount 100", "100"}


def test_a_question_adds_only_a_spelling_of_a_known_name():
    kw = dict(rows=[{"k": "Ward 7B"}], columns=[_column()])
    assert "ward_7b" in _world(question="how is ward_7b?", **kw)[1]
    assert not {n for n in _world(question="how is Ward 9C, with 5M?", **kw)[1] if "9C" in n or "5" in n}


def test_a_member_the_user_may_not_see_gives_no_name():
    _, names = _world(role="unknown_role", filters=[Filter(member="events_a.region_code", op="eq", values=["R2D"])])
    assert names == frozenset()


def test_a_raw_name_that_is_also_the_shown_name_is_no_raw_name():
    doc = h.clone(h.read_doc(FIXTURES / "alpha" / "model.yaml"))
    ds = next(d for d in doc["datasets"] if d["name"] == "events_a")
    ds["metrics"].append({**next(m for m in ds["metrics"] if m["name"] == "measure_a"), "name": "VolumeNet"})
    names = raw_names(policy.ModelInfo(doc))
    assert "VolumeNet" not in names and {"events_a.VolumeNet", "measure_a", "events_a.measure_a"} <= names
