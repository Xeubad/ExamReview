"""请求/响应模型。题库极简：只有题目和答案。"""

from pydantic import BaseModel, Field


class QuestionIn(BaseModel):
    stem: str = Field(min_length=1, description="题目原文")
    answer: str = Field(min_length=1, description="答案原文")


class QuestionOut(QuestionIn):
    id: int
    subject_id: int
    term_id: int
    phase_id: int
    created_at: str


class ImportResult(BaseModel):
    imported: int
    skipped: int
    total: int


class TaxonomyIn(BaseModel):
    subject: str = Field(min_length=1, max_length=100)
    term: str = Field(min_length=1, max_length=100)
    phase: str = Field(min_length=1, max_length=100)
