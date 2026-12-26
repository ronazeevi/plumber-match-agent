"""קריאת הפוליסה, עם מודל מדומה."""

from pathlib import Path

import pytest

from plumber_match.contract import MAX_BYTES, as_policy, check_terms, contract_block, read_contract
from plumber_match.errors import AgentError
from plumber_match.llm import Claude
from plumber_match.meter import Meter
from plumber_match.schema import PolicyTerms
from tests.fake import FakeModel

TEXT = (Path(__file__).parent.parent / "examples/policies/choice.txt").read_text(encoding="utf-8")


def terms(**changes) -> PolicyTerms:
    base = dict(
        track="choice", explanation="הסבר", quote="המבוטח יבחר בין שרברב שבהסדר לבין שרברב פרטי",
        copay_ils=250, refund="החזר עד 500 שקלים לביקור, לפי חשבונית", partial=None, page=None,
    )
    return PolicyTerms(**(base | changes))


def read(answer: PolicyTerms) -> PolicyTerms:
    model = FakeModel(answer.model_dump_json())
    return read_contract(Claude(model.sdk(), Meter()), "policy.txt", TEXT.encode())


def test_terms_become_the_customers_policy():
    policy = as_policy(read(terms()))
    assert (policy.track, policy.copay_ils) == ("choice", 250)
    assert "500" in policy.refund


def test_invented_clause_is_refused():
    result = read(terms(quote="כל שרברב מכוסה במלואו"))
    assert result.track == "not_stated"
    assert as_policy(result) is None


def test_invented_amounts_are_dropped():
    result = read(terms(copay_ils=90, refund="החזר מלא"))
    assert (result.track, result.copay_ils, result.refund) == ("choice", None, None)


def test_a_pdf_still_needs_a_clause():
    assert check_terms(terms(), None) == terms()
    assert check_terms(terms(quote=None), None).track == "not_stated"


def test_company_share_must_be_written():
    clause = "שרברב שבהסדר: השתתפות עצמית קבועה"
    invented = read(terms(partial={"clause": "החברה תשלם 90%", "insurer_percent": 90})).partial
    assert (invented.clause, invented.insurer_percent) == (None, None)
    no_percent = read(terms(partial={"clause": clause, "insurer_percent": 60})).partial
    assert (no_percent.clause, no_percent.insurer_percent) == (clause, None)


@pytest.mark.parametrize("track", ["depends", "not_stated"])
def test_unclear_policy_changes_nothing(track):
    assert as_policy(terms(track=track)) is None


@pytest.mark.parametrize("reason", ["refusal", "max_tokens", "schema_enforcement_failed"])
def test_unusable_answers_raise(reason):
    model = FakeModel(("{}", reason))
    with pytest.raises(AgentError):
        read_contract(Claude(model.sdk(), Meter()), "policy.txt", TEXT.encode())


@pytest.mark.parametrize(("name", "data"), [
    ("policy.docx", b"x"), ("policy.pdf", b"0" * (MAX_BYTES + 1)), ("policy.txt", b"\xff\xfe\x00"),
])
def test_bad_files_are_refused(name, data):
    with pytest.raises(ValueError):
        contract_block(name, data)
