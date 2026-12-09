"""Input normalization and alignment for partition comparison.

Accepted input forms for each partition:

* A sequence of labels, aligned positionally: ``["a", "a", "b"]``.
* A mapping ``sample_id -> label``: ``{"x1": "a", "x2": "b"}``.
* A sequence of iterables of sample ids (explicit clusters):
  ``[{"x1", "x2"}, {"x3"}]``.  Empty clusters are allowed and contribute
  no members.  A sample listed twice inside one cluster is counted once;
  a sample listed in two different clusters is an error.

The two partitions must use compatible forms: either both positional
label sequences (equal length required) or both id-keyed forms.  For
id-keyed forms the comparison is performed on the intersection of the
sample ids; ids missing from either side are excluded from every count
and reported in the result.

A sequence whose first element is a non-string iterable is treated as
explicit clusters; anything else is treated as a label sequence.  The
form is detected from the first element so that detection stays O(1)
for very long sequences; inconsistent later elements are rejected while
the partition is consumed.
"""

from collections.abc import Mapping


class PartitionInputError(ValueError):
    """Raised when a partition cannot be parsed or two partitions misalign."""


def _is_nonstring_iterable(obj):
    if isinstance(obj, (str, bytes)):
        return False
    try:
        iter(obj)
    except TypeError:
        return False
    return True


def normalize_partition(obj, name="partition"):
    """Normalize one partition into ``("labels", list)`` or
    ``("membership", dict)`` form."""
    if isinstance(obj, Mapping):
        return ("membership", dict(obj))
    if isinstance(obj, (str, bytes)):
        raise PartitionInputError(
            f"{name}: a string is not a valid partition; "
            "pass a sequence of labels, a mapping, or clusters"
        )
    try:
        seq = list(obj)
    except TypeError as exc:
        raise PartitionInputError(
            f"{name}: expected a sequence of labels, a mapping of "
            f"sample_id -> label, or a sequence of clusters; got {type(obj).__name__}"
        ) from exc
    if not seq:
        return ("labels", [])
    if _is_nonstring_iterable(seq[0]):
        return ("membership", _clusters_to_membership(seq, name))
    return ("labels", seq)


def _clusters_to_membership(clusters, name):
    membership = {}
    for cluster_index, cluster in enumerate(clusters):
        if isinstance(cluster, (str, bytes)) or not _is_nonstring_iterable(cluster):
            raise PartitionInputError(
                f"{name}: cannot mix cluster collections and plain labels"
            )
        seen_here = set()
        for item in cluster:
            if item in seen_here:
                # Duplicate point inside one cluster: counted once.
                continue
            seen_here.add(item)
            if item in membership:
                raise PartitionInputError(
                    f"{name}: sample {item!r} appears in more than one cluster"
                )
            membership[item] = cluster_index
    return membership


def align_partitions(part_a, part_b):
    """Align two normalized partitions.

    Returns ``(labels_a, labels_b, dropped_a, dropped_b)`` where the two
    label lists are parallel and ``dropped_*`` count samples excluded
    because they were missing from the other side.
    """
    kind_a, data_a = part_a
    kind_b, data_b = part_b
    if kind_a == "labels" and kind_b == "labels":
        if len(data_a) != len(data_b):
            raise PartitionInputError(
                "positional label sequences must have equal length "
                f"(got {len(data_a)} and {len(data_b)})"
            )
        return data_a, data_b, 0, 0
    if kind_a == "membership" and kind_b == "membership":
        common = data_a.keys() & data_b.keys()
        labels_a = [data_a[key] for key in common]
        labels_b = [data_b[key] for key in common]
        dropped_a = len(data_a) - len(common)
        dropped_b = len(data_b) - len(common)
        return labels_a, labels_b, dropped_a, dropped_b
    raise PartitionInputError(
        "cannot align a positional label sequence with an id-keyed "
        "partition; use the same input form for both partitions"
    )
