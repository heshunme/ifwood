"""One service-level checker interface, selected by the world's semantic profile."""

from pcw.logic import checker, history


def check(world, question, limits):
    return (history if world.uses_solver else checker).check(world, question, limits)


def verify(world, model, question, limits):
    return (history if world.uses_solver else checker).verify(world, model, question, limits)
