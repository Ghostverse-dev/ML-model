# Quick Mode — Request & Response Bodies

> **Router prefix:** `/quick`  
> **Tag:** 📖 Quick Mode

---

## Endpoint Index

| # | Method | Path | Request Body | Response Body |
|---|--------|------|-------------|---------------|
| 1 | GET | [`/quick/info`](#1-get-quickinfo) | — | Inline JSON |
| 2 | GET | [`/quick/occasions`](#2-get-quickoccasions) | — | `OccasionsResponse` |
| 3 | GET | [`/quick/who-choices`](#3-get-quickwho-choices) | — | `WhoChoicesResponse` |
| 4 | GET | [`/quick/audience-presets`](#4-get-quickaudience-presets) | — | `AudiencePresetsResponse` |
| 5 | GET | [`/quick/art-styles`](#5-get-quickart-styles) | — | `ArtStylesResponse` |
| 6 | GET | [`/quick/voice-modes`](#6-get-quickvoice-modes) | — | `VoiceModesResponse` |
| 7 | GET | [`/quick/auto-audience`](#7-get-quickauto-audience) | Query param `q1` | `AutoAudienceResponse` |
| 8 | GET | [`/quick/auto-voice-mode`](#8-get-quickauto-voice-mode) | Query param `q1` | `AutoVoiceModeResponse` |
| 9 | POST | [`/quick/chips/q2-reason`](#9-post-quickchipsq2-reason) | `QuickQ2ChipsRequest` | `ChipsResponse` |
| 10 | POST | [`/quick/chips/q4-tone`](#10-post-quickchipsq4-tone) | `QuickQ4ChipsRequest` | `ChipsResponse` |
| 11 | POST | [`/quick/chips/q5-setting`](#11-post-quickchipsq5-setting) | `QuickQ5ChipsRequest` | `ChipsResponse` |
| 12 | POST | [`/quick/chips/q6-quirks`](#12-post-quickchipsq6-quirks) | `QuickQ6ChipsRequest` | `ChipsResponse` |
| 13 | POST | [`/quick/chips/q7-journey`](#13-post-quickchipsq7-journey) | `QuickQ7ChipsRequest` | `ChipsResponse` |
| 14 | POST | [`/quick/chips/q8-ending`](#14-post-quickchipsq8-ending) | `QuickQ8ChipsRequest` | `ChipsResponse` |
| 15 | POST | [`/quick/story-context`](#15-post-quickstory-context) | `QuickStoryContextRequest` | `QuickStoryContextResponse` |
| 16 | POST | [`/quick/generate-s3`](#16-post-quickgenerate-s3) | `QuickGenerateS3Request` | `GenerateStartResponse` |
| 17 | GET | [`/quick/generate/status/{task_id}`](#17-get-quickgeneratestatustask_id) | Path param `task_id` | `GenerateStatusResponse` |
| 18 | POST | [`/quick/title`](#18-post-quicktitle) | `QuickTitleRequest` | `QuickTitleResponse` |
| 19 | POST | [`/quick/cover-s3`](#19-post-quickcover-s3) | `QuickCoverS3Request` | `CoverBackResponse` |

---

## Shared Models

These response models are reused across multiple endpoints.

### `ChipsResponse`

Returned by all `POST /quick/chips/*` endpoints.

| Field | Type | Description |
|-------|------|-------------|
| `chips` | `string[]` | 6 suggestion chips for the user to pick from |
| `source` | `string` | `"ai"` = GPT-4o-mini generated · `"fallback"` = static backup |

```json
{
  "chips": [
    "I want to celebrate who they are becoming",
    "I want to express gratitude I never said clearly",
    "I want to say what I struggle to say out loud",
    "I want to reconnect after a long distance",
    "I want to honor the journey we shared",
    "I want to hold on to what they mean to me"
  ],
  "source": "ai"
}
```

---

### `GenerateStartResponse`

Returned immediately by `POST /quick/generate-s3`. Use `task_id` to poll the status endpoint.

| Field | Type | Description |
|-------|------|-------------|
| `task_id` | `string` | UUID identifying the background generation job |
| `mode` | `string` | `"quick"` |
| `message` | `string` | Human-readable status message |

```json
{
  "task_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "mode": "quick",
  "message": "Quick Mode (S3) generation started. Poll /quick/generate/status/{task_id}"
}
```

---

### `GenerateStatusResponse`

Returned by `GET /quick/generate/status/{task_id}`. Poll until `status` is `"completed"` or `"failed"`.

| Field | Type | Description |
|-------|------|-------------|
| `task_id` | `string` | UUID of the job |
| `mode` | `string` | `"quick"` |
| `status` | `string` | `pending` · `running` · `completed` · `failed` |
| `progress` | `float` | `0.0` – `1.0` (1.0 = done) |
| `total_pages` | `integer` | Number of pages generated |
| `pages_b64` | `string[]` | Base64 JPEG strings, one per page |
| `error` | `string \| null` | Error message when `status == "failed"`, else `null` |

```json
{
  "task_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "mode": "quick",
  "status": "completed",
  "progress": 1.0,
  "total_pages": 8,
  "pages_b64": ["<base64-jpeg-page-1>", "...", "<base64-jpeg-page-8>"],
  "error": null
}
```

---

### `CoverBackResponse`

Returned by `POST /quick/cover-s3`.

| Field | Type | Description |
|-------|------|-------------|
| `title` | `string` | Book title — AI-generated or the `story_title` you provided |
| `back_blurb` | `string` | Back cover teaser text (2–4 sentences) |
| `cover_b64` | `string \| null` | Base64 JPEG of the cover image (700×750 px) |
| `back_b64` | `string \| null` | Base64 JPEG of the back cover with branding (700×750 px) |
| `cover_prompt` | `string` | Image generation prompt used for the cover |
| `back_prompt` | `string` | Image generation prompt used for the back cover |
| `error` | `string \| null` | Error message if generation partially failed, else `null` |

```json
{
  "title": "The Day She Knew",
  "back_blurb": "Some stories begin in the places we almost forgot. This is the story of a child who didn't know how brave she already was.",
  "cover_b64": "<base64-jpeg-cover>",
  "back_b64": "<base64-jpeg-back-cover>",
  "cover_prompt": "A wide shot of @Aria[bright yellow dress, windswept hair, beaming smile], ...",
  "back_prompt": "A soft watercolour landscape of a sun-drenched childhood street ...",
  "error": null
}
```

---

## GET Endpoints

### 1. GET `/quick/info`

Returns a high-level description and ordered step guide for Quick Mode.  
**No request body.**

#### Response

```json
{
  "mode": "Quick Mode",
  "description": "Personalized emotional storybook as a gift for someone you love.",
  "story_model": "GPT-4o-mini (OpenRouter)",
  "steps": {
    "0": "Occasion fast-path (optional) — GET /quick/occasions",
    "1": "Who is this for? — GET /quick/who-choices",
    "2": "Why are you making it? — POST /quick/chips/q2-reason",
    "3": "Who will read it? — GET /quick/audience-presets",
    "4": "Emotional tone — POST /quick/chips/q4-tone",
    "5": "Real-life setting — POST /quick/chips/q5-setting",
    "6": "3 personality quirks — POST /quick/chips/q6-quirks",
    "7": "Inner journey — POST /quick/chips/q7-journey",
    "8": "How it ends — POST /quick/chips/q8-ending",
    "9": "Illustration style — GET /quick/art-styles",
    "10": "Upload real character photo(s) via POST /sm-characters/upload",
    "11": "Collect identity + mapping â€” ask recipient_name, author_name, author_relationship and map uploaded characters to Recipient / Author / supporting roles",
    "12": "Occasion date â€” if GET /quick/occasions says date_bound=true, ask the original date using date_label and pass it as occasion_date"
  },
  "identity_requirements": {
    "always_ask": ["recipient_name", "author_name", "author_relationship"],
    "character_mapping": "Exactly one uploaded character must resolve to Recipient. If author_in_story=true, one uploaded character must resolve to Author.",
    "date_rule": "When an occasion item has date_bound=true, collect occasion_date before story-context/generate."
  },
  "generate": "POST /quick/generate-s3  →  GET /quick/generate/status/{task_id}"
}
```

---

### 2. GET `/quick/occasions`

Returns all occasion choices. When a user selects an occasion, use `auto_q1`, `auto_q2`, `auto_q4` to pre-fill Q1/Q2/Q4 if they are not `null`.  
**No request body.**

#### Response

| Field | Type | Description |
|-------|------|-------------|
| `occasions` | `OccasionItem[]` | List of all available occasions |

**`OccasionItem`**

| Field | Type | Description |
|-------|------|-------------|
| `occasion` | `string` | Occasion label (use as the `occasion` field in later requests) |
| `auto_q1` | `string \| null` | Pre-fill value for Q1 |
| `auto_q2` | `string \| null` | Pre-fill value for Q2 |
| `auto_q4` | `string \| null` | Pre-fill value for Q4 |
| `date_bound` | `boolean` | `true` when this occasion needs a personal `occasion_date` |
| `date_label` | `string \| null` | Label to show when asking for that date |
| `required_fields` | `string[]` | Extra fields the client should collect before generation |

For date-bound occasions such as Birthday, Graduation, and Anniversary, the response now includes:
- `date_bound: true`
- `date_label`
- `required_fields` including `occasion_date`

```json
{
  "occasions": [
    {
      "occasion": "🎂  Birthday",
      "auto_q1": "My child",
      "auto_q2": "I want to celebrate who they are becoming",
      "auto_q4": "Triumphant and proud"
    },
    {
      "occasion": "💖  Mother's Day",
      "auto_q1": "My parents",
      "auto_q2": "I want to express gratitude I never said clearly",
      "auto_q4": "Warm and tender"
    },
    {
      "occasion": "👨‍👧  Father's Day",
      "auto_q1": "My parents",
      "auto_q2": "I want to honor the sacrifices they made",
      "auto_q4": "Triumphant and proud"
    },
    {
      "occasion": "💝  Valentine's Day",
      "auto_q1": "My partner",
      "auto_q2": "I want to bring back tenderness and warmth",
      "auto_q4": "Quiet and deeply intimate"
    },
    {
      "occasion": "🤝  Friendship Day",
      "auto_q1": "My best friend",
      "auto_q2": "I want to thank them for always showing up",
      "auto_q4": "Warm and tender"
    },
    {
      "occasion": "🍎  Teacher's Day",
      "auto_q1": "Someone I miss",
      "auto_q2": "I want to hold on to what they meant to me",
      "auto_q4": "Bittersweet and nostalgic"
    },
    {
      "occasion": "🎓  Graduation",
      "auto_q1": "My child",
      "auto_q2": "I want to celebrate who they are becoming",
      "auto_q4": "Triumphant and proud"
    },
    {
      "occasion": "✨  Just love",
      "auto_q1": null,
      "auto_q2": null,
      "auto_q4": null
    }
  ]
}
```

---

### 3. GET `/quick/who-choices`

Returns all Q1 choices — who the story is for.  
**No request body.**

#### Response

| Field | Type | Description |
|-------|------|-------------|
| `choices` | `string[]` | All Q1 options. Use one as `q1` in later requests. |

```json
{
  "choices": [
    "My child",
    "My partner",
    "My best friend",
    "My parents",
    "My pet",
    "My work team",
    "Myself",
    "Someone I miss",
    "Someone who hurt me",
    "A new person in my life"
  ]
}
```

---

### 4. GET `/quick/audience-presets`

Returns all audience presets. The `key` is used as `q3_audience` in later requests.  
**No request body.**

#### Response

| Field | Type | Description |
|-------|------|-------------|
| `presets` | `AudiencePresetInfo[]` | All audience options |

**`AudiencePresetInfo`**

| Field | Type | Description |
|-------|------|-------------|
| `key` | `string` | Use as `q3_audience` |
| `pages` | `integer` | Default page count for this audience |
| `tone_guidance` | `string` | Tone instructions for the story model |
| `pacing` | `string` | Pacing instructions |
| `language` | `string` | Language/vocabulary instructions |
| `story_shape` | `string` | Story arc guidance |
| `default_style` | `string` | Recommended art style for this audience |

```json
{
  "presets": [
    {
      "key": "👶  Kids — Wonder-filled · Simple words",
      "pages": 8,
      "tone_guidance": "simple, wonder-filled, safe and age-appropriate for a young child",
      "pacing": "fast and bouncy — short scenes, quick action, immediate payoff",
      "language": "max 8 words per sentence · everyday vocabulary only · sound words (zoom, splat, whoosh, giggle)",
      "story_shape": "exciting start → funny or scary middle → warm cozy ending where everyone is safe and sleepy",
      "default_style": "Storybook Classic"
    },
    {
      "key": "🧑  Adult — Emotional depth · Layered",
      "pages": 12,
      "tone_guidance": "emotionally rich, layered, resonant — written for an adult who wants to feel, not just read",
      "pacing": "varied — quick punches in tension, slow and breathing in revelation",
      "language": "varied sentence rhythm · concrete images over abstract emotion · dialogue that is incomplete and loaded",
      "story_shape": "non-linear opening with sensory anchor → hidden tensions revealed → internal shift → earned resolution",
      "default_style": "Watercolour"
    },
    {
      "key": "👴  Senior — Reflective · Nostalgic · Tender",
      "pages": 10,
      "tone_guidance": "reflective, nostalgic, tender — written for a reader who has lived enough to recognise what matters",
      "pacing": "unhurried — memory-paced, not event-paced, let every moment breathe",
      "language": "rich sensory details (textures, smells, light quality) · longer layered sentences welcome",
      "story_shape": "memory-rooted opening → emotional weight of the past meeting the present → ending that feels like earned peace",
      "default_style": "Heritage"
    }
  ]
}
```

---

### 5. GET `/quick/art-styles`

Returns all available illustration style keys (sorted alphabetically).  
**No request body.**

#### Response

| Field | Type | Description |
|-------|------|-------------|
| `art_styles` | `string[]` | Use one value as `art_style` in chip/generate/cover requests |

```json
{
  "art_styles": [
    "Anime — Expressive · Vivid",
    "Cinematic — Dramatic · Film-like",
    "Graphic Novel — Bold · High contrast",
    "Heritage — India-rooted · Warm",
    "Storybook Classic — Timeless · Children",
    "Watercolour — Soft · Emotional · Default ✓"
  ]
}
```

---

### 6. GET `/quick/voice-modes`

Returns all narrative voice modes and the system default.  
**No request body.**

#### Response

| Field | Type | Description |
|-------|------|-------------|
| `modes` | `VoiceModeInfo[]` | All voice mode options |
| `default` | `string` | The default voice mode key |

**`VoiceModeInfo`**

| Field | Type | Description |
|-------|------|-------------|
| `key` | `string` | Use as `voice_mode` in `POST /quick/generate-s3` |
| `desc` | `string` | Short description |
| `example` | `string` | Example line in this voice |
| `use_for` | `string` | Recommended use cases |

```json
{
  "default": "✉️  From Me To You",
  "modes": [
    {
      "key": "✉️  From Me To You",
      "desc": "First person direct · Letter to the reader",
      "example": "\"This is what I never knew how to say.\"",
      "use_for": "Parent, partner, friend — personal gifts & expression"
    },
    {
      "key": "👥  Our Story",
      "desc": "Shared perspective · We and Us",
      "example": "\"We did not know it then, but that moment changed everything between us.\"",
      "use_for": "Couples, siblings, friendships, partnerships"
    },
    {
      "key": "🔮  Looking Back",
      "desc": "Reflective first person · Older self, past moment",
      "example": "\"I was too young to understand what she was carrying. I know now.\"",
      "use_for": "Self-books, memoirs, personal journeys"
    },
    {
      "key": "📖  Story Mode",
      "desc": "Third person · Classic narrative · Cinematic",
      "example": "\"She walked into the room and the world shifted.\"",
      "use_for": "Fictional books, Ghost Worlds, children's fantasy, historical narratives"
    }
  ]
}
```

---

### 7. GET `/quick/auto-audience`

Recommends an audience preset based on the selected Q1 value.  
**No request body — pass `q1` as a URL query parameter.**

#### Query Parameters

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `q1` | `string` | ✅ | Q1 value from `GET /quick/who-choices` |

**Example:** `GET /quick/auto-audience?q1=My%20child`

#### Response

| Field | Type | Description |
|-------|------|-------------|
| `q1` | `string` | The Q1 value you sent |
| `recommended_audience` | `string` | Recommended audience preset key — use as `q3_audience` |

```json
{
  "q1": "My child",
  "recommended_audience": "👶  Kids — Wonder-filled · Simple words"
}
```

---

### 8. GET `/quick/auto-voice-mode`

Recommends a voice mode based on the selected Q1 value.  
**No request body — pass `q1` as a URL query parameter.**

#### Query Parameters

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `q1` | `string` | ✅ | Q1 value from `GET /quick/who-choices` |

**Example:** `GET /quick/auto-voice-mode?q1=My%20partner`

#### Response

| Field | Type | Description |
|-------|------|-------------|
| `q1` | `string` | The Q1 value you sent |
| `recommended_voice_mode` | `string` | Recommended voice mode key — use as `voice_mode` |

```json
{
  "q1": "My partner",
  "recommended_voice_mode": "👥  Our Story"
}
```

---

## Chip Endpoints

All chip endpoints return a [`ChipsResponse`](#chipsresponse).

---

### 9. POST `/quick/chips/q2-reason`

**Step 2 — "Why are you making this story?"**  
Triggered after the user selects Q1 and the audience preset. Returns 6 reason chips.

#### Request Body — `QuickQ2ChipsRequest`

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `q1` | `string` | ✅ | Q1 answer from `GET /quick/who-choices` |
| `audience` | `string` | ✅ | Audience preset key from `GET /quick/audience-presets` |
| `occasion` | `string` | ❌ | Occasion label from `GET /quick/occasions` (default `""`) |

```json
{
  "q1": "My child",
  "audience": "👶  Kids — Wonder-filled · Simple words",
  "occasion": "🎂  Birthday"
}
```

#### Response — `ChipsResponse`

```json
{
  "chips": [
    "I want to celebrate who they are becoming",
    "I want to express gratitude I never said clearly",
    "I want to say what I struggle to say out loud",
    "I want to reconnect after a long distance",
    "I want to honor the journey we shared",
    "I want to hold on to what they mean to me"
  ],
  "source": "ai"
}
```

---

### 10. POST `/quick/chips/q4-tone`

**Step 4 — "What emotional tone should the story have?"**  
Triggered after the user selects a Q2 reason chip. Returns 6 tone chips.

#### Request Body — `QuickQ4ChipsRequest`

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `q1` | `string` | ✅ | Q1 answer |
| `q2` | `string` | ✅ | Reason chip selected in Step 2 |
| `audience` | `string` | ✅ | Audience preset key |
| `occasion` | `string` | ❌ | Occasion label (default `""`) |

```json
{
  "q1": "My child",
  "q2": "I want to celebrate who they are becoming",
  "audience": "👶  Kids — Wonder-filled · Simple words",
  "occasion": "🎂  Birthday"
}
```

#### Response — `ChipsResponse`

```json
{
  "chips": [
    "Warm and tender",
    "Playful and adventurous",
    "Bittersweet and nostalgic",
    "Triumphant and proud",
    "Magical and wonder-filled",
    "Quiet and deeply intimate"
  ],
  "source": "ai"
}
```

---

### 11. POST `/quick/chips/q5-setting`

**Step 5 — "What real-life setting grounds the story?"**  
Triggered after the user selects a Q4 tone chip. Returns 6 setting chips.

#### Request Body — `QuickQ5ChipsRequest`

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `q1` | `string` | ✅ | Q1 answer |
| `q2` | `string` | ✅ | Q2 reason chip |
| `q4` | `string` | ✅ | Tone chip selected in Step 4 |
| `occasion` | `string` | ❌ | Occasion label (default `""`) |
| `audience` | `string` | ❌ | Audience preset key (default `""`, improves chip quality) |

```json
{
  "q1": "My child",
  "q2": "I want to celebrate who they are becoming",
  "q4": "Triumphant and proud",
  "occasion": "🎂  Birthday",
  "audience": "👶  Kids — Wonder-filled · Simple words"
}
```

#### Response — `ChipsResponse`

```json
{
  "chips": [
    "A quiet evening at home",
    "A childhood neighborhood revisited",
    "A long train or bus journey",
    "A family gathering after years apart",
    "A difficult day that turns hopeful",
    "An ordinary day made meaningful"
  ],
  "source": "ai"
}
```

---

### 12. POST `/quick/chips/q6-quirks`

**Step 6 — "Pick 3 personality quirks."**  
Triggered in parallel with Q5 (after Q4 is selected). Returns 12 quirk chips — the user picks exactly **3**.

#### Request Body — `QuickQ6ChipsRequest`

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `q1` | `string` | ✅ | Q1 answer |
| `q2` | `string` | ✅ | Q2 reason chip |
| `q4` | `string` | ✅ | Q4 tone chip |

```json
{
  "q1": "My child",
  "q2": "I want to celebrate who they are becoming",
  "q4": "Triumphant and proud"
}
```

#### Response — `ChipsResponse`

> Returns **12 chips**. User selects exactly **3**.

```json
{
  "chips": [
    "Always singing",
    "Makes everyone laugh",
    "Loves the rain",
    "Tells wild stories",
    "Never stops moving",
    "Remembers everything",
    "Gives the best hugs",
    "Obsessed with food",
    "Always reading",
    "Talks to animals",
    "Never on time",
    "First on the dance floor"
  ],
  "source": "ai"
}
```

---

### 13. POST `/quick/chips/q7-journey`

**Step 7 — "What inner journey does the main character take?"**  
Triggered after Q5 (setting) is selected. Returns 6 journey chips.

#### Request Body — `QuickQ7ChipsRequest`

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `q1` | `string` | ✅ | Q1 answer |
| `q2` | `string` | ✅ | Q2 reason chip |
| `q4` | `string` | ✅ | Q4 tone chip |
| `q5` | `string` | ✅ | Setting chip selected in Step 5 |
| `occasion` | `string` | ❌ | Occasion label (default `""`) |

```json
{
  "q1": "My child",
  "q2": "I want to celebrate who they are becoming",
  "q4": "Triumphant and proud",
  "q5": "A childhood neighborhood revisited",
  "occasion": "🎂  Birthday"
}
```

#### Response — `ChipsResponse`

```json
{
  "chips": [
    "They find their courage",
    "They learn they are enough",
    "They forgive and are freed",
    "They discover hidden strength",
    "They find their way home",
    "They choose love over fear"
  ],
  "source": "ai"
}
```

---

### 14. POST `/quick/chips/q8-ending`

**Step 8 — "How should the reader feel at the end?"**  
Triggered after Q7 (journey) is selected. Returns 6 ending feel chips.

#### Request Body — `QuickQ8ChipsRequest`

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `q1` | `string` | ✅ | Q1 answer |
| `q2` | `string` | ✅ | Q2 reason chip |
| `q4` | `string` | ✅ | Q4 tone chip |
| `q7` | `string` | ✅ | Journey chip selected in Step 7 |
| `occasion` | `string` | ❌ | Occasion label (default `""`) |

```json
{
  "q1": "My child",
  "q2": "I want to celebrate who they are becoming",
  "q4": "Triumphant and proud",
  "q7": "They discover hidden strength",
  "occasion": "🎂  Birthday"
}
```

#### Response — `ChipsResponse`

```json
{
  "chips": [
    "Hopeful and uplifted",
    "Moved to tears (the good kind)",
    "Deeply seen and understood",
    "Inspired to be braver",
    "Wrapped in warmth and love",
    "At peace with everything"
  ],
  "source": "ai"
}
```

---

## Story Context

### 15. POST `/quick/story-context`

Before calling this endpoint, collect:
- `recipient_name`
- `author_name`
- `occasion_date` when the selected occasion is date-bound

Recommended:
- `author_relationship`
- `occasion`

Aggregates all Q1–Q8 answers and art style into a canonical **story context string**.  
Call this after collecting all questionnaire answers.  
The returned `story_context` is passed to `/quick/generate-s3`, `/quick/title`, and `/quick/cover-s3`.

#### Request Body — `QuickStoryContextRequest`

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `q1` | `string` | ✅ | Who the story is for |
| `q2` | `string` | ✅ | Reason chip |
| `q3_audience` | `string` | ✅ | Audience preset key |
| `q4_tone` | `string` | ✅ | Tone chip |
| `q5_setting` | `string` | ✅ | Setting chip |
| `q6_quirks` | `string[]` | ✅ | Exactly 3 quirk chips |
| `q7_journey` | `string` | ✅ | Journey chip |
| `q8_ending` | `string` | ✅ | Ending feel chip |
| `art_style` | `string` | ✅ | Art style key from `GET /quick/art-styles` |
| `story_prompt` | `string` | ❌ | Optional free-text story concept (default `""`) |

```json
{
  "q1": "My child",
  "q2": "I want to celebrate who they are becoming",
  "q3_audience": "👶  Kids — Wonder-filled · Simple words",
  "q4_tone": "Triumphant and proud",
  "q5_setting": "A childhood neighborhood revisited",
  "q6_quirks": ["Always singing", "Makes everyone laugh", "Gives the best hugs"],
  "q7_journey": "They discover hidden strength",
  "q8_ending": "Wrapped in warmth and love",
  "art_style": "Watercolour — Soft · Emotional · Default ✓",
  "story_prompt": "",
  "occasion": "ðŸŽ‚  Birthday",
  "recipient_name": "Aria",
  "author_name": "Maya",
  "author_relationship": "Mom",
  "occasion_date": "2018-05-11"
}
```

#### Response — `QuickStoryContextResponse`

| Field | Type | Description |
|-------|------|-------------|
| `story_context` | `string` | Structured multi-line story brief — pass this to generate/title/cover endpoints |

```json
{
  "story_context": "FOR: My child\nREASON: I want to celebrate who they are becoming\nAUDIENCE: 👶  Kids — Wonder-filled · Simple words\nTONE: Triumphant and proud\nSETTING: A childhood neighborhood revisited\nQUIRKS: Always singing · Makes everyone laugh · Gives the best hugs\nJOURNEY: They discover hidden strength\nENDING: Wrapped in warmth and love\nART STYLE: Watercolour — Soft · Emotional · Default ✓"
}
```

---

## Generation (S3 Flow)

### 16. POST `/quick/generate-s3`

Starts the full Quick Mode story + image generation pipeline as a background job.

**Prerequisites:**
1. Upload character photos via `POST /sm-characters/upload` (provide `name`, `desc`, photo).
2. Collect all Q1–Q8 answers and art style.
3. Call this endpoint — generation starts immediately in the background.
4. Poll `GET /quick/generate/status/{task_id}` until `status == "completed"`.

Character photos and descriptions are fetched from S3 automatically using `user_id + name`.

This request now also carries identity and mapping data:
- `recipient_name`
- `author_name`
- `author_relationship` when available
- `occasion_date` for date-bound occasions
- `relations` to map uploaded characters to `Recipient`, `Author`, or supporting roles

Use `names` in the request body for uploaded character names. The backend derives `QuickCharacterRef` objects internally.

#### Request Body — `QuickGenerateS3Request`

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `user_id` | `string` | ✅ | Your unique user ID — same as used in `POST /sm-characters/upload` |
| `occasion` | `string` | ❌ | Occasion from `GET /quick/occasions` (default `""`) |
| `q1` | `string` | ❌ | Q1 — who the story is for |
| `q2` | `string` | ❌ | Q2 — reason chip |
| `q3_audience` | `string` | ❌ | Q3 — audience preset key |
| `q4_tone` | `string` | ❌ | Q4 — tone chip |
| `q5_setting` | `string` | ❌ | Q5 — setting chip |
| `q6_quirks` | `string[]` | ❌ | Q6 — exactly 3 quirk chips |
| `q7_journey` | `string` | ❌ | Q7 — journey chip |
| `q8_ending` | `string` | ❌ | Q8 — ending feel chip |
| `art_style` | `string` | ❌ | Art style key |
| `characters` | `QuickCharacterRef[]` | ✅ | 1–3 characters — name must match `POST /sm-characters/upload` |
| `story_prompt` | `string` | ❌ | Optional free-text story concept (default `""`) |
| `voice_mode` | `string` | ❌ | Narrative POV key from `GET /quick/voice-modes` (defaults to first mode) |
| `num_pages` | `integer \| null` | ❌ | Override page count (normally set by audience preset) |

**`QuickCharacterRef`**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | `string` | ✅ | Must match `character_name` used in `POST /sm-characters/upload` |

```json
{
  "user_id": "user_abc123",
  "occasion": "🎂  Birthday",
  "q1": "My child",
  "q2": "I want to celebrate who they are becoming",
  "q3_audience": "👶  Kids — Wonder-filled · Simple words",
  "q4_tone": "Triumphant and proud",
  "q5_setting": "A childhood neighborhood revisited",
  "q6_quirks": ["Always singing", "Makes everyone laugh", "Gives the best hugs"],
  "q7_journey": "They discover hidden strength",
  "q8_ending": "Wrapped in warmth and love",
  "art_style": "Watercolour — Soft · Emotional · Default ✓",
  "names": ["Aria", "Maya"],
  "story_prompt": "",
  "voice_mode": "✉️  From Me To You",
  "num_pages": null,
  "recipient_name": "Aria",
  "author_name": "Maya",
  "author_relationship": "Mom",
  "author_in_story": true,
  "occasion_date": "2018-05-11",
  "relations": {
    "Aria": "Recipient",
    "Maya": "Author"
  }
}
```

#### Response — `GenerateStartResponse`

```json
{
  "task_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "mode": "quick",
  "message": "Quick Mode (S3) generation started. Poll /quick/generate/status/{task_id}"
}
```

---

### 17. GET `/quick/generate/status/{task_id}`

Poll this endpoint after calling `POST /quick/generate-s3`.  
**No request body — `task_id` is a path parameter.**

#### Path Parameters

| Param | Type | Description |
|-------|------|-------------|
| `task_id` | `string` | The `task_id` returned by `POST /quick/generate-s3` |

**Example:** `GET /quick/generate/status/3fa85f64-5717-4562-b3fc-2c963f66afa6`

#### Response — `GenerateStatusResponse`

```json
{
  "task_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "mode": "quick",
  "status": "completed",
  "progress": 1.0,
  "total_pages": 8,
  "pages_b64": ["<base64-jpeg-page-1>", "...", "<base64-jpeg-page-8>"],
  "error": null
}
```

> **Status lifecycle:** `pending` → `running` → `completed` | `failed`

---

## Title Generation

### 18. POST `/quick/title`

Generates 6 unique book title candidates for the completed story.  
Provide the `story_context` string returned by `POST /quick/story-context`.

#### Request Body — `QuickTitleRequest`

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `story_context` | `string` | ✅ | The full story_context string from `POST /quick/story-context` |
| `occasion` | `string` | ❌ | Occasion used in the story — improves title relevance (default `""`) |
| `q1` | `string` | ❌ | Q1 (who it is for) — improves title relevance (default `""`) |

```json
{
  "story_context": "FOR: My child\nREASON: I want to celebrate who they are becoming\nTONE: Triumphant and proud\nSETTING: A childhood neighborhood revisited\nJOURNEY: They discover hidden strength\nENDING: Wrapped in warmth and love",
  "occasion": "🎂  Birthday",
  "q1": "My child"
}
```

#### Response — `QuickTitleResponse`

| Field | Type | Description |
|-------|------|-------------|
| `titles` | `string[]` | 6 unique book title candidates (2–5 words each) |

```json
{
  "titles": [
    "The Day She Knew",
    "What You Always Were",
    "A World Made For You",
    "The Brave Little Heart",
    "Her Strength All Along",
    "Moments That Made Her"
  ]
}
```

---

## Cover + Back Cover

### 19. POST `/quick/cover-s3`

Generates the cover image and back cover image for a completed Quick Mode book.  
Character photos are fetched from S3 automatically — no `image_b64` needed.

**Prerequisites:**
- Characters must have been uploaded via `POST /sm-characters/upload`.
- `story_context` must be the string returned by `POST /quick/story-context`.
- `art_style` must match the style used for story page generation.

#### Request Body — `QuickCoverS3Request`

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `user_id` | `string` | ✅ | Your user ID — same as used in `POST /sm-characters/upload` |
| `story_context` | `string` | ✅ | Story context string from `POST /quick/story-context` |
| `characters` | `QuickCharacterRef[]` | ✅ | 1–2 character references — name must match uploaded character |
| `art_style` | `string` | ✅ | Art style key — must match the style used for story pages |
| `story_title` | `string` | ❌ | Pre-set title. If empty, generated automatically (default `""`) |
| `occasion` | `string` | ❌ | Occasion — improves title generation (default `""`) |
| `q1` | `string` | ❌ | Q1 (who) — improves title generation (default `""`) |
| `qr_url` | `string \| null` | ❌ | URL for back-cover QR code. Defaults to `https://talescraftco.com/` |

```json
{
  "user_id": "user_abc123",
  "story_context": "FOR: My child\nREASON: I want to celebrate who they are becoming\nTONE: Triumphant and proud\nSETTING: A childhood neighborhood revisited\nJOURNEY: They discover hidden strength\nENDING: Wrapped in warmth and love",
  "characters": [
    { "name": "Aria" }
  ],
  "art_style": "Watercolour — Soft · Emotional · Default ✓",
  "story_title": "The Day She Knew",
  "occasion": "🎂  Birthday",
  "q1": "My child",
  "qr_url": null
}
```

#### Response — `CoverBackResponse`

```json
{
  "title": "The Day She Knew",
  "back_blurb": "Some stories begin in the places we almost forgot. This is the story of a child who didn't know how brave she already was — until the day the world showed her.",
  "cover_b64": "<base64-jpeg-cover>",
  "back_b64": "<base64-jpeg-back-cover>",
  "cover_prompt": "A wide shot of @Aria[bright yellow dress, windswept hair, beaming smile], running down a sun-drenched street ...",
  "back_prompt": "A soft watercolour landscape of a golden childhood neighborhood at dusk ...",
  "error": null
}
```

---

## Complete Flow Reference

```
Step 0  (optional)  GET  /quick/occasions            → pick occasion → auto-fill q1, q2, q4
Step 1              GET  /quick/who-choices           → pick q1
Step 1b (optional)  GET  /quick/auto-audience?q1=... → recommended q3_audience
Step 1c (optional)  GET  /quick/auto-voice-mode?q1=. → recommended voice_mode
Step 2              GET  /quick/audience-presets      → pick q3_audience
Step 3              POST /quick/chips/q2-reason       → pick q2 from chips
Step 4              POST /quick/chips/q4-tone         → pick q4_tone from chips
Step 5a             POST /quick/chips/q5-setting      → pick q5_setting from chips
Step 5b (parallel)  POST /quick/chips/q6-quirks       → pick 3 from chips → q6_quirks
Step 6              POST /quick/chips/q7-journey      → pick q7_journey from chips
Step 7              POST /quick/chips/q8-ending       → pick q8_ending from chips
Step 8              GET  /quick/art-styles            → pick art_style
Step 9              POST /sm-characters/upload        → upload character photos (user_id + name + desc + photo)
Step 10             POST /quick/story-context         → get story_context string
Step 11             POST /quick/title                 → pick a title from 6 candidates
Step 12             POST /quick/generate-s3           → starts generation, returns task_id
Step 13 (poll)      GET  /quick/generate/status/{id} → poll until completed
Step 14             POST /quick/cover-s3              → generate cover + back cover images
```
