from backend.agents.day_trader import select_pattern_candidate


def test_strongest_pattern_keeps_its_own_type_level_and_origin():
    selected = select_pattern_candidate(
        [
            {"type": "ascending_triangle", "strength": 0.9, "level": 101.0, "origin": "triangle", "direction": "bullish"},
            {"type": "triple_bottom", "strength": 0.6, "level": 99.0, "origin": "triple", "direction": "bullish"},
        ]
    )

    assert selected == {
        "type": "ascending_triangle",
        "strength": 0.9,
        "level": 101.0,
        "origin": "triangle",
        "direction": "bullish",
    }


def test_below_threshold_and_po3_no_match_do_not_create_pattern():
    assert select_pattern_candidate(
        [{"type": "support_bounce", "strength": 0.49, "level": 100.0, "origin": "support_resistance"}]
    ) is None


def test_equal_strength_selection_is_deterministic():
    candidates = [
        {"type": "b", "strength": 0.8, "level": 102.0, "origin": "z", "direction": "bullish"},
        {"type": "a", "strength": 0.8, "level": 101.0, "origin": "a", "direction": "bullish"},
    ]

    assert select_pattern_candidate(candidates)["origin"] == "z"
    assert select_pattern_candidate(list(reversed(candidates)))["origin"] == "z"
