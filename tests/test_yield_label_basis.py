"""#87: yield and sample-size labels say what they are based on."""
from __future__ import annotations

import asyncio
from unittest.mock import patch

import test_app_yield as yield_data


def test_notes_state_thresholds_and_sample_rules():
    from property_app.formatting import yield_label_notes

    notes = yield_label_notes(sale_count=49, rental_count=25,
                              requested_radius=0.5, rental_radius=0.5)
    assert len(notes) == 2
    assert "6" in notes[0] and "4" in notes[0] and "not a recommendation" in notes[0]
    assert "49" in notes[1] and "25" in notes[1]
    assert "at least 5" in notes[1] and "at least 2" in notes[1]
    assert "how recent" in notes[1]


def test_widened_radius_is_mentioned_only_when_it_widened():
    from property_app.formatting import yield_label_notes

    notes = yield_label_notes(sale_count=10, rental_count=3,
                              requested_radius=0.5, rental_radius=3.0)
    assert len(notes) == 3
    assert "3.0" in notes[2] or "3 mi" in notes[2]


def test_thresholds_come_from_property_core():
    from property_core import interpret

    assert interpret.STRONG_YIELD_PCT == 6.0
    assert interpret.AVERAGE_YIELD_PCT == 4.0
    assert interpret.MIN_GOOD_SAMPLE == 5
    assert interpret.MIN_LOW_SAMPLE == 2
    assert interpret.classify_yield(6.0) == "strong"
    assert interpret.classify_yield(4.0) == "average"
    assert interpret.classify_yield(3.9) == "weak"


def test_sample_badge_names_what_it_measures():
    from property_app.formatting import sample_label

    assert sample_label("good") == "Sample: good"


def test_yield_dashboard_shows_the_basis():
    from property_app.dashboards.yield_view import yield_dashboard

    with patch("property_app.dashboards.yield_view._fetch_yield",
               return_value=yield_data.MOCK_YIELD_DATA):
        result = asyncio.run(yield_dashboard(postcode="NG1 1AA"))

    text = result.content[0].text
    assert "sample size:" in text and "BASIS:" in text
    tree = str(result.structured_content)
    assert "Sample: " in tree and "not a recommendation" in tree
