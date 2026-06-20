"""
Ghost Memory Questionnaire API Routes
"""
import logging
from fastapi import APIRouter, HTTPException
from core.config import settings
from typing import Optional
from fastapi import Body
from .models import (
    QA, AnswerInput, StartResponse, NextResponse,
    GistInput, GistResponse, QuestionnaireState,
    GistBlendInput, GistBlendResponse,
    PreQuestionStartResponse, PreQuestionNextRequest, PreQuestionNextResponse,
    PreQuestionFinalizeRequest, PreQuestionFinalizeResponse,
    StartInput, PovOption, PovOptionsResponse,
)
from .service import (
    generate_next_question, generate_gist, regenerate_gist, blend_memory_into_gist,
    get_q1_chips, get_q2_chips, get_q3_chips, generate_dynamic_first_question,
    get_pov_options,
)
from utils.moderation import check_text_safety

logger = logging.getLogger("story_api")
router = APIRouter(prefix="/api/questionnaire", tags=["Questionnaire"])

SYSTEM_MESSAGE = "Let's begin your memory journey!"
INTERVIEWER_ROLE = "Ghost"
USER_ROLE = "You"
FIRST_QUESTION = "Hey, tell me about someone, somewhere, or a moment you find yourself returning to. It doesn't have to be anything significant—just something that's been quietly lingering in your thoughts."
WEB_TRACKING_MESSAGE = "The Beautiful gist has been crafted."

def build_chat(conversation, include_tracking=False):
    chat = [("System", SYSTEM_MESSAGE)]
    for qa in conversation:
        if qa.question:
            chat.append((INTERVIEWER_ROLE, qa.question))
        if qa.answer:
            chat.append((USER_ROLE, qa.answer))
    
    if include_tracking:
        chat.append((None, WEB_TRACKING_MESSAGE))
    return chat

@router.post("/start", response_model=StartResponse)
async def start_questionnaire(data: Optional[StartInput] = Body(None)):
    """Initialize a new Ghost Memory questionnaire.
    If 'dynamic_first_question' is provided in the body (from /pre-questions/finalize),
    it replaces the static FIRST_QUESTION for a personalized Memory Explorer opener.
    Pass 'voice_mode' to set the POV for all generated stories.
    """
    logger.info("Start Ghost questionnaire called")
    first_question = (
        data.dynamic_first_question
        if data and data.dynamic_first_question
        else FIRST_QUESTION
    )
    first = QA(question=first_question, answer="")
    state = QuestionnaireState(conversation=[first])
    chat = build_chat(state.conversation)
    logger.info("Start Ghost questionnaire completed | dynamic=%s", bool(data and data.dynamic_first_question))
    return {"chat": chat, "state": state}

# ─────────────────────────────────────────────
# Pre-Questionnaire Endpoints (Q1 / Q2 / Q3)
# ─────────────────────────────────────────────

@router.post("/pre-questions/start", response_model=PreQuestionStartResponse)
async def pre_questions_start():
    """Return Q1 ('Who is this story about?') with its static default chip options."""
    logger.info("Pre-questions start called")
    return PreQuestionStartResponse(
        question="Who is this story about?",
        chips=get_q1_chips(),
        allow_custom=True,
    )


@router.post("/pre-questions/next", response_model=PreQuestionNextResponse)
async def pre_questions_next(data: PreQuestionNextRequest):
    """Generate chips for Q2 or Q3 dynamically.
    - If q1_answer + q2_answer are both provided → returns Q3 chips (based on Q1 + Q2)
    """
    await check_text_safety(data.q1_answer)
    await check_text_safety(data.q2_answer)
    
    q1_normalized = data.q1_answer.strip().lower()
    is_self = q1_normalized == "myself"
    is_pet = q1_normalized == "my pet"

    if not data.q2_answer or data.q2_answer == "string":
        # Q2: chips based on Q1 answer
        logger.info("Pre-questions next: generating Q2 chips | q1=%s", data.q1_answer)
        try:
            chips = await get_q2_chips(data.q1_answer)
        except Exception:
            logger.exception("Q2 chip generation failed")
            raise HTTPException(status_code=503, detail="Chip generation failed. Please try again.")
        q2_question = (
            "How would you describe your relationship with yourself?" if is_self else
            "How would you describe your bond with them?" if is_pet else
            "How would you describe your relationship with them?"
        )
        return PreQuestionNextResponse(question=q2_question, chips=chips, allow_custom=True)
    else:
        # Q3: chips based on Q1 + Q2 answers
        logger.info("Pre-questions next: generating Q3 chips | q1=%s | q2=%s", data.q1_answer, data.q2_answer)
        try:
            chips = await get_q3_chips(data.q1_answer, data.q2_answer)
        except Exception:
            logger.exception("Q3 chip generation failed")
            raise HTTPException(status_code=503, detail="Chip generation failed. Please try again.")
        q3_question = (
            "What feeling should stay with you long after it ends?" if is_self else
            "What feeling do you want to hold onto about them?" if is_pet else
            "What feeling should stay with them long after it ends?"
        )
        return PreQuestionNextResponse(question=q3_question, chips=chips, allow_custom=True)



@router.get("/pre-questions/pov", response_model=PovOptionsResponse)
async def pre_questions_pov():
    """Return the 4 POV/voice mode options."""
    options = [PovOption(**o) for o in get_pov_options()]
    return PovOptionsResponse(options=options, recommended="📖  Story Mode")


@router.post("/pre-questions/finalize", response_model=PreQuestionFinalizeResponse)
async def pre_questions_finalize(data: PreQuestionFinalizeRequest):
    """Generate a personalized Memory Explorer opening question from all 3 pre-questionnaire answers.
    Pass the returned 'dynamic_first_question' to the /start endpoint body.
    """
    await check_text_safety(data.q1_answer)
    await check_text_safety(data.q2_answer)
    await check_text_safety(data.q3_answer)
    
    logger.info("Pre-questions finalize called | q1=%s | q2=%s | q3=%s",
                data.q1_answer, data.q2_answer, data.q3_answer)
    try:
        dynamic_question = await generate_dynamic_first_question(
            data.q1_answer, data.q2_answer, data.q3_answer
        )
    except Exception:
        logger.exception("Dynamic first question generation failed")
        raise HTTPException(status_code=503, detail="Question generation failed. Please try again.")
    logger.info("Dynamic first question generated: %s", dynamic_question[:80])
    return PreQuestionFinalizeResponse(dynamic_first_question=dynamic_question)


# ─────────────────────────────────────────────
# Main Questionnaire Endpoints
# ─────────────────────────────────────────────

@router.post("/next", response_model=NextResponse)
async def next_question(data: AnswerInput):
    """Record answer and generate next ghost question"""
    logger.info("Next ghost question request received.")
    await check_text_safety(data.answer)
    state = data.state
    
    if len(state.conversation) == 0:
        state.conversation.append(QA(question=FIRST_QUESTION, answer=""))

    # Store the user's answer in the latest QA pair
    state.conversation[-1].answer = data.answer

    # Stop after hard limit is reached (safety backup)
    if state.prompt_count >= 15:
        logger.info("Ghost Questionnaire reached safety limit | count=%s", state.prompt_count)
        return {
            "chat": build_chat(state.conversation),
            "state": state,
            "ready_for_gist": True,
            "stop_reason": "question_limit_reached",
            "message": "You have completed the questionnaire. Please proceed to generate the draft."
        }

    # Generate next question via Ghost
    try:
        state.prompt_count += 1
        clean_message, updated_state, force_draft = await generate_next_question(state, data.answer)
        
        if not force_draft:
            # Append the new question to the conversation state
            updated_state.conversation.append(QA(question=clean_message, answer=""))
        else:
            # Append the story draft as the final question if it's ready
            updated_state.conversation.append(QA(question=clean_message, answer=""))
            
        return NextResponse(
            chat=build_chat(updated_state.conversation, include_tracking=force_draft),
            state=updated_state,
            ready_for_gist=force_draft,
            message=WEB_TRACKING_MESSAGE if force_draft else clean_message
        )
    except Exception as e:
        logger.exception("Error in next ghost question")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/gist", response_model=GistResponse)
async def create_gist(req: GistInput):
    """Generate or regenerate memory story draft (gist) from Ghost"""
    logger.info("Processing ghost gist")
    await check_text_safety(req.extra_memory)
    try:
        if req.extra_memory:
            # Re-generate with new memory
            story_text, updated_state = await regenerate_gist(
                state=req.state,
                extra_memory=req.extra_memory
            )
            # Add a record of the extra memory to conversation for history
            note = f"✏️ Added: {req.extra_memory}"
            updated_state.conversation.append(QA(question=None, answer=note))
        else:
            # Initial generation
            story_text = await generate_gist(req.state)
            updated_state = req.state

        return GistResponse(
            user_id=req.user_id,
            genres=[req.genre],
            gist=story_text,
            chat=[(qa.question, qa.answer) for qa in updated_state.conversation],
            state=updated_state
        )
    except Exception as e:
        logger.exception("Error in generating/regenerating ghost gist")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/memory", response_model=GistBlendResponse)
async def blend_gist(data: GistBlendInput):
    """
    Update a story draft (gist) by blending in a new memory.
    """
    logger.info("Blending memory into gist")
    await check_text_safety(data.memory)
    try:
        updated_gist = await blend_memory_into_gist(data.gist, data.memory)
        return {"gist": updated_gist}
    except Exception as e:
        logger.exception("Error in blending memory into gist")
        raise HTTPException(status_code=500, detail=str(e))
