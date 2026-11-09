class WorkflowError(Exception):
    """A public, credential-free error safe to return through the API."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)
