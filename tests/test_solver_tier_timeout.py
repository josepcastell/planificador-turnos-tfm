"""Si un tram posterior del solver s'acaba el temps sense cap solució, no
es pot perdre el calendari que ja havia trobat el tram anterior."""
from ortools.sat.python import cp_model

from src.solver.core import _solve_tiers


class _RunsOutOfTime(cp_model.CpSolver):
    """Els Solve número `failing` acaben sense solució, com quan s'esgota el temps."""

    def __init__(self, failing):
        super().__init__()
        self.calls = 0
        self.failing = set(failing)

    def Solve(self, model, *args, **kwargs):  # noqa: N802 (API de CP-SAT)
        self.calls += 1
        if self.calls in self.failing:
            self.parameters.stop_after_presolve = True
            try:
                return super().Solve(model, *args, **kwargs)
            finally:
                self.parameters.stop_after_presolve = False
        return super().Solve(model, *args, **kwargs)


def _model():
    model = cp_model.CpModel()
    x = {(p, d): model.NewBoolVar(f"x_{p}_{d}") for p in "AB" for d in range(4)}
    for d in range(4):
        model.AddExactlyOne(x["A", d], x["B", d])
    model.Add(x["A", 1] == 1)  # A fa el dia 1 (fixat)
    load_a = sum(x["A", d] for d in range(4))
    tiers = [
        ("cobertura", [(x["A", 0], 1)]),   # tram 1: A no fa el dia 0
        ("equilibri", [(load_a, 1)]),      # tram 2: A, com menys millor
    ]
    return model, x, tiers


def _calendar(solver, x):
    assert all(solver.Value(x["A", d]) + solver.Value(x["B", d]) == 1 for d in range(4))
    return [solver.Value(x["A", d]) for d in range(4)]


def test_a_tier_that_runs_out_of_time_is_retried_from_the_previous_solution():
    model, x, tiers = _model()
    solver = _RunsOutOfTime(failing={2})
    log = []
    status = _solve_tiers(model, solver, tiers, x, 10, (0.5, 0.5), 0, log.append)
    assert status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    assert solver.calls == 3  # tram 1, tram 2 (sense solució) i el segon intent
    assert _calendar(solver, x) == [0, 1, 0, 0]  # el tram 2 s'ha aplicat


def test_if_the_retry_fails_too_the_previous_calendar_is_kept():
    model, x, tiers = _model()
    solver = _RunsOutOfTime(failing={2, 3})
    log = []
    status = _solve_tiers(model, solver, tiers, x, 10, (0.5, 0.5), 0, log.append)
    assert status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    assert solver.calls == 4  # ... i la recuperació
    assert _calendar(solver, x)[:2] == [0, 1]  # el que va decidir el tram 1
    assert any("es fa servir la del tram 1" in line for line in log)


def test_without_any_solution_the_status_is_still_reported():
    model, x, tiers = _model()
    model.Add(x["A", 2] + x["B", 2] == 2)  # infactible
    status = _solve_tiers(model, cp_model.CpSolver(), tiers, x, 10, (0.5, 0.5), 0, lambda _l: None)
    assert status == cp_model.INFEASIBLE
