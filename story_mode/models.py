"""
models.py — Pydantic v2 schemas, split cleanly between Quick Mode and Bedtime Mode.
"""

from pydantic import BaseModel, Field, field_validator, model_validator


def _clean_text(value: str | None) -> str:
    return (value or "").strip()


def _clean_name_list(value: str | list[str] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        raw_items = value
    else:
        raw_items = [part for part in value.split(",")]

    names: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        name = _clean_text(str(item))
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        names.append(name)
    return names


def _validate_quick_identity_fields(
    occasion: str,
    occasion_date: str,
    recipient_name: str | list[str],
    author_name: str,
) -> tuple[str, str, str, str]:
    from story_mode.config import settings

    occasion = _clean_text(occasion)
    occasion_date = _clean_text(occasion_date)
    recipient_names = _clean_name_list(recipient_name)
    recipient_name = ", ".join(recipient_names)
    author_name = _clean_text(author_name)

    if not recipient_names:
        raise ValueError(
            "recipient_name is required in Quick Mode so the story is mapped to a real person."
        )
    if not author_name:
        raise ValueError(
            "author_name is required in Quick Mode so we know who is writing the story."
        )

    meta = settings.DATE_BOUND_OCCASIONS.get(occasion)
    if meta and not occasion_date:
        raise ValueError(
            f"occasion_date is required for {occasion}. Ask the user for {meta['date_label']}."
        )

    return occasion, occasion_date, recipient_name, author_name


# ═══════════════════════════════════════════════════════════════════════════════
# SHARED
# ═══════════════════════════════════════════════════════════════════════════════

class ChipsResponse(BaseModel):
    chips: list[str]
    source: str = Field("ai", description="'ai' = GPT-4o-mini generated | 'fallback' = static backup")


class StoryPage(BaseModel):
    page: int
    title: str
    text: str
    image_prompt: str

class StoryPagesResponse(BaseModel):
    pages: list[StoryPage]


# ═══════════════════════════════════════════════════════════════════════════════
# QUICK MODE — Personalized emotional storybook
# ═══════════════════════════════════════════════════════════════════════════════

# ── Chip requests (Steps 2, 4, 5, 6, 7, 8) ───────────────────────────────────

class QuickQ2ChipsRequest(BaseModel):
    """Step 2 — Why are you making this story? (triggered after Q1 is selected)"""
    q1: str = Field(..., description="Who the story is for — from /quick/who-choices")
    audience: str = Field(..., description="Audience preset — from /quick/audience-presets")
    occasion: str = Field("", description="Occasion label — from /quick/occasions (optional)")

class QuickQ4ChipsRequest(BaseModel):
    """Step 4 — Emotional tone (triggered after Q2 is selected)"""
    q1: str
    q2: str = Field(..., description="Reason chip selected in Step 2")
    audience: str
    occasion: str = ""

class QuickQ5ChipsRequest(BaseModel):
    """Step 5 — Real-life setting (triggered after Q4 is selected)"""
    q1: str
    q2: str
    q4: str = Field(..., description="Tone chip selected in Step 4")
    occasion: str = ""
    audience: str = ""

class QuickQ6ChipsRequest(BaseModel):
    """Step 6 — Personality quirks (triggered after Q4, in parallel with Q5)"""
    q1: str
    q2: str
    q4: str
    q5: str = Field("", description="Setting chip selected in Step 5 (optional, for context)")
    audience: str = ""
    occasion: str = ""

class QuickQ7ChipsRequest(BaseModel):
    """Step 7 — Inner journey (triggered after Q5 is selected)"""
    q1: str
    q2: str
    q4: str
    q5: str = Field(..., description="Setting chip selected in Step 5")
    audience: str = ""
    occasion: str = ""

class QuickQ8ChipsRequest(BaseModel):
    """Step 8 — How it ends (triggered after Q7 is selected)"""
    q1: str
    q2: str
    q4: str
    q5: str = Field("", description="Setting chip selected in Step 5")
    q7: str = Field(..., description="Journey chip selected in Step 7")
    audience: str = ""
    occasion: str = ""


class QuickChipsBatchRequest(BaseModel):
    """Batch-generate chips for multiple steps in a single round-trip."""
    q1: str = Field(..., description="Who the story is for")
    q2: str = Field("", description="Reason (needed for Q4+)")
    q4: str = Field("", description="Tone (needed for Q5+)")
    q5: str = Field("", description="Setting (needed for Q6/Q7+)")
    q7: str = Field("", description="Journey (needed for Q8)")
    audience: str = ""
    occasion: str = ""
    steps: list[int] = Field(
        default=[2, 4, 5, 6, 7, 8],
        description="Which chip steps to generate. Subset of [2,4,5,6,7,8].",
    )


class QuickChipsBatchResponse(BaseModel):
    q2: list[str] | None = None
    q4: list[str] | None = None
    q5: list[str] | None = None
    q6: list[str] | None = None
    q7: list[str] | None = None
    q8: list[str] | None = None


# ── Character (Step 10) — real uploaded photos ───────────────────────────────

class QuickCharacter(BaseModel):
    name: str = Field(..., description="Character name")
    role: str = Field(
        "Hero",
        description="Character role — Hero, Sidekick, Mentor, Villain, Comic Relief",
    )
    desc: str = Field(
        "",
        description=(
            "Physical description — hair colour, eye colour, skin tone, build, height. "
            "Be as specific as possible; this is used to lock the character's appearance "
            "consistently across all illustrated pages. "
            "Example: 'shoulder-length black hair, deep brown eyes, golden-brown skin, slim build'"
        ),
    )
    image_b64: str = Field(..., description="Base64-encoded JPEG of the real character photo")


# ── Story context builder ─────────────────────────────────────────────────────

class QuickStoryContextRequest(BaseModel):
    q1: str
    q2: str
    q3_audience: str
    q4_tone: str
    q5_setting: str
    q6_quirks: list[str] = Field(default_factory=list, description="Exactly 3 quirks")
    q7_journey: str
    q8_ending: str
    art_style: str
    story_prompt: str = ""
    occasion: str = Field("", description="Occasion — needed to compute the milestone from occasion_date")
    recipient_name: str | list[str] = Field("", description="Name(s) of the person/people the story is for")
    author_name: str = Field("", description="Name of the person writing/gifting this story")
    author_relationship: str = Field("", description='Author\'s relationship to the recipient, e.g. "Mom"')
    occasion_date: str = Field("", description="ISO date (YYYY-MM-DD) of the original event — optional")

    @model_validator(mode="after")
    def _validate_identity(self):
        occasion, occasion_date, recipient_name, author_name = _validate_quick_identity_fields(
            self.occasion,
            self.occasion_date,
            self.recipient_name,
            self.author_name,
        )
        self.occasion = occasion
        self.occasion_date = occasion_date
        self.recipient_name = recipient_name
        self.author_name = author_name
        self.author_relationship = _clean_text(self.author_relationship)
        return self

class QuickStoryContextResponse(BaseModel):
    story_context: str


# ── Full pipeline request ─────────────────────────────────────────────────────

class QuickGenerateRequest(BaseModel):
    """
    Complete Quick Mode generation request.
    All Steps 0–10 in one payload.
    """
    # Step 0 — Occasion (optional fast-path)
    occasion: str = Field("", description="Occasion from /quick/occasions — auto-fills q1, q2, q4")
    # Step 1 — Who
    q1: str = Field("", description="From /quick/who-choices")
    # Step 2 — Reason
    q2: str = Field("", description="Chip from POST /quick/chips/q2-reason")
    # Step 3 — Audience
    q3_audience: str = Field("", description="From /quick/audience-presets")
    # Step 4 — Tone
    q4_tone: str = Field("", description="Chip from POST /quick/chips/q4-tone")
    # Step 5 — Setting
    q5_setting: str = Field("", description="Chip from POST /quick/chips/q5-setting")
    # Step 6 — Quirks (choose 3)
    q6_quirks: list[str] = Field(default_factory=list, description="3 chips from POST /quick/chips/q6-quirks")
    # Step 7 — Journey
    q7_journey: str = Field("", description="Chip from POST /quick/chips/q7-journey")
    # Step 8 — Ending
    q8_ending: str = Field("", description="Chip from POST /quick/chips/q8-ending")
    # Step 9 — Art style
    art_style: str = Field("", description="From /quick/art-styles")
    # Step 10 — Characters with real photos
    characters: list[QuickCharacter] = Field(..., description="1–3 characters with real photo uploads")
    # Optional
    story_prompt: str = Field("", description="Optional story concept / extra direction")
    voice_mode: str = Field("", description="Narrative POV — from /quick/voice-modes")


# ── S3-backed character reference (Step 10, name only) ───────────────────────

class QuickCharacterRef(BaseModel):
    """
    Character reference for the S3-backed generate flow.
    Supply the name — photo and desc are fetched from S3 automatically.

    - `name` must match the character_name used in POST /sm-characters/upload.
    """
    name: str = Field(
        ...,
        description="Character name — must match the character_name used in POST /sm-characters/upload",
    )
    relation: str = Field(
        "",
        description=(
            'Relationship to the story: "Recipient" (the person the story is for), '
            '"Author" (the writer), or a supporting relation like "her brother", '
            '"best friend", "pet dog". Empty = unspecified.'
        ),
    )


# ── S3-backed full pipeline request ──────────────────────────────────────────

class QuickGenerateS3Request(BaseModel):
    """
    Quick Mode generation using S3-stored character photos.

    1. Upload character photos first via POST /sm-characters/upload
       (provide name, desc, and the photo there).
    2. Call this endpoint with just user_id + character names.
       The API fetches photos and desc from S3 automatically.
    """
    # User identity — used to fetch character photos from S3
    user_id: str = Field(
        ...,
        description="Your user ID — same one used in POST /characters/upload",
    )
    # Step 0 — Occasion (optional fast-path)
    occasion: str = Field("", description="Occasion from /quick/occasions — auto-fills q1, q2, q4")
    # Step 1 — Who
    q1: str = Field("", description="From /quick/who-choices")
    # Step 2 — Reason
    q2: str = Field("", description="Chip from POST /quick/chips/q2-reason")
    # Step 3 — Audience
    q3_audience: str = Field("", description="From /quick/audience-presets")
    # Step 4 — Tone
    q4_tone: str = Field("", description="Chip from POST /quick/chips/q4-tone")
    # Step 5 — Setting
    q5_setting: str = Field("", description="Chip from POST /quick/chips/q5-setting")
    # Step 6 — Quirks (choose 3)
    q6_quirks: list[str] = Field(default_factory=list, description="3 chips from POST /quick/chips/q6-quirks")
    # Step 7 — Journey
    q7_journey: str = Field("", description="Chip from POST /quick/chips/q7-journey")
    # Step 8 — Ending
    q8_ending: str = Field("", description="Chip from POST /quick/chips/q8-ending")
    # Step 9 — Art style
    art_style: str = Field("", description="From /quick/art-styles")
    # Step 10 — Character names
    names: list[str] = Field(
        ...,
        description="Character names — must match names uploaded via POST /sm-characters/upload.",
    )
    # Optional
    story_prompt: str = Field("", description="Optional story concept / extra direction")
    voice_mode: str = Field("", description="Narrative POV — from /quick/voice-modes")
    num_pages: int | None = Field(None, description="Optional custom page numbers to generate")
    # Identity mapping
    recipient_name: str | list[str] = Field(
        "",
        description=(
            "Name or names of the real person/people the story is for. Use this to map uploaded "
            "character(s) as Recipient."
        ),
    )
    author_name: str = Field("", description="Name of the person writing/gifting this story")
    author_relationship: str = Field(
        "", description='Author\'s relationship to the recipient, e.g. "Mom", "her brother"'
    )
    author_in_story: bool = Field(
        False,
        description="If true, the author appears as a character — author_name must match one of `names`",
    )
    # Occasion date (required for date-bound occasions: Birthday, Anniversary, Graduation)
    occasion_date: str = Field(
        "",
        description=(
            "ISO date (YYYY-MM-DD) of the ORIGINAL event — birth date, wedding date, "
            "graduation date. Required when the selected occasion is date-bound."
        ),
    )
    # Character relationship map
    relations: dict[str, str] = Field(
        default_factory=dict,
        description=(
            'Map character name → relation ("Recipient", "Author", or a supporting '
            "relation). Names must match `names`. Multi-character stories must resolve "
            'at least one Recipient.'
        ),
    )

    @model_validator(mode="after")
    def _validate_identity_and_relations(self):
        recipient_names = _clean_name_list(self.recipient_name)
        _, occasion_date, recipient_name, author_name = _validate_quick_identity_fields(
            self.occasion,
            self.occasion_date,
            self.recipient_name,
            self.author_name,
        )

        names = [_clean_text(name) for name in self.names if _clean_text(name)]
        if not names:
            raise ValueError("At least one uploaded character name is required.")

        lookup = {name.casefold(): name for name in names}
        cleaned_relations: dict[str, str] = {}

        for raw_name, raw_relation in (self.relations or {}).items():
            canonical_name = lookup.get(_clean_text(raw_name).casefold())
            if not canonical_name:
                raise ValueError(
                    f"relations contains {raw_name!r}, but that name is not present in `names`."
                )
            relation = _clean_text(raw_relation)
            if relation:
                cleaned_relations[canonical_name] = relation

        recipient_tags = [
            name for name, relation in cleaned_relations.items()
            if relation.casefold() == "recipient"
        ]
        matched_recipients = [lookup.get(name.casefold()) for name in recipient_names]
        missing_recipient_names = [
            name for name, matched in zip(recipient_names, matched_recipients)
            if not matched
        ]
        if missing_recipient_names:
            raise ValueError(
                "recipient_name contains name(s) not present in `names`: "
                + ", ".join(missing_recipient_names)
            )
        matched_recipients = [name for name in matched_recipients if name]
        if recipient_tags:
            if matched_recipients and set(recipient_tags) != set(matched_recipients):
                raise ValueError(
                    "recipient_name does not match the characters already mapped as Recipient."
                )
        elif matched_recipients:
            for matched_recipient in matched_recipients:
                cleaned_relations[matched_recipient] = "Recipient"
        elif len(names) == 1:
            cleaned_relations.setdefault(names[0], "Recipient")
        else:
            raise ValueError(
                "Map the story recipient to at least one uploaded character. "
                "Use recipient_name matching `names` or set relations[name]='Recipient'."
            )

        author_tags = [
            name for name, relation in cleaned_relations.items()
            if relation.casefold() == "author"
        ]
        if len(author_tags) > 1:
            raise ValueError("Only one uploaded character can be mapped as Author.")
        if author_tags and not self.author_in_story:
            raise ValueError("A character is mapped as Author, so author_in_story must be true.")

        if self.author_in_story:
            matched_author = lookup.get(author_name.casefold())
            if author_tags:
                if matched_author and author_tags[0] != matched_author:
                    raise ValueError(
                        "author_name does not match the character already mapped as Author."
                    )
                author_character = author_tags[0]
            elif matched_author:
                author_character = matched_author
                cleaned_relations[author_character] = "Author"
            else:
                raise ValueError(
                    "author_in_story is true, but author_name does not match any uploaded character."
                )

            recipient_characters = {
                name for name, relation in cleaned_relations.items()
                if relation.casefold() == "recipient"
            }
            if author_character in recipient_characters:
                raise ValueError(
                    "The same uploaded character cannot be both Recipient and Author."
                )

        self.names = names
        self.occasion_date = occasion_date
        self.recipient_name = recipient_name
        self.author_name = author_name
        self.author_relationship = _clean_text(self.author_relationship)
        self.story_prompt = _clean_text(self.story_prompt)
        self.relations = cleaned_relations
        return self

    @property
    def characters(self) -> list[QuickCharacterRef]:
        """Built from names — not exposed in schema."""
        return [QuickCharacterRef(name=n, relation=self.relations.get(n, "")) for n in self.names]


# ═══════════════════════════════════════════════════════════════════════════════
# BEDTIME MODE — Kids bedtime adventure
# ═══════════════════════════════════════════════════════════════════════════════

# ── Portrait generation ───────────────────────────────────────────────────────

class BedtimePortraitRequest(BaseModel):
    """Create an AI-generated character portrait for the bedtime story."""
    user_id: str = Field(..., description="Your unique user ID — used to save the portrait to S3")
    character_name: str = Field(..., description="Character name, e.g. 'Lohii' — used as the S3 key")
    appearance: str = Field("", description="What they look like — hair, eyes, clothing, etc.")
    nature: str = Field("", description="Personality — brave, curious, gentle, etc.")
    art_style_key: str = Field(
        "🎨  Soft Watercolor",
        description="From /bedtime/art-styles — applies to portrait AND all story pages"
    )

class BedtimePortraitJobResponse(BaseModel):
    job_id: str
    status: str = Field(..., description="IN_QUEUE | IN_PROGRESS | COMPLETED | FAILED")
    image_b64: str | None = Field(None, description="Base64 JPEG when status=COMPLETED")
    portrait_url: str | None = Field(None, description="S3 URL of the saved portrait (set when COMPLETED and user_id was provided)")

class BedtimePortraitStatusResponse(BaseModel):
    job_id: str
    status: str
    image_b64: str | None = None
    portrait_url: str | None = Field(None, description="S3 URL of the saved portrait (set when COMPLETED)")


# ── Character (with portrait) ─────────────────────────────────────────────────

class BedtimeCharacter(BaseModel):
    name: str = Field(..., description="Character name — use @name in story_prompt to feature them")
    appearance: str = Field("", description="Physical description")
    nature: str = Field("", description="Personality / nature")
    image_b64: str = Field(..., description="Base64 JPEG from /bedtime/portrait/* — AI-generated portrait")


# ── S3-backed character reference ────────────────────────────────────────────

class BedtimeCharacterRef(BaseModel):
    """
    Character reference for S3-backed bedtime generation.
    `name` is required — appearance, nature, and the portrait image are
    fetched automatically from S3.

    If you have two characters with the same name but different appearance/nature,
    supply `portrait_id` (the UUID shown in GET /bedtime/portrait/list) to select
    the exact portrait. Without it, the most-recently-uploaded portrait for that
    name is used.
    """
    name: str = Field(
        ...,
        description="Character name — must match the name used in POST /bedtime/portrait/generate",
    )
    portrait_id: str | None = Field(
        None,
        description=(
            "Optional portrait UUID from GET /bedtime/portrait/list. "
            "Required when two characters share the same name but have "
            "different appearance or nature — disambiguates which portrait to use."
        ),
    )


# ── S3-backed full pipeline request ──────────────────────────────────────────

class BedtimeGenerateS3Request(BaseModel):
    """
    Bedtime Mode generation using S3-stored AI portraits.

    1. Generate portraits first via POST /bedtime/portrait/generate
    2. Poll GET /bedtime/portrait/status/{job_id} until COMPLETED
    3. Call GET /bedtime/portrait/list to get the portrait_id for each character
    4. Call this endpoint with user_id + portrait_ids

    Example::

        {
            "user_id": "u1",
            "portrait_ids": ["abc123", "def456"],
            "story_prompt": "@Akmal finds a dragon"
        }
    """
    user_id: str = Field(
        ...,
        description="Your user ID — same one used in POST /bedtime/portrait/generate",
    )
    portrait_ids: list[str] = Field(
        ...,
        description=(
            "List of portrait IDs from GET /bedtime/portrait/list. "
            "Each ID uniquely identifies one character portrait (name, appearance, "
            "and nature are fetched automatically from S3 metadata). "
            "Supports up to 3 portraits."
        ),
    )
    story_prompt: str = Field(
        "",
        description="Your story idea. Use @CharacterName to feature specific characters.",
    )
    bedtime_art_style: str = Field(
        "🎨  Soft Watercolor",
        description="From /bedtime/art-styles — applies to all page illustrations",
    )
    num_pages: int | None = Field(None, description="Optional custom page numbers to generate")



# ── Full pipeline request ─────────────────────────────────────────────────────

class BedtimeGenerateRequest(BaseModel):
    """
    Complete Bedtime Mode generation request.
    Only 3 things needed: characters (with portraits), story prompt, art style.
    Everything else (audience, tone, setting, journey, ending) is auto-filled.
    """
    characters: list[BedtimeCharacter] = Field(
        ...,
        description="1–3 characters. Each must have an image_b64 from /bedtime/portrait/*"
    )
    story_prompt: str = Field(
        "",
        description="Your story idea. Use @CharacterName to feature specific characters. "
                    "e.g. '@Lohii discovers a hidden forest where animals can speak'"
    )
    bedtime_art_style: str = Field(
        "🎨  Soft Watercolor",
        description="From /bedtime/art-styles — applies to all page illustrations"
    )


# ═══════════════════════════════════════════════════════════════════════════════
# PIPELINE STATUS (shared)
# ═══════════════════════════════════════════════════════════════════════════════

class GenerateStartResponse(BaseModel):
    task_id: str
    mode: str = Field(..., description="'quick' or 'bedtime'")
    message: str

class GenerateStatusResponse(BaseModel):
    task_id: str
    mode: str
    status: str = Field(..., description="pending | running | completed | failed")
    progress: float = Field(0.0, ge=0.0, le=1.0)
    total_pages: int = 0
    pages_b64: list[str] = Field(default_factory=list, description="Base64 JPEGs as they complete")
    error: str | None = None


# ═══════════════════════════════════════════════════════════════════════════════
# STATIC DATA RESPONSES
# ═══════════════════════════════════════════════════════════════════════════════

class OccasionItem(BaseModel):
    occasion: str
    auto_q1: str | None
    auto_q2: str | None
    auto_q4: str | None
    date_bound: bool = Field(False, description="True if this occasion carries a personal date the user should be asked for")
    date_label: str | None = Field(None, description='Label for the date input, e.g. "Their birth date"')
    required_fields: list[str] = Field(
        default_factory=list,
        description="Client fields to collect before generation for this occasion.",
    )

class AudiencePresetInfo(BaseModel):
    key: str
    pages: int
    tone_guidance: str
    pacing: str
    language: str
    story_shape: str
    default_style: str

class VoiceModeInfo(BaseModel):
    key: str
    desc: str
    example: str
    use_for: str

class ArtStyleItem(BaseModel):
    key: str
    prompt_label: str


# ═══════════════════════════════════════════════════════════════════════════════
# COVER + BACK COVER  (shared schema, mode differentiated by endpoint)
# ═══════════════════════════════════════════════════════════════════════════════

class CoverCharacter(BaseModel):
    """Character info for cover/back generation."""
    name: str = Field(..., description="Character name")
    desc: str = Field("", description="Visual description — hair, clothing, etc.")
    image_b64: str = Field(..., description="Base64 JPEG of character (real photo or AI portrait)")


# ── Quick Mode cover request ──────────────────────────────────────────────────

class QuickCoverRequest(BaseModel):
    """
    Generate cover + back cover for a completed Quick Mode book.

    Pass the `story_context` string from the response of `POST /quick/story-context`.
    That single string is used to drive all cover prompt generation (title, blurb,
    theme extraction, cover + back image prompts).
    """
    story_context: str = Field(
        ...,
        description="The story_context string returned by POST /quick/story-context",
    )
    characters: list[CoverCharacter] = Field(
        ...,
        description="1–2 characters with real photo image_b64. Same as used in /quick/generate",
    )
    art_style: str = Field(
        ...,
        description="Art style key from /quick/art-styles — must match what was used for story pages",
    )
    story_title: str = Field(
        "",
        description="Optional pre-set title. If empty, generated from the story context.",
    )
    occasion: str = Field("", description="Occasion used in the story (for title context)")
    q1: str = Field("", description="Q1 (who) used in the story (for title context)")
    qr_url: str | None = Field(
        None,
        description="URL to encode in the back-cover QR code. Defaults to https://talescraftco.com/ if omitted.",
    )

class QuickCoverS3Request(BaseModel):
    """
    Generate cover + back cover for a completed Quick Mode book using S3-stored
    character photos. No image_b64 needed — the API fetches photos from S3 by
    user_id + name (same as /quick/generate-s3).

    Pass the `story_context` string from the response of `POST /quick/story-context`.
    That single string drives all cover prompt generation.
    """
    user_id: str = Field(
        ...,
        description="Your user ID — same one used in POST /characters/upload",
    )
    story_context: str = Field(
        ...,
        description="The story_context string returned by POST /quick/story-context",
    )
    names: list[str] = Field(
        ...,
        description="Character names — must match names uploaded via POST /sm-characters/upload.",
    )
    art_style: str = Field(
        ...,
        description="Art style key from /quick/art-styles — must match what was used for story pages",
    )
    story_title: str = Field(
        "",
        description="Optional pre-set title. If empty, generated from the story context.",
    )
    occasion: str = Field("", description="Occasion used in the story (for title context)")
    q1: str = Field("", description="Q1 (who) used in the story (for title context)")
    qr_url: str | None = Field(
        None,
        description="URL to encode in the back-cover QR code. Defaults to https://talescraftco.com/ if omitted.",
    )
    recipient_name: str | list[str] = Field("", description="Name(s) of the person(s) the story is for — used in the dedication. Accepts a string or a list of strings.")
    author_name: str = Field("", description="Name of the person writing/gifting this story — signs the dedication")
    author_relationship: str = Field("", description='Author\'s relationship to the recipient, e.g. "Mom"')
    occasion_date: str = Field("", description="ISO date (YYYY-MM-DD) of the original event — dates the dedication")

    @field_validator("recipient_name", mode="before")
    @classmethod
    def _coerce_recipient_name(cls, v):
        if isinstance(v, list):
            return " & ".join(str(n) for n in v if n)
        return v or ""

    @property
    def characters(self) -> list[QuickCharacterRef]:
        """Built from names — not exposed in schema."""
        return [QuickCharacterRef(name=n) for n in self.names]

class BedtimeCoverRequest(BaseModel):
    """
    Generate cover + back cover for a completed Bedtime Mode book,
    using character portraits already stored in S3. No image_b64 needed.
    """
    user_id: str = Field(
        ...,
        description="Your user ID — same one used in POST /bedtime/portrait/generate"
    )
    story_prompt: str = Field(
        ...,
        description="The bedtime story prompt / idea (e.g. '@Lohii finds a dragon')"
    )
    portrait_ids: list[str] = Field(
        ...,
        description=(
            "List of portrait IDs from GET /bedtime/portrait/list. "
            "Each ID uniquely identifies one character portrait."
        ),
    )
    bedtime_art_style: str = Field(
        "🎨  Soft Watercolor",
        description="Art style key from /bedtime/art-styles"
    )
    story_title: str = Field(
        "",
        description="Optional pre-set title. If empty, generated from the story prompt."
    )
    qr_url: str | None = Field(
        None,
        description="URL to encode in the back-cover QR code. Defaults to https://talescraftco.com/ if omitted.",
    )



# ── Shared response ───────────────────────────────────────────────────────────

class CoverBackResponse(BaseModel):
    title: str = Field(..., description="Book title — generated or provided")
    back_blurb: str = Field(..., description="Back cover teaser text (2–4 sentences)")
    cover_b64: str | None = Field(None, description="Base64 JPEG of the cover image (700×750)")
    back_b64: str | None = Field(None, description="Base64 JPEG of the back cover with branding (700×750)")
    cover_prompt: str = Field("", description="Image prompt used for the cover")
    back_prompt: str = Field("", description="Image prompt used for the back cover")
    dedication: str = Field("", description='Signed dedication line, e.g. "For Aria — June 14, 2026. With love, Mom" (empty if no author/date provided)')
    error: str | None = Field(None, description="Error message if generation partially or fully failed")


# ── Title Generation Models ───────────────────────────────────────────────────

class QuickTitleRequest(BaseModel):
    story_context: str = Field(
        ...,
        description="The full generated story context string from POST /quick/story-context",
    )

class QuickTitleResponse(BaseModel):
    titles: list[str] = Field(..., description="A list of 6 unique book title candidates")

class BedtimeTitleRequest(BaseModel):
    story_prompt: str = Field(
        ...,
        description="The bedtime story prompt / idea (e.g. '@Lohii finds a dragon')",
    )

class BedtimeTitleResponse(BaseModel):
    titles: list[str] = Field(..., description="A list of 6 unique bedtime story title candidates")
