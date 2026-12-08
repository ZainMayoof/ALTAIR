"""Trend projection on SYNTHETIC class maps (no real data)."""

import numpy as np
import pandas as pd
import pytest

from altair_post.satellite import projection as pj

RNG = np.random.default_rng(0)


def markov_maps(matrix, start, years, size=200):
    """SYNTHETIC: pixels follow a known transition matrix, one step per map."""
    k = len(matrix)
    maps = [RNG.choice(np.arange(1, k + 1), size=(size, size), p=start)]
    for _ in range(years - 1):
        previous = maps[-1]
        cumulative = np.cumsum(np.asarray(matrix), axis=1)[previous - 1]
        draw = RNG.random(previous.shape)[..., None]
        maps.append((draw > cumulative).sum(axis=-1) + 1)
    return [m.astype(np.uint8) for m in maps]


def test_known_transition_matrix_is_recovered():
    truth = np.array([[0.7, 0.2, 0.1], [0.0, 0.9, 0.1], [0.0, 0.05, 0.95]])
    maps = markov_maps(truth, [0.6, 0.3, 0.1], 4)
    counts = sum(pj.transition_counts(a, b, 3) for a, b in zip(maps[:-1], maps[1:]))
    assert np.allclose(pj.rates(counts), truth, atol=0.02)


def test_persistence_filter_removes_one_year_flicker():
    series = np.array([1, 1, 2, 1, 1, 3, 3, 3], np.uint8)[:, None, None]
    out = pj.persistence_filter(series, 2)[:, 0, 0]
    assert out.tolist() == [1, 1, 1, 1, 1, 3, 3, 3]


def test_persistence_filter_skips_unobserved_and_checks_last_year_backwards():
    series = np.array([0, 2, 2, 0, 4], np.uint8)[:, None, None]
    out = pj.persistence_filter(series, 2)[:, 0, 0]
    # first observation accepted; gap keeps class; last year has nothing to confirm it
    assert out.tolist() == [0, 2, 2, 2, 2]


def test_backtest_error_and_gate():
    k = 2
    fit_a = np.array([[1, 1, 1, 1]], np.uint8)
    fit_b = np.array([[1, 1, 2, 2]], np.uint8)          # half of class 1 moves each step
    check = np.array([[1, 2, 2, 2]], np.uint8)          # 25% class 1 observed after one step
    by_year = {2011: fit_a, 2016: fit_b, 2021: check}
    rows, verdict = pj.backtest(by_year, k, (2011, 2016), (2021,), 5, limit=10)
    first = next(r for r in rows if r["class_index"] == 0)
    assert first["markov_share"] == pytest.approx(0.25)
    assert first["markov_error_pts"] == pytest.approx(0)
    assert first["baseline_error_pts"] == pytest.approx(25)
    assert verdict["reliable"] and verdict["useful"]
    by_year[2021] = np.array([[1, 1, 1, 1]], np.uint8)  # reality reversed: model misses by 75
    _, bad = pj.backtest(by_year, k, (2011, 2016), (2021,), 5, limit=10)
    assert not bad["reliable"]


def test_backtest_not_measured_without_pairs():
    rows, verdict = pj.backtest({2011: np.ones((2, 2), np.uint8)}, 2, (2011, 2016), (2021,), 5, 10)
    assert rows == [] and not verdict["measured"] and not verdict["reliable"]


def test_projected_shares_sum_to_one_and_intervals_bracket():
    truth = np.array([[0.8, 0.2, 0.0], [0.0, 0.9, 0.1], [0.0, 0.0, 1.0]])
    maps = markov_maps(truth, [0.5, 0.4, 0.1], 3, size=120)
    by_year = dict(zip([2016, 2021, 2026], maps))
    pairs = [(2016, 2021), (2021, 2026)]
    counts = sum(pj.transition_counts(by_year[a], by_year[b], 3) for a, b in pairs)
    start, _ = pj.shares(by_year[2026], 3)
    for steps in (1, 2):
        projected = pj.project(start, pj.rates(counts), steps)
        assert projected.sum() == pytest.approx(1)
    blocks = pj.block_ids((120, 120), 10)
    intervals, n = pj.block_bootstrap(by_year, pairs, 2026, 3, blocks, [1, 2], 200, 1)
    assert n == 144
    low, high = intervals[2]
    middle = pj.project(start, pj.rates(counts), 2)
    assert np.all(low <= middle + 1e-9) and np.all(middle <= high + 1e-9)


def test_regroup_merges_built_and_bare():
    maps = np.array([0, 1, 2, 3, 4], np.uint8)
    assert pj.regroup(maps, pj.COARSE).tolist() == [0, 1, 2, 2, 3]


def test_horizon_must_be_whole_steps():
    assert pj.steps_between(2026, 2036, 5) == 2
    with pytest.raises(ValueError):
        pj.steps_between(2026, 2033, 5)


def test_missing_thermal_file_is_not_measured(tmp_path):
    found, reason = pj.class_temperature(tmp_path / "thermal_class_summary.csv", "bahrain_bay")
    assert found is None and reason.startswith("not measured")


def test_class_temperature_weighting(tmp_path):
    path = tmp_path / "thermal_class_summary.csv"
    rows = [{"area": "bahrain_bay", "season": "aug_oct", "epoch": "after", "class": name,
             "lst_median_c": value}
            for name, value in [("water", 35.0), ("built_up", 50.0),
                                ("bare_reclaimed", 48.0), ("vegetation", 40.0)]]
    rows.append({"area": "bahrain_bay", "season": "december", "epoch": "after",
                 "class": "water", "lst_median_c": 20.0})
    pd.DataFrame(rows).to_csv(path, index=False)
    found, reason = pj.class_temperature(path, "bahrain_bay")
    assert reason == "" and found["water"] == 35.0 and found["built-up"] == 50.0
    mix = {"water": 0.5, "built-up": 0.5, "bare/reclaimed": 0.0, "vegetation": 0.0}
    assert pj.expected_temperature(mix, found) == pytest.approx(42.5)


def test_backtest_does_not_see_the_check_years_through_the_filter():
    """SYNTHETIC: water until 2016, built-up from 2021. The 2021 change is only confirmed by
    2026, the check year, so a fair backtest must not know it when fitting up to 2021."""
    from types import SimpleNamespace
    years = [2011, 2016, 2021, 2026]
    raw = np.stack([np.full((6, 6), c, np.uint8) for c in (1, 1, 2, 2)])
    p = {"backtest": {"fit": [2011, 2021], "check": [2026]}, "step_years": 5,
         "max_backtest_error_pts": 10, "horizons": [2031], "block_m": 30,
         "bootstrap_samples": 5, "seed": 0, "persist_years": 2}
    mask = np.ones((6, 6), bool)
    grid = SimpleNamespace(resolution=30)
    filtered = pj.persistence_filter(raw, 2)
    leaky = pj.analyse_area(filtered, years, mask, pj.COARSE, p, grid)
    fair = pj.analyse_area(filtered, years, mask, pj.COARSE, p, grid, raw=raw)
    assert leaky["verdict"]["reliable"]          # it had seen 2026 through the filter
    assert not fair["verdict"]["reliable"]       # without it, the change was not foreseeable
