"""Tests unitaris per als helpers del solver."""

import pandas as pd
import pytest
from ortools.sat.python import cp_model
from src.solver import (
    _add_unavailability_constraints,
    _usable_preassignments,
    _stability_by_slot,
    _prepare_reductions_df,
)
from src.solver.objectives_balance import _apportion_by_capacity
from src.solver.preprocessing import _add_missing_slots_from_preassignments
from src.solver.normalize import _norm_set


class TestUsablePreassignments:
    def test_empty_df_passes(self):
        df, warnings = _usable_preassignments(pd.DataFrame(), ["P1", "P2"], [])
        assert df.empty and warnings == []

    def test_raises_on_missing_columns(self):
        df = pd.DataFrame({"professional_id": ["P1"], "day": ["2026-01-01"]})
        with pytest.raises(ValueError, match="missing required columns"):
            _usable_preassignments(df, ["P1"], [])

    def test_unknown_professional_is_dropped_with_a_warning(self):
        # Sessions antigues: abans aturava tota la generació (ValueError).
        df = pd.DataFrame({
            "professional_id": ["DESCONEGUT"],
            "day": ["2026-01-01"],
            "slot_id": ["RM_A"],
            "fixed": [1],
        })
        kept, warnings = _usable_preassignments(df, ["P1", "P2"], [])
        assert kept.empty
        assert len(warnings) == 1 and "DESCONEGUT" in warnings[0]

    def test_blocked_shift_is_dropped_with_a_warning(self):
        sk = ("2026-12-14", "MATI", "TIPUS_A_1", "PRESENCIAL", "NORMAL", 1)
        df = pd.DataFrame({
            "professional_id": ["FA"], "day": ["2026-12-14"], "franja": ["MATI"],
            "slot_id": ["TIPUS_A_1"], "presentiality": ["PRESENCIAL"],
            "work_mode": ["NORMAL"], "fixed": [1],
        })
        unav = pd.DataFrame({
            "professional_id": ["FA"], "day": ["2026-12-14"], "franja": ["MATI"],
            "presentiality": [""], "reason": ["blocked_shift"],
        })
        kept, warnings = _usable_preassignments(df, ["FA"], [sk], unavailability_df=unav)
        assert kept.empty
        assert "no està disponible" in warnings[0]

    def test_non_fixed_rows_ignored(self):
        df = pd.DataFrame({
            "professional_id": ["DESCONEGUT"],
            "day": ["2026-01-01"],
            "slot_id": ["RM_A"],
            "fixed": [0],
        })
        # fixed=0 → no valida professional ni slot
        kept, warnings = _usable_preassignments(df, ["P1"], [])
        assert len(kept) == 1 and warnings == []


class TestMissingSlotsFromPreassignments:
    def _pre(self, day, slot):
        return pd.DataFrame({
            "professional_id": ["FA"], "day": [day], "franja": ["MATI"],
            "slot_id": [slot], "presentiality": ["PRESENCIAL"],
            "work_mode": ["NORMAL"], "fixed": [1],
        })

    def _slots(self):
        return pd.DataFrame({
            "day": ["2026-12-07"], "franja": ["MATI"], "slot_id": ["TIPUS_A_1"],
            "presentiality": ["PRESENCIAL"], "work_mode": ["NORMAL"], "position": [1],
        })

    def test_no_activity_on_a_day_without_calendar(self):
        # Dia marcat festiu després de fer la preassignació: no té franges.
        out = _add_missing_slots_from_preassignments(
            self._slots(), self._pre("2026-12-08", "TIPUS_A_1"))
        assert list(out["day"]) == ["2026-12-07"]

    def test_an_activity_removed_from_that_day_does_not_come_back(self):
        out = _add_missing_slots_from_preassignments(
            self._slots(), self._pre("2026-12-07", "TIPUS_Z_9"))
        assert list(out["slot_id"]) == ["TIPUS_A_1"]

    def test_another_position_of_that_days_activity_is_added(self):
        pre = self._pre("2026-12-07", "TIPUS_A_1")
        pre["franja"] = "TARDA"
        out = _add_missing_slots_from_preassignments(self._slots(), pre)
        assert sorted(out["franja"]) == ["MATI", "TARDA"]


class TestStabilityBySlot:
    def test_empty_returns_empty(self):
        result = _stability_by_slot(None, ["P1"], [])
        assert result == {}

    def test_empty_df_returns_empty(self):
        result = _stability_by_slot(pd.DataFrame(), ["P1"], [])
        assert result == {}

    def test_missing_required_columns_returns_empty(self):
        df = pd.DataFrame({"day": ["2026-01-01"]})
        result = _stability_by_slot(df, ["P1"], [])
        assert result == {}

    def test_maps_slot_to_professional(self):
        sk = ("2026-01-06", "MATI", "RM_A", "PRESENCIAL", "NORMAL", 1)
        df = pd.DataFrame({
            "day": ["2026-01-06"],
            "slot_id": ["RM_A"],
            "professional": ["P1"],
            "franja": ["MATI"],
            "presentiality": ["PRESENCIAL"],
            "work_mode": ["NORMAL"],
        })
        result = _stability_by_slot(df, ["P1", "P2"], [sk])
        assert result.get(sk) == "P1"

    def test_ignores_unknown_professional(self):
        sk = ("2026-01-06", "MATI", "RM_A", "PRESENCIAL", "NORMAL", 1)
        df = pd.DataFrame({
            "day": ["2026-01-06"],
            "slot_id": ["RM_A"],
            "professional": ["DESCONEGUT"],
            "franja": ["MATI"],
            "presentiality": ["PRESENCIAL"],
            "work_mode": ["NORMAL"],
        })
        result = _stability_by_slot(df, ["P1"], [sk])
        assert sk not in result


class TestPrepareReductionsDf:
    def test_empty_input_returns_correct_columns(self):
        result = _prepare_reductions_df(None, [])
        assert list(result.columns) == ["professional_id", "start_day", "end_day", "reduction_pct"]
        assert result.empty

    def test_clips_reduction_to_100(self):
        df = pd.DataFrame({
            "professional_id": ["P1"],
            "start_day": ["2026-01-01"],
            "end_day": ["2026-01-31"],
            "reduction_pct": [150],
        })
        result = _prepare_reductions_df(df, ["P1"])
        assert result.iloc[0]["reduction_pct"] == 100

    def test_filters_unknown_professionals(self):
        df = pd.DataFrame({
            "professional_id": ["DESCONEGUT"],
            "start_day": ["2026-01-01"],
            "end_day": ["2026-01-31"],
            "reduction_pct": [50],
        })
        result = _prepare_reductions_df(df, ["P1"])
        assert result.empty


class TestAddUnavailabilityConstraints:
    def test_empty_df_is_noop(self):
        model = cp_model.CpModel()
        _add_unavailability_constraints(model, {}, [], pd.DataFrame())

    def test_missing_columns_raises(self):
        model = cp_model.CpModel()
        df = pd.DataFrame({"professional_id": ["P1"]})
        with pytest.raises(ValueError, match="missing required columns"):
            _add_unavailability_constraints(model, {}, [], df)

    def test_blocks_only_matching_day(self):
        model = cp_model.CpModel()
        sk_match = ("2026-01-06", "MATI", "RM_A", "PRESENCIAL", "NORMAL", 1)
        sk_other = ("2026-01-07", "MATI", "RM_A", "PRESENCIAL", "NORMAL", 1)
        x = {
            ("P1", sk_match): model.NewBoolVar("x_match"),
            ("P1", sk_other): model.NewBoolVar("x_other"),
        }
        df = pd.DataFrame({"professional_id": ["P1"], "day": ["2026-01-06"]})

        _add_unavailability_constraints(model, x, [sk_match, sk_other], df)

        solver = cp_model.CpSolver()
        assert solver.Solve(model) == cp_model.OPTIMAL
        assert solver.Value(x[("P1", sk_match)]) == 0
        # The other-day variable is unconstrained → solver may pick either value.


class TestApportionByCapacity:
    def test_empty_or_nonpositive_returns_empty(self):
        assert _apportion_by_capacity(10, [], {}) == {}
        assert _apportion_by_capacity(0, ["A", "B"], {"A": 100, "B": 100}) == {}
        assert _apportion_by_capacity(-3, ["A"], {"A": 100}) == {}

    def test_zero_capacity_returns_empty(self):
        assert _apportion_by_capacity(5, ["A", "B"], {"A": 0, "B": 0}) == {}

    def test_sum_equals_total_and_balanced(self):
        t = _apportion_by_capacity(10, ["A", "B", "C"], {"A": 100, "B": 100, "C": 100})
        assert sum(t.values()) == 10
        assert max(t.values()) - min(t.values()) <= 1

    def test_proportional_to_capacity(self):
        t = _apportion_by_capacity(9, ["A", "B"], {"A": 200, "B": 100})
        assert sum(t.values()) == 9
        assert t["A"] > t["B"]

    def test_largest_remainder_favours_higher_capacity(self):
        t = _apportion_by_capacity(4, ["A", "B", "C"], {"A": 100, "B": 100, "C": 100})
        assert sum(t.values()) == 4
        assert sorted(t.values()) == [1, 1, 2]

    def test_deterministic(self):
        args = (7, ["A", "B", "C"], {"A": 100, "B": 80, "C": 60})
        assert _apportion_by_capacity(*args) == _apportion_by_capacity(*args)


class TestNormSet:
    def test_none_returns_empty(self):
        assert _norm_set(None) == set()
        assert _norm_set([]) == set()

    def test_strip_and_upper(self):
        assert _norm_set([" rm_a ", "Tc3", "ACT X"]) == {"RM_A", "TC3", "ACT X"}

    def test_dedup(self):
        assert _norm_set(["a", "A", " a "]) == {"A"}
