"""
Story and Image Generation Pydantic Models
"""
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field

class PageTextOnly(BaseModel):
    page: int
    text: str

class PageWithPrompt(BaseModel):
    page: int
    text: str
    prompt: str

class PageWithHtml(BaseModel):
    page: int
    text: str
    prompt: str
    html: str

class StoryTextRequest(BaseModel):
    gist: str = Field(..., description="Story gist / premise")
    character_names: List[str] = Field(
        ...,
        description="Character names only — no descriptions needed here",
        json_schema_extra={"example": ["Yogesh", "Mj", "Tony", "Eli"]},
    )
    num_pages: int = Field(5, ge=1, le=50, description="Number of story pages")
    user_id: Optional[str] = Field(None, description="User ID for personalized writing style")
    genre: str = Field("Family", description="Story genre")
    tone: str = Field("Loved", description="Emotional tone")
    orientation: str = Field("Landscape", description="Standardized orientation: Landscape (16:9) | Portrait (9:16) | Square (1:1)")
    subject: Optional[str] = Field(None, description="Who is this story about?")
    subject_description: Optional[str] = Field(None, description="Context about the subject")
    story_type: Optional[str] = Field("narrative", description="Type of story: poetic or narrative")

class StoryTextResponse(BaseModel):
    pages: List[PageTextOnly]
    ready_for_images: bool = True
    message: Optional[str] = None

class StoryPromptsRequest(BaseModel):
    gist: str = Field(..., description="Story gist / premise")
    pages: List[PageTextOnly] = Field(..., description="Pages array from /story/generate-text")
    character_names: List[str] = Field(
        ...,
        description="Character names only — same list used in /story/generate-text",
        json_schema_extra={"example": ["Yogesh", "Mj", "Tony", "Eli"]},
    )
    art_styles: str = Field(
        ...,
        description="Art style name (must match a style_prompts collection key)",
    )
    orientation: str = Field("Landscape", description="Standardized orientation: Landscape (16:9) | Portrait (9:16) | Square (1:1)")

class StoryPromptsResponse(BaseModel):
    pages: List[PageWithPrompt]
    ready_for_images: bool = True
    message: Optional[str] = None

class StoryHtmlRequest(BaseModel):
    pages: List[PageWithPrompt] = Field(..., description="Pages array from /story/generate-prompts")
    genre: str = Field("Family", description="Story genre — used for HTML styling")

class StoryHtmlResponse(BaseModel):
    pages: List[PageWithHtml]
    ready_for_images: bool = True
    message: Optional[str] = None

class StoryFullRequest(BaseModel):
    gist: str = Field(..., description="Story gist / premise")
    character_names: List[str] = Field(
        ...,
        description="Character names only — no descriptions needed here",
        json_schema_extra={"example": ["Yogesh", "Mj", "Tony", "Eli"]},
    )
    num_pages: int = Field(5, ge=1, le=50, description="Number of story pages")
    art_styles: str = Field(
        ...,
        description="Art style name (must match a style_prompts collection key)",
    )
    user_id: Optional[str] = Field(None, description="User ID for personalized writing style")
    genre: str = Field("Family", description="Story genre")
    tone: str = Field("Loved", description="Emotional tone")
    orientation: str = Field("Landscape", description="Standardized orientation: Landscape (16:9) | Portrait (9:16) | Square (1:1)")
    subject: Optional[str] = Field(None, description="Who is this story about?")
    subject_description: Optional[str] = Field(None, description="Context about the subject")
    story_type: Optional[str] = Field("narrative", description="Type of story: poetic or narrative")
    voice_mode: str = Field("📖  Story Mode", description="POV mode: '📖  Story Mode' | '✉️  From Me To You' | '👥  Our Story' | '🔮  Looking Back'")
    memory_state: Optional[Dict[str, Any]] = Field(None, description="Questionnaire memory_state object. character_genders is extracted from it for GENDER LOCK in image prompts.")

class StoryFullResponse(BaseModel):
    pages: List[PageWithHtml]
    ready_for_images: bool = True
    message: Optional[str] = None

class RegenerateTextRequest(BaseModel):
    gist: str = Field(..., description="Story gist / premise")
    character_names: List[str] = Field(..., description="Character names only")
    target_page: int = Field(..., description="The page number to regenerate")
    existing_pages: List[PageTextOnly] = Field(..., description="All existing pages for context")
    genre: str = Field("Family", description="Story genre")
    tone: str = Field("Loved", description="Emotional tone")
    orientation: str = Field("Landscape", description="Standardized orientation: Landscape (16:9) | Portrait (9:16) | Square (1:1)")
    user_id: Optional[str] = None
    subject: Optional[str] = Field(None, description="Who is this story about?")
    subject_description: Optional[str] = Field(None, description="Context about the subject")
    story_type: Optional[str] = Field("narrative", description="Type of story: poetic or narrative")

class RegeneratePromptRequest(BaseModel):
    gist: str = Field(..., description="Story gist / premise")
    target_page: int = Field(..., description="The page number to regenerate prompt for")
    pages: List[dict] = Field(..., description="All existing pages for context (including existing prompts)")
    character_names: List[str] = Field(..., description="Character names only")
    art_styles: str = Field(..., description="Art style name")
    orientation: str = Field("Landscape", description="Standardized orientation: Landscape (16:9) | Portrait (9:16) | Square (1:1)")

class RegenerateHtmlRequest(BaseModel):
    target_page: int = Field(..., description="The page number to regenerate HTML for")
    page: PageTextOnly = Field(..., description="The specific page that needs its HTML regenerated")
    genre: str = Field("Family", description="Story genre")

class RegenerateTextHtmlRequest(BaseModel):
    gist: str = Field(..., description="Story gist / premise")
    character_names: List[str] = Field(..., description="Character names only")
    target_page: int = Field(..., description="The page number to regenerate")
    existing_pages: List[PageTextOnly] = Field(..., description="All existing pages for context")
    genre: str = Field("Family", description="Story genre")
    tone: str = Field("Loved", description="Emotional tone")
    orientation: str = Field("Landscape", description="Standardized orientation: Landscape (16:9) | Portrait (9:16) | Square (1:1)")
    user_id: Optional[str] = None
    subject: Optional[str] = Field(None, description="Who is this story about?")
    subject_description: Optional[str] = Field(None, description="Context about the subject")
    story_type: Optional[str] = Field("narrative", description="Type of story: poetic or narrative")

class RegenerateTextResponse(BaseModel):
    page: int
    text: str
    message: Optional[str] = None

class RegeneratePromptResponse(BaseModel):
    page: int
    text: str
    prompt: str
    message: Optional[str] = None

class RegenerateHtmlResponse(BaseModel):
    page: int
    text: str
    prompt: Optional[str] = None
    html: str
    message: Optional[str] = None

class ImageGenerationPage(BaseModel):
    page: int
    prompt: str
    text: Optional[str] = None
    html: Optional[str] = None

class StoryImagesRequest(BaseModel):
    pages: List[ImageGenerationPage] = Field(
        ...,
        description="Pages with prompts. Extra fields are ignored by the image generator.",
    )
    character_names: List[str] = Field(
        default_factory=list,
        description="List of valid character names for prompt cleaning.",
    )
    user_id: str = Field(
        ...,
        description="User ID to load reference images from S3.",
    )
    resolution: str = Field("1k", description='RunPod resolution, for example "1k" or "2k".')
    orientation: str = Field("Landscape", description="Standardized orientation: Landscape (16:9) | Portrait (9:16) | Square (1:1)")
    output_format: str = Field("png", description='RunPod output format: "png" or "jpeg".')

class RegenerateImageRequest(BaseModel):
    gist: str = Field(..., description="Story gist / premise")
    page: int = Field(..., description="The page number to regenerate the image for.")
    pages: List[dict] = Field(..., description="All existing pages for context (including existing prompts).")
    character_names: List[str] = Field(..., description="Character names for prompt generation.")
    art_styles: str = Field(..., description="Art style for prompt generation.")
    user_id: str = Field(
        ...,
        description="User ID to load reference images from S3.",
    )
    resolution: str = Field("1k", description='RunPod resolution, for example "1k" or "2k".')
    orientation: str = Field("Landscape", description="Standardized orientation: Landscape (16:9) | Portrait (9:16) | Square (1:1)")
    output_format: str = Field("png", description='RunPod output format: "png" or "jpeg".')

class GeneratedImageResponse(BaseModel):
    page: Optional[int] = None
    prompt: Optional[str] = None
    output_base64: str = Field(..., description="Raw base64 encoded image data (no data: prefix).")
    output_url: Optional[str] = Field(None, description="Direct URL to the image resource (e.g. S3). May be null if only base64 is provided.")
