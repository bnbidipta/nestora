from backend.app.services.llm import keyword_extract


def test_counts_floors_and_budget():
    f = keyword_extract("Me, my wife, two kids and my mother. Two floors, a car. Budget about 60 lakh.")["fields"]
    assert (f["kids"], f["floors_wanted"], f["budget_inr"]) == (2, 2, 6e6)
    g = keyword_extract("G+2 house, 3 children, 1.2 crore")["fields"]
    assert (g["kids"], g["floors_wanted"], g["budget_inr"]) == (3, 3, 1.2e7)
