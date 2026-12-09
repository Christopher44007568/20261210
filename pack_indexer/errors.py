class PackIndexerError(Exception):
    """Base class for all pack indexing failures."""


class PackFormatError(PackIndexerError):
    """A pack or index violates the Git pack format."""


class ChecksumError(PackIndexerError):
    """A pack, index, or recovered object failed checksum verification."""


class DependencyError(PackIndexerError):
    """A delta base cannot be located or confirmed."""


class ChainIntegrityError(PackIndexerError):
    """A delta chain is cyclic, broken, or produces a wrong object id."""


class DuplicateObjectError(ChainIntegrityError):
    """A pack contains ambiguous duplicate object identities."""
