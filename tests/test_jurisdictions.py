"""The register table, and the routing that picks one.

Scout was UK-only: Companies House hardcoded into the lookup, which meant every
company outside the UK had no register to cite and fell back to whatever the web said
about it. These cover the table, not the registers themselves -- a test that fetches
a live government site would fail on their maintenance window rather than our bug.
"""

from __future__ import annotations

import pytest

from scout import jurisdictions


def test_a_country_code_resolves():
    assert jurisdictions.normalise("gb") == "GB"
    assert jurisdictions.normalise("FR") == "FR"


def test_a_country_name_resolves():
    assert jurisdictions.normalise("United Kingdom") == "GB"
    assert jurisdictions.normalise("germany") == "DE"


@pytest.mark.parametrize("word", ["uk", "britain", "England", "Scotland", "Wales"])
def test_the_names_people_actually_use_for_the_uk(word):
    """Nobody types "GB"."""
    assert jurisdictions.normalise(word) == "GB"


@pytest.mark.parametrize("word", ["usa", "U.S.", "america"])
def test_the_names_people_actually_use_for_the_us(word):
    assert jurisdictions.normalise(word) == "US"


@pytest.mark.parametrize("word", ["", "   ", "auto", "any", "unknown", None])
def test_nothing_in_means_nothing_out(word):
    """An empty country means "work it out", not "the default"."""
    assert jurisdictions.normalise(word) is None


def test_an_unknown_country_is_none_rather_than_a_guess():
    """Falling back to the UK silently is the bug this module exists to remove."""
    assert jurisdictions.normalise("Narnia") is None


def test_a_country_tld_implies_its_register():
    assert jurisdictions.from_domain("northgate.co.uk") == "GB"
    assert jurisdictions.from_domain("example.fr") == "FR"
    assert jurisdictions.from_domain("example.de") == "DE"


@pytest.mark.parametrize("domain", ["acme.com", "acme.io", "acme.ai", "acme.net", "acme.org"])
def test_a_generic_domain_implies_nothing(domain):
    """Reading "US" out of a .com would be the same mistake pointed elsewhere."""
    assert jurisdictions.from_domain(domain) is None


def test_what_was_asked_for_beats_what_the_domain_implies():
    """A British company can trade on a .fr, and the operator knows better."""
    j = jurisdictions.resolve("GB", "example.fr")
    assert j is not None and j.code == "GB"


def test_the_domain_is_used_when_nothing_was_asked_for():
    j = jurisdictions.resolve(None, "example.fr")
    assert j is not None and j.code == "FR"


def test_a_generic_domain_with_no_country_resolves_to_nothing():
    assert jurisdictions.resolve(None, "acme.com") is None


def test_every_register_has_a_working_search_template():
    """A row whose template does not take the query is a dead link in the output."""
    for code, j in jurisdictions.JURISDICTIONS.items():
        url = j.search_url("Acme Trading Ltd")
        assert url.startswith("https://"), code
        assert " " not in url, code


def test_the_description_names_the_register_and_its_limits():
    text = jurisdictions.describe("DE")
    assert "Handelsregister" in text
    # The honest half: Germany does not publish directors for free, and a run that
    # assumes it does produces an empty People panel with no explanation in it.
    assert "does not publish the directors for free" in text


def test_an_unknown_country_is_described_as_having_no_register():
    assert "No statutory register" in jurisdictions.describe("Narnia")


def test_the_choices_list_marks_which_registers_are_open():
    rows = {r["code"]: r for r in jurisdictions.choices()}
    assert rows["GB"]["officers_public"] is True
    assert rows["GB"]["api"] is True
    # Checked against each register: Germany, Ireland, the Netherlands, Singapore,
    # Australia and South Africa all charge for the document naming the directors.
    assert rows["DE"]["officers_public"] is False
    assert rows["US"]["officers_public"] is False


def test_more_than_one_register_is_queried_directly():
    """The point of the table is that it is not Companies-House-plus-links. France
    publishes a keyless API that names the directors; the SEC publishes one that names
    the insiders of any company that files."""
    direct = [r["code"] for r in jurisdictions.choices() if r["api"]]
    assert set(direct) == {"GB", "FR", "US"}


def test_the_us_does_not_claim_a_free_director_list():
    """EDGAR names the officers of a company that files, and most do not. Saying
    "free" would promise that to whoever is looking at a private company."""
    rows = {r["code"]: r for r in jurisdictions.choices()}
    assert rows["US"]["api"] is True
    assert rows["US"]["officers_public"] is False
