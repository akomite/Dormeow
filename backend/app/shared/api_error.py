class ApiError(Exception):
    def __init__(
        self, code: str, *, field_name: str | None = None, details: dict | None = None
    ):
        super().__init__(code)
        self.code = code
        self.field_name = field_name
        self.details = details
