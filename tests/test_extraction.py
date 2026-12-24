import math

import pytest

from observation_agent.extraction import (
    extract_flow_entries,
    extract_flow_evidence,
    validate_volume_total,
)


def test_extract_flow_entries():
    text = """
    3/30/99 22
    4/30/1999 21
    8/3/99 5
    Invalid date 100
    """

    entries = extract_flow_entries(text)

    assert len(entries) == 3
    assert entries[0]["date"] == "1999-03-30"
    assert entries[0]["volume_mmbtu"] == 22.0
    assert entries[0]["evidence"]["text"].strip() == "3/30/99 22"
    assert entries[1]["date"] == "1999-04-30"


def test_extract_decimal_volume():
    entries = extract_flow_entries("3/30/99 22.5")

    assert len(entries) == 1
    assert entries[0]["volume_mmbtu"] == 22.5


def test_validate_volume_total_matches():
    entries = [
        {"date": "1999-03-30", "volume_mmbtu": 22.0},
        {"date": "1999-04-30", "volume_mmbtu": 21.0},
    ]

    result = validate_volume_total(entries, 43)

    assert result["matches"] is True
    assert result["calculated_total"] == 43.0


def test_validate_volume_total_mismatch():
    entries = [
        {"date": "1999-03-30", "volume_mmbtu": 22.0},
    ]

    result = validate_volume_total(entries, 25)

    assert result["matches"] is False


def test_empty_entries():
    entries = extract_flow_entries("No volume table available.")

    assert entries == []

    result = validate_volume_total(entries, 0)

    assert result["matches"] is True
    assert result["entry_count"] == 0


def test_single_date_flow():
    text = (
        "On 1/5/99, the above meter recorded "
        "flow 1,703 Mmbtus."
    )

    result = extract_flow_evidence(text)

    assert result["flow_type"] == "single_date_flow"
    assert result["flow_date"] == "1999-01-05"
    assert result["total_volume_mmbtu"] == 1703.0
    assert result["flow_days"] == 1


def test_period_total_flow():
    text = (
        "During the period of 9/5/99 thru 9/6/99, "
        "the above meter recorded flow of 3,962 Mmbtus."
    )

    result = extract_flow_evidence(text)

    assert result["flow_type"] == "period_total"
    assert result["period_start"] == "1999-09-05"
    assert result["period_end"] == "1999-09-06"
    assert result["total_volume_mmbtu"] == 3962.0
    assert result["flow_days"] is None


def test_daily_entries_evidence():
    text = """
    Days Mmbtus
    5/1/2000 942
    5/3/2000 68
    5/21/2000 65
    1,075
    """

    result = extract_flow_evidence(text)

    assert result["flow_type"] == "daily_entries"
    assert result["total_volume_mmbtu"] == 1075.0
    assert result["flow_days"] == 3


def test_comma_separated_volume():
    entries = extract_flow_entries("1/5/99 1,703")

    assert len(entries) == 1
    assert entries[0]["volume_mmbtu"] == 1703.0


def test_unknown_flow_format():
    result = extract_flow_evidence(
        "No meter flow or volume information available."
    )

    assert result["flow_type"] == "unknown"
    assert result["total_volume_mmbtu"] is None



def test_computed_total_is_labelled_computed():
    result = extract_flow_evidence("5/1/2000 942\n5/3/2000 68")

    assert result["total_basis"] == "computed"


def test_stated_totals_are_labelled_stated():
    single = extract_flow_evidence(
        "On 1/5/99, the above meter recorded flow 1,703 Mmbtus."
    )
    period = extract_flow_evidence(
        "During the period of 9/5/99 thru 9/6/99, "
        "the above meter recorded flow of 3,962 Mmbtus."
    )

    assert single["total_basis"] == "stated"
    assert period["total_basis"] == "stated"


def test_all_flow_types_share_one_schema():
    texts = [
        "5/1/2000 942",
        "On 1/5/99, the above meter recorded flow 1,703 Mmbtus.",
        "During the period of 9/5/99 thru 9/6/99, "
        "the above meter recorded flow of 3,962 Mmbtus.",
        "nothing here",
    ]

    key_sets = {frozenset(extract_flow_evidence(text)) for text in texts}

    assert len(key_sets) == 1


def test_evidence_offsets_resolve():
    text = "header\nOn 1/5/99, the above meter recorded flow 1,703 Mmbtus."

    result = extract_flow_evidence(text)

    for item in result["evidence"]:
        assert text[item["start"]:item["end"]] == item["text"]


def test_invalid_date_line_is_reported_not_dropped():
    result = extract_flow_evidence("13/45/99 100\n5/1/2000 942")

    assert result["flow_days"] == 1
    assert len(result["rejected_lines"]) == 1
    assert "13/45/99" in result["rejected_lines"][0]["reason"]


def test_reversed_period_is_rejected():
    result = extract_flow_evidence(
        "During the period of 9/6/99 thru 9/5/99, "
        "the above meter recorded flow of 3,962 Mmbtus."
    )

    assert result["flow_type"] == "unknown"
    assert result["total_volume_mmbtu"] is None
    assert "Invalid period" in result["rejected_lines"][0]["reason"]


def test_validate_reports_difference():
    result = validate_volume_total([{"volume_mmbtu": 10.0}], 12)

    assert result["difference"] == -2.0
    assert result["matches"] is False


@pytest.mark.parametrize("bad", ["43", None, True])
def test_validate_rejects_non_numeric_total(bad):
    with pytest.raises(TypeError):
        validate_volume_total([], bad)


@pytest.mark.parametrize("bad", [math.nan, math.inf])
def test_validate_rejects_non_finite_total(bad):
    with pytest.raises(ValueError, match="finite"):
        validate_volume_total([], bad)


def test_validate_rejects_malformed_entry():
    with pytest.raises(ValueError, match="volume_mmbtu"):
        validate_volume_total([{"date": "1999-03-30"}], 0)


def test_extract_rejects_non_text():
    with pytest.raises(TypeError):
        extract_flow_evidence(None)
