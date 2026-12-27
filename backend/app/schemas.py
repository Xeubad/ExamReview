"""请求/响应模型。"""

from typing import Literal

from pydantic import BaseModel, Field

QuestionType = Literal["qa", "single", "multiple", "judgment", "fill", "code"]


class OptionIn(BaseModel):
    id: str = Field(min_length=1, max_length=4, description="选项标识，如 A")
    text: str = Field(min_length=1, max_length=500, description="选项文本")


class QuestionIn(BaseModel):
    stem: str = Field(min_length=1, max_length=5000, description="题目原文")
    answer: str = Field(default="", max_length=5000, description="答案原文；选择题可留空由服务端派生")
    type: QuestionType = Field(default="qa", description="qa / single / multiple / judgment / fill / code")
    options: list[OptionIn] | None = None
    answer_ids: list[str] | None = None
    explanation: str = ""
    images: list[dict] | None = None
    tables: list[dict | str] | None = None


class QuestionOut(BaseModel):
    revision: str
    id: int
    subject_id: int
    term_id: int
    phase_id: int
    stem: str
    answer: str
    type: str
    options: list[OptionIn]
    answer_ids: list[str]
    created_at: str
    images: list[dict] = Field(default_factory=list)
    tables: list[dict | str] = Field(default_factory=list)


class ImportResult(BaseModel):
    imported: int
    skipped: int
    total: int


class CopyQuestionsIn(BaseModel):
    question_ids: list[int] = Field(min_length=1, max_length=200)
    subject_id: int
    term_id: int
    phase_id: int


class TaxonomyIn(BaseModel):
    school: str | None = Field(default=None, max_length=100)
    subject: str = Field(min_length=1, max_length=100)
    term: str = Field(min_length=1, max_length=100)
    phase: str = Field(min_length=1, max_length=100)


class TaxonomyNodeIn(BaseModel):
    kind: Literal["school", "class", "subject", "term", "phase"]
    name: str = Field(min_length=1, max_length=100)
    parent_id: int | None = None
    class_id: int | None = Field(default=None, gt=0)


class RenameIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class MoveSubjectIn(BaseModel):
    class_id: int | None = Field(gt=0)


class AnswerIn(BaseModel):
    question_id: int
    answer_ids: list[str] = Field(default_factory=list)
    is_correct: bool | None = Field(default=None, description="问答题自评；选择题忽略")


class MasteredIn(BaseModel):
    mastered: bool = True


class ReviewIn(BaseModel):
    question_id: int
    known: bool = Field(description="背题自评：True=会了，False=不会")


class FlagIn(BaseModel):
    flagged: bool = True


class CredentialsIn(BaseModel):
    name: str = Field(min_length=1, max_length=50, description="登录名字")
    password: str = Field(min_length=1, max_length=128, description="登录密码")


class RegisterIn(CredentialsIn):
    password: str = Field(min_length=6, max_length=128, description="注册密码，至少 6 位")


class SimulationIn(BaseModel):
    submission_id: str | None = Field(default=None, min_length=1, max_length=100)
    subject_id: int
    term_id: int
    phase_id: int
    question_ids: list[int] = Field(min_length=1, max_length=200)
    question_versions: dict[str, str] = Field(default_factory=dict)
    answers: dict[str, list[str]] = Field(default_factory=dict)
    text_answers: dict[str, str] = Field(default_factory=dict, description="填空题/问答题的作答文本")
    duration_seconds: int = Field(default=0, ge=0, le=86400)


class SimulationGradeIn(BaseModel):
    question_id: int
    is_correct: bool = Field(description="主观题自评：True=答对")
