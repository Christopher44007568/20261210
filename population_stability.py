"""Convenience top-level alias for the ``psi`` package.

The canonical package is :mod:`psi`; this module re-exports the full public
API under the component's full concept name, so callers can write::

    from population_stability import PopulationStabilityIndex, psi_score

Every name listed in :data:`psi.__all__` is available here, including the
``PopulationStability*`` / ``PSI*`` / ``calculate_psi`` aliases.
"""

from psi import *  # noqa: F401,F403
from psi import __version__  # noqa: F401
from psi import __all__ as _PSI_ALL

__all__ = list(_PSI_ALL)
