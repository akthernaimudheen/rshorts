import json
import logging
import os
import re
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

import llm_backend
import scene_vision

log = logging.getLogger("visual_intelligence")

STOPWORDS = {"a", "an", "the", "in", "on", "at", "of", "and", "or", "with", "that", "this", "is", "are", "be", "to", "for", "from", "by"}

def generate_query_ensemble(primary_query: str, must_show: scene_vision.MustShow | None = None) -> list[str]:
    """Deterministically generates up to 3 retrieval angles from primary query and MustShow.
    
    Query A: DIRECT (authoritative primary query from planner)
    Query B: SUBJECT + CONTEXT/SETTING
    Query C: ACTION + ENVIRONMENT/SETTING
    """
    if not primary_query:
        return []
    
    clean_a = " ".join([t for t in re.findall(r'[a-zA-Z0-9]+', primary_query.strip()) if t.lower() not in STOPWORDS][:4])
    if not clean_a:
        clean_a = primary_query.strip()
    queries = [clean_a]
    seen = {clean_a.lower(), primary_query.strip().lower()}
    
    if must_show is not None:
        sub = (getattr(must_show, "subject", "") or "").strip()
        act = (getattr(must_show, "action", "") or "").strip()
        setg = (getattr(must_show, "setting", "") or "").strip()
        
        # Query B: Subject + Context / Setting
        if sub:
            sub_tokens = [w for w in re.findall(r'[a-zA-Z0-9]+', sub.lower()) if w not in STOPWORDS]
            setg_tokens = [w for w in re.findall(r'[a-zA-Z0-9]+', setg.lower()) if w not in STOPWORDS] if setg else []
            combined_b = (sub_tokens[:2] + setg_tokens[:2]) if setg_tokens else sub_tokens[:4]
            if combined_b:
                q_b = " ".join(combined_b)
                if q_b.lower() not in seen and len(q_b) >= 3:
                    queries.append(q_b)
                    seen.add(q_b.lower())
        
        # Query C: Action + Setting / Environment
        if act:
            act_tokens = [w for w in re.findall(r'[a-zA-Z0-9]+', act.lower()) if w not in STOPWORDS]
            setg_tokens = [w for w in re.findall(r'[a-zA-Z0-9]+', setg.lower()) if w not in STOPWORDS] if setg else []
            combined_c = (act_tokens[:2] + setg_tokens[:2]) if setg_tokens else act_tokens[:4]
            if combined_c:
                q_c = " ".join(combined_c)
                if q_c.lower() not in seen and len(q_c) >= 3:
                    queries.append(q_c)
                    seen.add(q_c.lower())
                    
    return queries[:3]



# ---------------------------------------------------------------------------
# AI Visual Specification (Phase 5.5 Step 3)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class AIVisualSpecification:
    """Strict, structured specification derived from MustShow for generative visuals."""
    subject: str
    action_or_state: str
    environment: str
    spatial_relationship: str
    composition: str
    important_context: str
    prohibited_elements: list[str]

    def prompt(self, feedback_rejection: str = "") -> str:
        prohibited = list(self.prohibited_elements)
        if feedback_rejection:
            prohibited.append(f"rejected element: {feedback_rejection}")
        prohibited_str = ", ".join(prohibited) if prohibited else "none"

        return (
            f"SUBJECT: {self.subject}\n"
            f"STATE/ACTION: {self.action_or_state}\n"
            f"ENVIRONMENT: {self.environment}\n"
            f"RELATIONSHIP: {self.spatial_relationship}\n"
            f"CAMERA/COMPOSITION: {self.composition}\n"
            f"IMPORTANT CONTEXT: {self.important_context}\n"
            f"MUST NOT CONTAIN: {prohibited_str}"
        )


def build_ai_visual_spec(
    must_show: scene_vision.MustShow | None,
    query: str = "",
    narration: str = "",
    context: str = "",
    feedback_rejection: str = ""
) -> AIVisualSpecification:
    """Construct an AIVisualSpecification derived strictly from MustShow data."""
    subject = (getattr(must_show, "subject", "") or "").strip()
    action = (getattr(must_show, "action", "") or "").strip()
    setting = (getattr(must_show, "setting", "") or "").strip()
    rel = (getattr(must_show, "relationship", "") or "").strip()
    forbidden = list(getattr(must_show, "forbidden", []) or [])

    if not subject and query:
        subject = query.strip()
    if not subject:
        subject = "scientific celestial or geological phenomenon"
    if not action:
        action = "physical state or transformation occurring"
    if not setting:
        setting = "scientific deep space or subterranean environment"
    if not rel:
        rel = f"{subject} visibly situated in {setting}"

    composition = "vertical 9:16 scientific, cinematic photorealistic composition, subject clearly visible and framed, no text"

    prohibited = [
        "text", "captions", "typography", "letters", "watermark", "logo",
        "human face looking at camera", "cartoon", "illustration", "fantasy spacecraft",
        "explosions", "generic unrelated stock"
    ]
    for f in forbidden:
        if f and f.lower() not in [p.lower() for p in prohibited]:
            prohibited.append(f.lower())

    important_context = narration.strip() or context.strip() or query.strip()

    return AIVisualSpecification(
        subject=subject,
        action_or_state=action,
        environment=setting,
        spatial_relationship=rel,
        composition=composition,
        important_context=important_context,
        prohibited_elements=prohibited
    )


# ---------------------------------------------------------------------------
# Visual Feasibility Classification (Phase 5.4 Directive 5 & 14)
# ---------------------------------------------------------------------------
FEASIBILITY_FILMABLE_COMMON = "FILMABLE_COMMON"
FEASIBILITY_FILMABLE_RARE = "FILMABLE_RARE"
FEASIBILITY_SCIENTIFIC = "SCIENTIFIC"
FEASIBILITY_SPECULATIVE = "SPECULATIVE"
FEASIBILITY_ABSTRACT = "ABSTRACT"

SPECULATIVE_TERMS = {
    "cosmic", "rogue", "interstellar", "sun vanished", "sun disappears",
    "without gravity", "zero gravity", "deep space", "space void",
    "planet drifting", "earth flying", "orbit", "solar system", "extraterrestrial",
    "supernova", "black hole", "wormhole", "alien", "dystopian", "apocalypse"
}

SCIENTIFIC_TERMS = {
    "microbe", "microbes", "microscopic", "bacteria", "cellular", "molecule",
    "molecular", "atom", "atomic", "dna", "hydrothermal", "geothermal",
    "extremophile", "organism", "nitrogen", "solidifying", "gas solidifying",
    "atmosphere freezing", "chemical reaction", "microscope", "laboratory"
}

FILMABLE_RARE_TERMS = {
    "volcano", "volcanic", "vent", "deep ocean", "ocean floor", "abyss",
    "glacier", "ice sheet", "subzero", "arctic", "antarctica", "tundra",
    "eclipse", "aurora", "meteor", "asteroid", "tornado", "tsunami"
}

ABSTRACT_TERMS = {
    "time passing", "concept", "metaphor", "numbers", "symbol", "diagram",
    "infinite", "eternity", "void", "darkness", "mind", "thought"
}


def classify_visual_feasibility(must_show: scene_vision.MustShow | None, query: str = "") -> str:
    """Classify the visual feasibility of a requirement (Directive 5).
    
    A. FILMABLE_COMMON: Prefer stock (e.g. employee typing, city street).
    B. FILMABLE_RARE: Try stock and real scientific sources (e.g. hydrothermal vent, arctic storm).
    C. SCIENTIFIC: Prefer authoritative scientific imagery/visualization (e.g. bacteria, cell).
    D. SPECULATIVE: AI-generated visualization or simulation (e.g. Earth leaving orbit).
    E. ABSTRACT: Stock or controlled procedural visual (e.g. time passing).
    """
    if not must_show and not query:
        return FEASIBILITY_FILMABLE_COMMON
        
    text = " ".join([
        getattr(must_show, "subject", "") or "",
        getattr(must_show, "action", "") or "",
        getattr(must_show, "setting", "") or "",
        getattr(must_show, "relationship", "") or "",
        query or ""
    ]).lower()

    words = set(re.findall(r'[a-zA-Z0-9]+', text))

    # 1. Check SPECULATIVE (highest escalation trigger)
    for term in SPECULATIVE_TERMS:
        if " " in term:
            if term in text:
                return FEASIBILITY_SPECULATIVE
        elif term in words:
            return FEASIBILITY_SPECULATIVE

    # 2. Check SCIENTIFIC
    for term in SCIENTIFIC_TERMS:
        if " " in term:
            if term in text:
                return FEASIBILITY_SCIENTIFIC
        elif term in words:
            return FEASIBILITY_SCIENTIFIC

    # 3. Check FILMABLE_RARE
    for term in FILMABLE_RARE_TERMS:
        if " " in term:
            if term in text:
                return FEASIBILITY_FILMABLE_RARE
        elif term in words:
            return FEASIBILITY_FILMABLE_RARE

    # 4. Check ABSTRACT
    if getattr(must_show, "mode", "") == "conceptual":
        return FEASIBILITY_ABSTRACT
    for term in ABSTRACT_TERMS:
        if " " in term:
            if term in text:
                return FEASIBILITY_ABSTRACT
        elif term in words:
            return FEASIBILITY_ABSTRACT

    return FEASIBILITY_FILMABLE_COMMON


@dataclass
class VisualInterpretation:
    query: str
    must_show: scene_vision.MustShow
    evidence_type: str = "DIRECT"
    query_context: str = ""
    query_action: str = ""
    visual_feasibility: str = ""
    preferred_source: str = ""
    fallback_priority: list[str] = field(default_factory=list)
    concept: str = ""
    rationale: str = ""
    _custom_queries: list[str] = field(default_factory=list)

    def __post_init__(self):
        if not self.visual_feasibility:
            self.visual_feasibility = classify_visual_feasibility(self.must_show, self.query)
        if not self.preferred_source:
            if self.visual_feasibility == FEASIBILITY_SPECULATIVE:
                self.preferred_source = "AI_GENERATED"
            elif self.visual_feasibility == FEASIBILITY_SCIENTIFIC:
                self.preferred_source = "REAL_SOURCE"
            else:
                self.preferred_source = "STOCK"
        if not self.fallback_priority:
            if self.visual_feasibility in {FEASIBILITY_SPECULATIVE, FEASIBILITY_SCIENTIFIC, FEASIBILITY_FILMABLE_RARE}:
                self.fallback_priority = ["STOCK", "REAL_SOURCE", "AI_GENERATED", "PROCEDURAL"]
            else:
                self.fallback_priority = ["STOCK", "PROCEDURAL"]

    @property
    def queries(self) -> list[str]:
        if self._custom_queries:
            return self._custom_queries
        if self.query_context or self.query_action:
            qs = [self.query]
            if self.query_context and self.query_context.lower() not in [q.lower() for q in qs]:
                qs.append(self.query_context)
            if self.query_action and self.query_action.lower() not in [q.lower() for q in qs]:
                qs.append(self.query_action)
            return qs[:3]
        return generate_query_ensemble(self.query, self.must_show)

    @queries.setter
    def queries(self, val: list[str]) -> None:
        self._custom_queries = list(val)


class MustShowModel(BaseModel):
    subject: str = Field(default="", description="Who or what must be visible")
    action: str = Field(default="", description="What must be happening")
    relationship: str = Field(default="", description="Relationship that must be clear")
    setting: str = Field(default="", description="Setting the footage must be in")
    forbidden: list[str] = Field(default_factory=list, description="Excluded substitutions")
    mode: str = Field(default="", description="literal, conceptual or metaphorical")


class InterpretationModel(BaseModel):
    query: str = Field(description="Query A (Direct): 2-4 word concrete stock search query for the exact subject/action")
    query_context: str = Field(default="", description="Query B (Subject + Context): 2-4 word query focusing on subject in its setting/environment")
    query_action: str = Field(default="", description="Query C (Action + Environment): 2-4 word query focusing on the physical action or atmospheric process")
    must_show: MustShowModel = Field(description="Requirements for this query to be valid")
    evidence_type: str = Field(description="Must be exactly one of: DIRECT, CONTEXTUAL, CONCEPTUAL, METAPHORICAL")


class BeatPlanModel(BaseModel):
    interpretations: list[InterpretationModel] = Field(
        description="3-5 distinct visual interpretations for this beat",
        min_length=3, max_length=5
    )


class ShortVisualPlanModel(BaseModel):
    beats: list[BeatPlanModel] = Field(description="Visual plan for each beat in the script")


PROMPT = """You are a senior video editor and visual intelligence engine.
Your job is to read the narration of a short video and design 3 to 5 distinct VISUAL INTERPRETATIONS for EACH beat.
An interpretation is a way to illustrate the narration.

For each interpretation, provide:
1. query (Query A - DIRECT): a 2-4 word concrete, action-oriented search query for the exact subject/action.
   - PREFER concrete, filmable human actions and physical objects:
     GOOD: "person opening shop door" (NOT "morning shop door")
     GOOD: "employee entering spreadsheet data" (NOT "data entry frustration")
     GOOD: "customer service agent answering chat" (NOT "chatbot conversation office")
     GOOD: "office computers syncing data" (NOT "gears digital sync")
   - Do NOT use abstract emotions, 3D animations, cartoons, or metaphors in search queries.
2. query_context (Query B - SUBJECT/CONTEXT): 2-4 word query focusing on the subject in its specific environment/setting.
   - Example: "shopkeeper storefront morning" or "office worker spreadsheet".
3. query_action (Query C - ACTION/ENVIRONMENT): 2-4 word query focusing on the physical action or atmospheric process.
   - Example: "unlocking shop door" or "entering computer data".
4. must_show: the strict criteria that a matching clip MUST show to be acceptable for this interpretation.
5. evidence_type: The relevance hierarchy. Must be exactly one of:
   - DIRECT: Direct evidence of the narration subject/action.
   - CONTEXTUAL: Strong context related to the narration, e.g., the location or tools but not the exact action.
   - CONCEPTUAL: Broadly represents the idea, e.g., time passing, data flowing.
   - METAPHORICAL: Abstract representation, e.g., a vortex, a puzzle piece.

The system strongly prefers DIRECT EVIDENCE over others, so provide filmable, concrete physical queries.

CRITICAL PHYSICAL & CAUSAL INTEGRITY RULES:
- PRESERVE PHYSICAL/CAUSAL REALITY: The query and MustShow must strictly reflect the physical reality described in the narration.
  * For cosmic, astronomical, or zero-gravity phenomena ("without gravity", "Earth shoots forward into deep space", "rogue planet"), queries MUST focus on deep space, rogue planets, drifting celestial bodies, or floating objects in zero-g. NEVER generate terrestrial city architecture, skyline, buildings, or highway footage for space/void scenes.
  * For freezing atmospheres and subzero cold ("entire atmosphere freezes solid", "liquid air freezing into nitrogen"), queries must focus on icy landscapes, frost formation, or frozen nitrogen vapor. NEVER generate generic beverage, drink, kitchen pouring, or coffee footage.
- AVOID UNGROUNDED FRAGMENTATION: Do not isolate single words out of context (e.g., turning "rains down as liquid air" into kitchen "liquid pouring onto", or turning "stars moving" into city buildings). Always anchor queries to the subject entity.
- EXCLUDE DIRECT OPPOSITES IN FORBIDDEN: Always populate the `forbidden` list with obvious semantic contradictions:
  * For cold/freezing/solid: forbid ["liquid", "beverage", "drink", "cup", "summer", "warm", "green grass"].
  * For space/zero-gravity: forbid ["city", "building", "architecture", "skyline", "traffic", "ground", "daylight"].
  * For night/blackout: forbid ["sunny", "daylight", "bright sun", "blue sky"].

STORY CONTEXT:
{context}

SCRIPT BEATS:
{beats}

Ensure the interpretations are visually diverse across beats to prevent the final video from feeling repetitive.
"""

def enabled() -> bool:
    return (os.environ.get("RENDER_VISUAL_INTELLIGENCE", "false").strip().lower()
            in {"1", "true", "yes", "on"})


def plan_script(
    script_context: str,
    beats_narration: list[str],
    max_tokens: int = 4000,
    *,
    enabled_override: bool = False,
) -> list[list[VisualInterpretation]]:
    """Generates 3-5 visual interpretations for each beat in the script."""
    
    if not enabled() and not enabled_override:
        return []

    beats_text = "\n".join([f"Beat {i+1}: {narration}" for i, narration in enumerate(beats_narration)])
    
    prompt = PROMPT.format(context=script_context, beats=beats_text)
    
    try:
        # Use llm_backend to call the model and enforce the schema
        raw_plan, cost = llm_backend.generate_json(
            prompt=prompt,
            schema=ShortVisualPlanModel,
            max_output_tokens=max_tokens
        )
        plan = ShortVisualPlanModel(**raw_plan)
        
        result = []
        for beat_plan in plan.beats:
            interpretations = []
            for interp in beat_plan.interpretations:
                must_show = scene_vision.MustShow(
                    subject=interp.must_show.subject,
                    action=interp.must_show.action,
                    relationship=interp.must_show.relationship,
                    setting=interp.must_show.setting,
                    forbidden=tuple(interp.must_show.forbidden),
                    mode=interp.must_show.mode
                )
                interpretations.append(VisualInterpretation(
                    query=interp.query, 
                    must_show=must_show,
                    evidence_type=interp.evidence_type.upper(),
                    query_context=getattr(interp, "query_context", "") or "",
                    query_action=getattr(interp, "query_action", "") or ""
                ))
            result.append(interpretations)
        return result
    except Exception as e:
        log.error(f"Visual planning failed: {e}")
        return []
