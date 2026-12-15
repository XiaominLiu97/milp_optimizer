"""Checked full incumbent injection; never fixes variables or replaces solving."""
import math


def offer_initial_solution(model, values):
    """Offer values for the current ORIGINAL model before optimize().

    Caller owns provenance and any mapping to a separate reference model. A
    rejected/missing start leaves the model available for normal cold solving.
    """
    if values is None:
        return {'accepted':False,'reason':'no_start'}
    if int(model.getStage())!=1:
        raise ValueError('Initial solution must be offered before transformation')
    variables=model.getVars(transformed=False)
    names={v.name for v in variables}
    if len(names)!=len(variables):
        raise ValueError('Original variables must have unique names')
    if not isinstance(values,dict) or set(values)!=names:
        return {'accepted':False,'reason':'variable_names_do_not_match'}
    if any(type(v) not in (int,float) or not math.isfinite(v) for v in values.values()):
        return {'accepted':False,'reason':'nonfinite_or_nonnumeric_value'}
    solution=model.createOrigSol()
    try:
        for var in variables:model.setSolVal(solution,var,values[var.name])
        feasible=model.checkSol(solution,printreason=False,completely=True,checkbounds=True,
            checkintegrality=True,checklprows=True,original=True)
        if not feasible:
            return {'accepted':False,'reason':'infeasible_for_current_model'}
        objective=float(model.getSolObjVal(solution,original=True))
        accepted=bool(model.addSol(solution,free=False))
        return {'accepted':accepted,'reason':'stored' if accepted else 'not_stored','objective':objective}
    finally:
        model.freeSol(solution)
