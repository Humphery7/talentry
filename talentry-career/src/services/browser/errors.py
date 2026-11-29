"""Errors raised by the browser tools."""


class ToolError(RuntimeError):
    """A browser action could not be completed."""


class OptionNotFound(ToolError):
    """A dropdown does not offer the requested value."""

    def __init__(self, message: str, options: list[str]) -> None:
        super().__init__(message)
        self.options = options


class SubmitBlocked(ToolError):
    """A click was refused because it looked like an application submit."""
