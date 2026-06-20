from typing import Optional, List
from pydantic import BaseModel, Field

class EnhanceGistRequest(BaseModel):
    text: str = Field(..., description="Raw user input/notes to be enhanced.")
    user_id: Optional[str] = Field(None, description="Optional user ID for context or personalization.")

class EnhanceGistResponse(BaseModel):
    enhanced_gist: str = Field(..., description="The rich, narrative gist generated from the input.")
    original_text: str = Field(..., description="The original raw text for reference.")
