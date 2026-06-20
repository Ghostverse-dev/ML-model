"""
Ghost Memory Questionnaire Pydantic Models
"""
from pydantic import BaseModel, Field
from typing import List, Tuple, Optional, Dict

class QA(BaseModel):
    question: Optional[str] = None
    answer: Optional[str] = None

class MemoryState(BaseModel):
    # ── Global entity memory (accumulate-only) ──
    people: List[str] = Field(default_factory=list)
    character_genders: Dict[str, str] = Field(default_factory=dict)
    events: List[str] = Field(default_factory=list)
    callbacks: List[str] = Field(default_factory=list)
    emotional_beats: List[str] = Field(default_factory=list)
    personality_traits: List[str] = Field(default_factory=list)
    inside_jokes: List[str] = Field(default_factory=list)
    turning_points: List[str] = Field(default_factory=list)
    recurring_patterns: List[str] = Field(default_factory=list)
    explored_angles: List[str] = Field(default_factory=list)
    explored_topics: List[str] = Field(default_factory=list)
    
    # ── Conversational state ──
    last_angle: str = ""
    last_move: str = ""
    momentum: str = "building"
    social_energy: str = ""
    turn_count: int = 0
    story_ready: bool = False
    
    # ── Scene state (resets with scene) ──
    current_scene_id: str = ""
    scene_turn_count: int = 0
    scene_people_seen: List[str] = Field(default_factory=list)
    
    # ── Computed externally, never overwritten by LLM ──
    emergence_pressure: float = 0.0
    winding_down: bool = False
    consecutive_low_info_turns: int = 0
    closure_signal_strength: float = 0.0
    closure_signal_history: List[float] = Field(default_factory=list)
    story_sufficiency: float = 0.0
    winding_down_turns: int = 0
    reaction_decay: int = 0

class QuestionnaireState(BaseModel):
    conversation: List[QA]
    memory_state: MemoryState = Field(default_factory=MemoryState)
    prompt_count: int = 0
    context_notes: List[str] = Field(default_factory=list)
    manual_memories: List[str] = Field(default_factory=list)
    pre_gist_prompted: bool = False

class AnswerInput(BaseModel):
    state: QuestionnaireState
    answer: str

class StartResponse(BaseModel):
    chat: List[Tuple[Optional[str], str]]
    state: QuestionnaireState

class NextResponse(BaseModel):
    chat: List[Tuple[Optional[str], str]]
    state: QuestionnaireState
    ready_for_gist: bool = False
    stop_reason: Optional[str] = None
    message: Optional[str] = None

class GistInput(BaseModel):
    user_id: Optional[str] = None
    state: QuestionnaireState
    genre: str = "Family"
    extra_memory: Optional[str] = None

class GistResponse(BaseModel):
    user_id: Optional[str] = None
    genres: List[str]
    gist: str
    chat: List[Tuple[Optional[str], str]]
    state: QuestionnaireState

class GistPreviewRequest(BaseModel):
    user_id: Optional[str] = None
    genres: List[str]
    gist: str

class GistBlendInput(BaseModel):
    gist: str
    memory: str

class GistBlendResponse(BaseModel):
    gist: str


# ─────────────────────────────────────────────
# Pre-Questionnaire Models (Q1 / Q2 / Q3)
# ─────────────────────────────────────────────

class PreQuestionStartResponse(BaseModel):
    """Response for the first pre-question (Q1: Who is this story about?)"""
    question: str
    chips: List[str]
    allow_custom: bool = True


class PreQuestionNextRequest(BaseModel):
    """Request to get chips for Q2 (no q2_answer) or Q3 (q2_answer provided)"""
    q1_answer: str
    q2_answer: Optional[str] = None    # absent → returns Q2 chips; present → returns Q3 chips


class PreQuestionNextResponse(BaseModel):
    """Response containing the next question text + dynamically generated chips"""
    question: str
    chips: List[str]
    allow_custom: bool = True


class PreQuestionFinalizeRequest(BaseModel):
    """All three pre-question answers — used to generate the dynamic Memory Explorer opener"""
    q1_answer: str
    q2_answer: str
    q3_answer: str


class PreQuestionFinalizeResponse(BaseModel):
    """The personalized first question for the Memory Explorer (replaces static FIRST_QUESTION)"""
    dynamic_first_question: str


class StartInput(BaseModel):
    """Optional body for /start — if provided, uses dynamic_first_question instead of the static one"""
    dynamic_first_question: Optional[str] = None


class PovOption(BaseModel):
    key: str
    desc: str
    example: str
    use_for: str


class PovOptionsResponse(BaseModel):
    options: List[PovOption]
    recommended: str

