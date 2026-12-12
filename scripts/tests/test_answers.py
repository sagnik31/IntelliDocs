"""The shared answer checks of tools/answers.py and evals/answer_score.py."""

import pytest

from evals.answer_score import Expected, asserts, score
from tools.answers import Cite, Session, _evidence, citations_in, unknown_numbers

DOC = "11111111-1111-1111-1111-111111111111"


@pytest.mark.parametrize(
    "text",
    [
        f"document:{DOC}",
        f"document:{DOC}#p2:7",
        f"document:{DOC}#p2:7-9",
        f"document:{DOC}#text-layer:p3:1-40",
        f"patient:{DOC}",
        f"folder:{DOC}",
    ],
)
def test_a_citation_reads_back_as_written(text):
    (cite,) = citations_in(text)
    assert cite.text() == text


def _session() -> Session:
    s = Session()
    s.add(
        {
            "citations": [f"document:{DOC}#p1:4"],
            "result": {"items": [{"value": "13.2", "cite": f"document:{DOC}#p1:4"}]},
        },
        "raw",
    )
    return s


def test_a_citation_counts_as_returned_only_within_what_a_tool_returned():
    s = _session()
    assert s.returned(Cite("document", DOC, page=1, first=4, last=4))
    assert not s.returned(Cite("document", DOC, page=1, first=4, last=5))


def test_numbers_must_be_in_the_cited_lines():
    s = _session()
    assert unknown_numbers("q", f"Hb 13.2 (document:{DOC}#p1:4)", s) == []
    assert unknown_numbers("q", f"Hb 14.1 (document:{DOC}#p1:4)", s) == ["14.1"]


def test_a_value_answer_passes_when_located_and_correct():
    s = _session()
    s.names[DOC] = "cbc.pdf"
    got = score(
        "q", f"13.2 (document:{DOC}#p1:4)", s, Expected("13.2", "cbc.pdf", 1, (4, 4))
    )
    assert got.passed("value")


def _range_session() -> Session:
    """A row whose cited line holds the value and its reference range."""
    s = Session()
    s.add(
        {
            "citations": [f"document:{DOC}#p1:4"],
            "result": {
                "items": [
                    {
                        "test": "Haemoglobin",
                        "value": "10.4",
                        "reference": "13.0-17.0",
                        "cite": f"document:{DOC}#p1:4",
                    }
                ]
            },
        },
        "raw",
    )
    s.names[DOC] = "cbc.pdf"
    return s


@pytest.mark.parametrize(
    "answer, passes",
    [
        ("Haemoglobin was 10.4 g/dL (reference 13.0-17.0) ({c}).", True),
        ("On 14-06-2024 Haemoglobin was 10.4 g/dL ({c}).", False),  # 14-06-2024
        ("({c}) Haemoglobin: 10.4 g/dL.", True),  # the claim the citation opens
        # The expected number is mentioned, but another is asserted.
        ("Haemoglobin was 13.0 g/dL, not 10.4 ({c}).", False),
        ("Haemoglobin was 17.0 ({c}); 10.4 was another reading.", False),
    ],
)
def test_the_value_must_be_the_one_asserted_at_its_citation(answer, passes):
    expected = Expected("10.4", "cbc.pdf", 1, (4, 4), "Haemoglobin")
    got = score(
        "q", answer.format(c=f"document:{DOC}#p1:4"), _range_session(), expected
    )
    if "14-06-2024" in answer:  # a date is not the value, but not in the lines
        assert got.correct and not got.passed("value")
        return
    assert got.correct is passes


# Answers from a live MCP run: the right value, and a citation that locates
# it standing in a sentence of its own.
LONE_CITATIONS = [
    ("What strength of Amlong was prescribed to Rohan Kulkarni in"
     " d07_prescription.png?", "5 mg", "d07_prescription.png", 1, 19,
     "Based on the prescription document d07_prescription.png, the strength of"
     " Amlong prescribed to Rohan Kulkarni was **5 mg** (Tab. Amlong 5 mg).\n\n"
     "Citation: {c}"),
    ("What strength of Thyronorm was prescribed to Fatima Shaikh in"
     " d10_prescription.png?", "50 mcg", "d10_prescription.png", 1, 17,
     "Based on the search results, the Thyronorm prescribed to Fatima Shaikh in"
     " d10_prescription.png has a strength of **50 mcg**.\n\nThe citation is: {c}"),
    ("What strength of Thyronorm was prescribed to Fatima Shaikh in"
     " d12_prescription.png?", "50 mcg", "d12_prescription.png", 1, 17,
     "The Thyronorm prescribed to Fatima Shaikh in d12_prescription.png has a"
     " strength of **50 mcg** (micrograms).\n\nCitation: {c}"),
    ("What was Arjun Menon's Total Cholesterol result in d13_lab_report.pdf?",
     "236", "d13_lab_report.pdf", 1, 14,
     "Arjun Menon's Total Cholesterol result in d13_lab_report.pdf was 236"
     " mg/dL.\n\nCitation: {c}"),
    ("What strength of Rosuvas was prescribed to Arjun Menon in"
     " d14_prescription.png?", "10 mg", "d14_prescription.png", 1, 18,
     "Based on the prescription document d14_prescription.png, the strength of"
     " Rosuvus (Rosuvas) prescribed to Arjun Menon was **10 mg**.\n\nThe"
     " prescription details are:\n- Medicine: Rosuvus\n- Strength: 10 mg\n-"
     " Dose: 1 tab\n- Frequency: 0-0-1 (at bedtime)\n- Duration: 3 months\n\n"
     "Citation: {c}"),
    ("What strength of Rosuvas was prescribed to Arjun Menon in"
     " d15_prescription.png?", "10 mg", "d15_prescription.png", 1, 14,
     "Based on the search results, the prescription for Rosuvas in"
     " d15_prescription.png shows:\n\n**Rosuvas 10 mg** - 1 tab\n\nThe citation"
     " is: {c}"),
    ("What was Arjun Mehta's Platelets result in d16_lab_report.pdf?", "2.65",
     "d16_lab_report.pdf", 1, 15,
     "Arjun Mehta's Platelets result in d16_lab_report.pdf was 2.65 lakh/cumm"
     " (normal range: 1.50 - 4.10).\n\nCitation: {c}"),
    ("What was Arjun Menon's Haemoglobin result in d25_lab_report.pdf?", "13.8",
     "d25_lab_report.pdf", 1, 14,
     "Based on the search results, Arjun Menon's Haemoglobin result in"
     " d25_lab_report.pdf was **13.8 g/dL** (within the normal range of 13.0 -"
     " 17.0 g/dL).\n\nThe citation is: {c}"),
    ("What was Arjun Menon's Pus Cells result in d25_lab_report.pdf?", "1-2",
     "d25_lab_report.pdf", 3, 12,
     "The Pus Cells result in d25_lab_report.pdf for Arjun Menon was **1-2**"
     " (per high power field, hpf).\n\nCitation: {c}"),
]  # fmt: skip


def _named(file: str) -> Session:
    s = Session()
    s.names[DOC] = file
    return s


@pytest.mark.parametrize("question, value, file, page, line, answer", LONE_CITATIONS)
def test_a_value_cited_in_a_sentence_of_its_own_is_asserted(
    question, value, file, page, line, answer
):
    text = answer.format(c=f"document:{DOC}#p{page}:{line}")
    expected = Expected(value, file, page, (line, line))
    assert asserts(text, _named(file), expected, question)


@pytest.mark.parametrize(
    "answer, value",
    [
        ("Haemoglobin was **11.2 g/dL**.\n\nCitation: {c}", "10.4"),
        ("Haemoglobin was 13.0 g/dL, not 10.4.\n\nThe citation is: {c}", "10.4"),
        ("Haemoglobin was 10.4 g/dL before and 11.2 now.\n\nCitation: {c}", "11.2"),
    ],
)
def test_a_lone_citation_still_needs_the_value_given_first(answer, value):
    text = answer.format(c=f"document:{DOC}#p1:4")
    expected = Expected(value, "cbc.pdf", 1, (4, 4))
    assert not asserts(text, _named("cbc.pdf"), expected, "q")


# -------------------------------------------------------------------
# A number's sign
# -------------------------------------------------------------------
@pytest.mark.parametrize(
    "text, expected",
    [
        ("Marker -5 U/L", {"-5"}),
        ("Marker −5 U/L", {"-5"}),  # Unicode minus
        ("Marker –5 U/L", {"-5"}),  # en dash used as a minus
        ("(-0.5)", {"-0.5"}),
        ("Base excess: -2", {"-2"}),
        ("-5 at the start", {"-5"}),
        ("Range 1-6", {"1-6"}),  # a range inside one token is unchanged
        ("Range 1 - 6", {"1", "6"}),
        ("Range 1 -6", {"1", "6"}),  # after a number, a dash is a range
        ("Range 3–5", {"3", "5"}),
        ("Dated 11-04-2025", {"11-04-2025"}),
    ],
)
def test_the_tokenizer_keeps_a_minus_sign_but_not_a_range_dash(text, expected):
    from record.numbers import numbers

    assert numbers(text) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("CRP less than 0.5 mg/L", {"<0.5"}),
        ("CRP below 0.5", {"<0.5"}),
        ("eGFR greater than 90", {">90"}),
        ("eGFR above  90", {">90"}),
        ("at least 60", {"≥60"}),
        ("no more than 2", {"≤2"}),
        ("less than or equal to 3", {"≤3"}),
        ("CRP 0.5", {"0.5"}),  # no comparator, no change
        ("2 less than 5", {"2", "<5"}),
        ("below the range", set()),
    ],
)
def test_a_comparator_in_words_is_part_of_its_number(text, expected):
    from record.numbers import numbers

    assert numbers(text) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Rs. 2,748.00", {"2748.00"}),
        ("₹1,83,210.29", {"183210.29"}),
        ("183,210.29", {"183210.29"}),
        ("1,50,000 /cumm", {"150000"}),
        ("12,34,56,789", {"123456789"}),
        ("less than 1,000", {"<1000"}),
        ("a credit of -1,500.00", {"-1500.00"}),
        ("2,748.0", {"2748.0"}),  # the decimals stay as written
        ("items 1,2", {"1,2"}),  # not a grouped number: left as written
        ("items 1,2,3", {"1,2,3"}),
        ("0,123", {"0,123"}),
        ("27,48.00", {"27,48.00"}),
        ("1,8321,029", {"1,8321,029"}),
        ("1,234,56", {"1,234,56"}),
        ("2,748 and 3", {"2748", "3"}),
    ],
)
def test_commas_that_group_digits_are_not_part_of_the_number(text, expected):
    from record.numbers import numbers

    assert numbers(text) == expected


@pytest.mark.parametrize(
    "said, unknown",
    [
        ("2748.00", []),
        ("2,748.00", []),
        ("2,784.00", ["2784.00"]),
        ("27,480.00", ["27480.00"]),
        ("274,800", ["274800"]),
    ],
)
def test_an_amount_written_with_commas_is_held_to_its_lines(said, unknown):
    cite = f"document:{DOC}#p1:3"
    s = Session()
    s.add({"citations": [cite], "result": {"sum": "2748.00", "cite": cite}}, "raw")
    assert unknown_numbers("q", f"It comes to Rs. {said} ({cite}).", s) == unknown


def _comparator_session() -> Session:
    s = Session()
    s.add(
        {
            "citations": [f"document:{DOC}#p1:37"],
            "result": {
                "hits": [
                    {"text": "| CRP | < 0.5 | mg/L |", "cite": f"document:{DOC}#p1:37"}
                ]
            },
        },
        "raw",
    )
    return s


def test_a_comparator_in_words_matches_the_printed_one_and_nothing_else():
    s = _comparator_session()
    cite = f"(document:{DOC}#p1:37)"
    assert unknown_numbers("q", f"The CRP was less than 0.5 mg/L {cite}.", s) == []
    assert unknown_numbers("q", f"The CRP was < 0.5 mg/L {cite}.", s) == []
    assert unknown_numbers("q", f"The CRP was 0.5 mg/L {cite}.", s) == ["0.5"]
    assert unknown_numbers("q", f"The CRP was above 0.5 mg/L {cite}.", s) == [">0.5"]


def _signed_session() -> Session:
    s = Session()
    s.add(
        {
            "citations": [f"document:{DOC}#p1:4"],
            "result": {"items": [{"value": "-5", "cite": f"document:{DOC}#p1:4"}]},
        },
        "raw",
    )
    return s


def test_a_dropped_or_added_sign_is_an_unknown_number():
    s = _signed_session()
    assert unknown_numbers("q", f"Marker 5 U/L (document:{DOC}#p1:4)", s) == ["5"]
    assert unknown_numbers("q", f"Marker -5 U/L (document:{DOC}#p1:4)", s) == []
    assert unknown_numbers("q", f"Marker −5 U/L (document:{DOC}#p1:4)", s) == []
    assert unknown_numbers("q", f"Hb -13.2 (document:{DOC}#p1:4)", _session()) == [
        "-13.2"
    ]


def _listed_session(name: str) -> Session:
    """_session() after list_documents returned the document's file name."""
    s = _session()
    s.add(
        {
            "citations": [f"document:{DOC}"],
            "result": {
                "documents": [
                    {
                        "document_id": DOC,
                        "original_name": name,
                        "cite": f"document:{DOC}",
                    }
                ]
            },
        },
        "raw",
    )
    return s


@pytest.mark.parametrize("name", ["d13_lab_report.pdf", "report_2024-09-05.pdf"])
def test_a_returned_file_name_is_not_a_number_of_the_answer(name):
    s = _listed_session(name)
    answer = f"Hb in {name} was 13.2 (document:{DOC}#p1:4)"
    assert unknown_numbers("q", answer, s) == []
    shouted = answer.replace(name, name.upper())  # case aside
    assert unknown_numbers("q", shouted, s) == []


def test_a_file_name_no_tool_returned_keeps_its_digits():
    answer = f"Hb in d13_lab_report.pdf was 13.2 (document:{DOC}#p1:4)"
    assert unknown_numbers("q", answer, _session()) == ["d13"]
    altered = f"Hb in d14_lab_report.pdf was 13.2 (document:{DOC}#p1:4)"
    assert unknown_numbers("q", altered, _listed_session("d13_lab_report.pdf")) == [
        "d14"
    ]


def test_a_file_name_find_values_returned_is_not_a_number_of_the_answer():
    s = _session()
    s.add(
        {
            "citations": [f"document:{DOC}#p1:4"],
            "result": {
                "values": [
                    {
                        "document_id": DOC,
                        "original_name": "d25_lab_report.pdf",
                        "cite": f"document:{DOC}#p1:4",
                    }
                ]
            },
        },
        "raw",
    )
    answer = f"Hb in d25_lab_report.pdf was 13.2 (document:{DOC}#p1:4)"
    assert unknown_numbers("q", answer, s) == []
    other = f"Hb in d13_lab_report.pdf was 13.2 (document:{DOC}#p1:4)"
    assert unknown_numbers("q", other, s) == ["d13"]


def test_a_wrong_value_beside_a_returned_file_name_still_fails():
    s = _listed_session("d13_lab_report.pdf")
    answer = f"Hb in d13_lab_report.pdf was 14.1 (document:{DOC}#p1:4)"
    assert unknown_numbers("q", answer, s) == ["14.1"]


# The finance chat's live answers named the open invoice by its id, outside
# the citation; the value and line were right each time.
@pytest.mark.parametrize(
    "answer",
    [
        "The subtotal for invoice {id} was 13.2 (document:{id}#p1:4).",
        "The subtotal for the invoice the question is asked on ({id}) is 13.2"
        " (document:{id}#p1:4).",
        "The subtotal for invoice {upper} is 13.2 (document:{id}#p1:4).",
    ],
)
def test_a_returned_document_id_is_not_a_number_of_the_answer(answer):
    text = answer.format(id=DOC, upper=DOC.upper())
    assert unknown_numbers("q", text, _session()) == []


def test_a_document_id_no_tool_returned_keeps_its_digits():
    other = "22222222-2222-2222-2222-222222222222"
    answer = f"The subtotal for invoice {other} was 13.2 (document:{DOC}#p1:4)."
    assert unknown_numbers("q", answer, _session()) == [other]


def test_a_wrong_value_beside_a_returned_document_id_still_fails():
    answer = f"The subtotal for invoice {DOC} was 14.1 (document:{DOC}#p1:4)."
    assert unknown_numbers("q", answer, _session()) == ["14.1"]


@pytest.mark.parametrize(
    "answer, correct",
    [
        ("The CRP was less than 0.5 mg/L ({c}).", True),
        ("The CRP was < 0.5 mg/L ({c}).", True),
        ("The CRP was <0.5 mg/L ({c}).", True),
        ("The CRP was 0.5 mg/L ({c}).", False),  # the comparator is the value
        ("The CRP was above 0.5 mg/L ({c}).", False),
    ],
)
def test_a_qualified_value_is_correct_however_its_comparator_is_written(
    answer, correct
):
    s = _comparator_session()
    s.names[DOC] = "lab.pdf"
    expected = Expected("< 0.5", "lab.pdf", 1, (37, 37), "CRP")
    got = score("q", answer.format(c=f"document:{DOC}#p1:37"), s, expected)
    assert got.correct is correct


def test_a_folders_id_is_never_evidence_for_a_number():
    entry = {"folder_id": DOC, "name": "Meera Iyer", "cite": f"folder:{DOC}"}
    assert DOC not in _evidence(entry)


# -------------------------------------------------------------------
# A date written with its month in words
# -------------------------------------------------------------------
def _dated_session(printed: str = "") -> Session:
    """find_values' entry for one result, with the document's date."""
    cite = f"document:{DOC}#p2:15"
    entry = {"value": "148", "unit": "mg/dL", "document_date": "2024-06-14"}
    if printed:
        entry["printed_date"] = printed
    s = Session()
    s.add({"citations": [cite], "result": {"values": [{**entry, "cite": cite}]}}, "r")
    return s


@pytest.mark.parametrize(
    "when",
    ["14 Jun 2024", "14th June, 2024", "14-Jun-2024", "June 14, 2024", "14 JUN 2024"],
)
def test_the_cited_date_written_in_words_is_not_a_number_of_its_own(when):
    answer = f"148 mg/dL on {when} (document:{DOC}#p2:15)."
    assert unknown_numbers("q", answer, _dated_session()) == []


def test_a_date_in_words_matches_one_printed_in_words_too():
    answer = f"148 mg/dL on June 14, 2024 (document:{DOC}#p2:15)."
    assert unknown_numbers("q", answer, _dated_session("14-Jun-2024")) == []


@pytest.mark.parametrize(
    "answer, unknown",
    [
        ("148 mg/dL on 15 Jun 2024", ["15", "2024"]),  # a day off
        ("148 mg/dL on 14 Jun 2023", ["14", "2023"]),  # another year
        ("148 mg/dL on 14 Jul 2024", ["14", "2024"]),  # another month
        ("149 mg/dL on 14 Jun 2024", ["149"]),  # the value is still held to it
        ("148 mg/dL on 14/06/2024", ["06", "14", "2024"]),  # no month in words
    ],
)
def test_a_date_the_cited_entries_dont_give_keeps_its_numbers(answer, unknown):
    text = f"{answer} (document:{DOC}#p2:15)."
    assert unknown_numbers("q", text, _dated_session()) == unknown


def test_a_date_in_words_is_held_to_the_entries_it_cites():
    # The date is returned, but in an entry the answer doesn't cite.
    s = _dated_session()
    other = f"document:{DOC}#p1:3"
    s.add({"citations": [other], "result": {"value": "7", "cite": other}}, "r")
    answer = f"7 on 14 Jun 2024 ({other})."
    assert unknown_numbers("q", answer, s) == ["14", "2024"]


# -------------------------------------------------------------------
# A page and line written in words beside the citation that names them
# -------------------------------------------------------------------
def _lines_session() -> Session:
    """A tool returned lines 22-24 of page 1, and the value on line 23."""
    s = Session()
    s.add(
        {
            "citations": [f"document:{DOC}#p1:22-24"],
            "result": {"values": [{"value": "4.2", "cite": f"document:{DOC}#p1:23"}]},
        },
        "r",
    )
    return s


@pytest.mark.parametrize(
    "answer",
    [
        f"TSH 4.2, on line 23 of page 1 (document:{DOC}#p1:23).",
        f"TSH 4.2 (document:{DOC}#p1:23), as printed on Line 23 of Page 1.",
        f"TSH 4.2, page 1, line 23 (document:{DOC}#p1:23).",
        f"TSH 4.2, lines 22-24 of page 1 (document:{DOC}#p1:22-24).",
        f"TSH 4.2, lines 22 to 24 of page 1 (document:{DOC}#p1:22-24).",
        f"TSH 4.2, page 1, lines 23-24 (document:{DOC}#p1:22-24).",
        f"TSH 4.2, line 23 of page 1 (document:{DOC}#p1:22-24).",
    ],
)
def test_a_page_and_line_in_words_within_a_returned_citation_is_no_number(answer):
    assert unknown_numbers("q", answer, _lines_session()) == []


@pytest.mark.parametrize(
    "answer, unknown",
    [
        # a line outside the citation it quotes
        (f"TSH 4.2, line 24 of page 1 (document:{DOC}#p1:23).", ["1", "24"]),
        (f"TSH 4.2, lines 23-25 of page 1 (document:{DOC}#p1:22-24).", ["1", "23-25"]),
        # another page
        (f"TSH 4.2, line 23 of page 2 (document:{DOC}#p1:23).", ["2", "23"]),
        # a form not listed
        (f"TSH 4.2, line 23, page 1 (document:{DOC}#p1:23).", ["1", "23"]),
        (f"TSH 4.2, row 23 of page 1 (document:{DOC}#p1:23).", ["1", "23"]),
        (f"TSH 4.2, line 22-24 of page 1 (document:{DOC}#p1:22-24).", ["1", "22-24"]),
        # the value is still held to its lines
        (f"TSH 4.3, line 23 of page 1 (document:{DOC}#p1:23).", ["4.3"]),
        # a line number given as the value
        (f"TSH 23, on line 23 of page 1 (document:{DOC}#p1:23).", ["23"]),
    ],
)
def test_any_other_page_and_line_keeps_its_digits(answer, unknown):
    assert unknown_numbers("q", answer, _lines_session()) == unknown


def test_a_page_and_line_beside_a_citation_no_tool_returned_keeps_its_digits():
    # Lines 22-24 were returned; line 30 never was.
    s = _lines_session()
    answer = (
        f"TSH 4.2 (document:{DOC}#p1:23), line 30 of page 1 (document:{DOC}#p1:30)."
    )
    assert "30" in unknown_numbers("q", answer, s)


def test_a_page_and_line_with_no_citation_quoted_keeps_its_digits():
    unknown = unknown_numbers("q", "TSH 4.2, line 23 of page 1.", _lines_session())
    assert {"1", "23"} <= set(unknown)
