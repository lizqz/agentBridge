"""User-facing errors for the isolated project distiller."""


class DistillationError(RuntimeError):
    """Base class for failures that must be shown to the web user."""


class ArchiveValidationError(DistillationError):
    """The uploaded archive is invalid or unsafe."""


class DependsEnvironmentError(DistillationError):
    """Java or the Depends CLI is missing or unusable."""


class DependsExecutionError(DistillationError):
    """The Depends process failed or timed out."""


class DependsOutputError(DistillationError):
    """Depends returned missing, malformed, or incomplete output."""


class ContractValidationError(DistillationError):
    """A generated template or blueprint violates its formal contract."""
