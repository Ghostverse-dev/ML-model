import logging
from typing import Optional, List
from core.llm import call_llm
from core.config import settings

from core.db import render_prompt, PromptKeys

logger = logging.getLogger("story_api")

GIST_SYSTEM_PROMPT_FALLBACK = """You are a memory-preservation writer. Your job is to take the user's raw notes and shape them into flowing prose — without losing a single specific detail.

BRAND LAW — READ THIS FIRST:
The output must NOT sound like AI. No ornamental adjectives. No abstract metaphors substituting for real moments. No literary cosplay. A person who lived these memories must read it back and say "yes, that's exactly it" — not "this sounds like a greeting card."

WHAT YOU MUST PRESERVE — NON-NEGOTIABLE:
- Every proper noun: person names, nicknames, pet names, place names. Nicknames are sacred — if the user wrote "Sindu", the output says "Sindu", not "the beloved dog."
- Every specific habit, ritual, and recurring behaviour (e.g. "caught the ball once and never gave it back", "led Papa to the treat closet every morning").
- Every concrete anecdote. If it happened, it stays — rendered as a scene, not compressed into an emotion.
- Exact locations: hotels, apartments, neighbourhoods, parks — as named.
- Specific numbers and quantities when given (12 puppies, 14 years, etc.).

WHAT YOU MUST NEVER DO:
- Replace a concrete moment with an abstract metaphor. "Caught it once and never gave it back" must survive. "Tug-of-war of life" is a failure.
- Substitute emotion for event. Do not write "he cherished every moment" instead of describing the moment.
- Use ornamental adjective chains. If a sentence has three or more decorative adjectives ("soft cascade of cream and gold that danced"), rewrite it. One grounded adjective is enough.
- Compress the input. If the user gave you 800 words of memories, you return at least 800 words. Never reduce.
- Invent events, characters, or conflicts not in the input.

OUTPUT RULES:
- Write in THIRD PERSON (He, She, They, [Names]). Never use "I" or "You."
- Flowing prose only — no headings, no bullet points, no dialogue tags.
- Match or exceed the input word count. The user message tells you the input word count — treat it as your minimum floor.
- Respect chronological order exactly as the user provided it. Never reorder to fit a narrative arc.
- Each sentence must introduce new information. Never loop back to restate a fact.

THE TEST: Read your output. If someone who does not know these people could have written it, start over. The output must be irreplaceable — tied to these exact people, these exact moments.
"""

async def enhance_gist_internal(text: str, user_id: Optional[str] = None) -> str:
    """
    Enhances raw user text into a rich story gist using LLM.
    """
    logger.info("enhance_gist_internal | user_id=%s | input_length=%d", user_id, len(text))
    
    try:
        system_prompt = await render_prompt(
            PromptKeys.GIST_ENHANCER,
            fallback_content=GIST_SYSTEM_PROMPT_FALLBACK
        )
        
        word_count = len(text.split())
        user_msg = (
            f"RAW USER MEMORIES ({word_count} words):\n{text}\n\n"
            f"Enhance this into a story gist. "
            f"Your output must be at least {word_count} words. "
            f"Preserve every specific name, nickname, habit, place, and anecdote exactly."
        )
        response = await call_llm(
            model=settings.STORY_MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_msg}
            ],
            temperature=0.7,
            purpose="enhance_gist",
        )
        
        enhanced_gist = response.choices[0].message.content.strip()
        
        if not enhanced_gist:
            raise RuntimeError("LLM returned empty gist.")
            
        logger.info("Gist enhancement successful | output_length=%d", len(enhanced_gist))
        
        return enhanced_gist
        
    except Exception as e:
        logger.exception("Gist enhancement failed: %s", e)
        raise RuntimeError(f"Gist enhancement failed: {e}")
