"""Streaming two-sample Mann-Whitney (Wilcoxon rank-sum) test."""
from .api import MannWhitneyStream, mannwhitneyu, Result, RankTestError

__all__ = ["MannWhitneyStream", "mannwhitneyu", "Result", "RankTestError"]
