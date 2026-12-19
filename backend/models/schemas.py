from pydantic import BaseModel, Field

# Snippets are a few lines of learner Python; 20k chars is generous and
# keeps a single public request from feeding the analyzer/executor a
# novel. Oversized payloads get a 422.
MAX_CODE_CHARS = 20_000


class CodeRequest(BaseModel):
    code: str = Field(max_length=MAX_CODE_CHARS)
