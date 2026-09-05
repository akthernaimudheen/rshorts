"""voice_config.py — which narration voices may run, and where.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Amy (`en_US-amy-medium`) is enabled for LOCAL AND PRIVATE-BETA TESTING ONLY.
Its commercial licence status is **unverified** and this module is what stops
that fact from being forgotten.

WHY A WHOLE MODULE FOR ONE FLAG
-------------------------------
Three separate conditions have to hold before a voice may be used, and they
fail for different reasons:

1. `PIPER_ENABLED=true` — the operator switch. Off by default.
2. The environment is development, test or private preview — never production.
3. The model files are actually on disk.

Production additionally requires `VOICE_COMMERCIAL_CLEARANCE`, which is not set
anywhere in this repository and must not be. It exists so that enabling a voice
in production is a deliberate, auditable act by someone who has read the licence
— not a side effect of copying a `.env` between environments, which is exactly
how an unverified dependency reaches customers.

HOW PIPER IS INVOKED
--------------------
As a separate command-line process, never imported. This is an architectural
boundary, not a legal exemption. Engine versions, distribution arrangements,
voice weights, datasets and generated output need separate review. The local
test gate is product policy, not a grant of rights.
"""

import os
import shutil

# --------------------------------------------------------------------------- #
# the catalogue
# --------------------------------------------------------------------------- #

VOICES = {
    "amy": {
        "id": "en_US-amy-medium",
        "model": "en_US-amy-medium.onnx",
        "config": "en_US-amy-medium.onnx.json",
        # Shown in the interface. The suffix is not decoration: a tester who
        # sees "Private test voice" will not put its output in an advert.
        "label": "Amy · Private test voice",
        "language": "en_US",
        "engine": "piper",
        "engine_licence": "GPL-3.0-or-later (invoked as a separate process)",
        "model_card": (
            "https://huggingface.co/rhasspy/piper-voices/blob/main/en/en_US/"
            "amy/medium/MODEL_CARD"),
        # The model card points elsewhere for the dataset licence and does not
        # itself grant commercial rights, so this stays "unverified". Not
        # "restricted" (we have not established it is forbidden) and certainly
        # not "cleared".
        "commercial_status": "unverified",
        "commercial_note": (
            "The model card refers to a separate dataset licence which has not "
            "been reviewed. Amy is NOT commercially cleared. Private beta and "
            "local testing only."),
    },
}

# Environments where an unverified voice may run at all.
PERMITTED_ENVIRONMENTS = {"development", "test", "preview", "private_preview"}

CLEARANCE_VAR = "VOICE_COMMERCIAL_CLEARANCE"


def _flag(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip().lower()


def piper_enabled() -> bool:
    """The operator switch. Defaults to OFF."""
    return _flag("PIPER_ENABLED", "false") in ("1", "true", "yes")


def environment() -> str:
    return _flag("APP_ENV", "development") or "development"


def is_production() -> bool:
    return environment() == "production"


def has_commercial_clearance() -> bool:
    """Set only by someone who has reviewed the licence.

    Never set in this repository, never set by code, and deliberately not
    defaulted from anything else."""
    return _flag(CLEARANCE_VAR) in ("1", "true", "yes")


def voices_dir() -> str:
    return os.path.abspath(os.environ.get(
        "PIPER_VOICES_DIR",
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "assets", "piper_voices")))


def executable() -> str | None:
    """Resolve the separately installed CLI; never import the engine."""
    configured = os.environ.get("PIPER_BINARY", "").strip()
    if configured:
        return shutil.which(configured)
    local = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         ".venv", "bin", "piper")
    return shutil.which("piper") or shutil.which(local)


def model_files(voice: str) -> tuple[str, str] | None:
    spec = VOICES.get(voice)
    if not spec:
        return None
    base = voices_dir()
    return (os.path.join(base, spec["model"]),
            os.path.join(base, spec["config"]))


def files_present(voice: str) -> bool:
    """Both the weights and the config. A missing .json fails deep inside
    Piper with an unhelpful message, long after credits are reserved."""
    paths = model_files(voice)
    if not paths:
        return False
    return all(os.path.isfile(p) and os.path.getsize(p) > 0 for p in paths)


# --------------------------------------------------------------------------- #
# the decision
# --------------------------------------------------------------------------- #

def voice_refusal(voice: str) -> str | None:
    """Why this voice may not be used, or None if it may.

    Returns a reason rather than a bool so the caller can tell a tester
    "switch PIPER_ENABLED on" instead of "unavailable"."""
    spec = VOICES.get(voice)
    if spec is None:
        return f"Unknown voice {voice!r}."

    if not piper_enabled():
        return ("Narration is switched off. Set PIPER_ENABLED=true to use it "
                "in a development or private-beta environment.")

    if is_production():
        # The important branch. An unverified voice in production needs a
        # human to have said so explicitly.
        if spec["commercial_status"] != "cleared" and not has_commercial_clearance():
            return (f"Voice {spec['id']} has commercial status "
                    f"'{spec['commercial_status']}' and cannot run in "
                    f"production without {CLEARANCE_VAR}.")
    elif environment() not in PERMITTED_ENVIRONMENTS:
        return (f"Narration is not permitted in the {environment()!r} "
                f"environment.")

    if not files_present(voice):
        return (f"Voice model {spec['id']} is not installed. "
                "Ask the operator to install its model and configuration.")

    if not executable():
        return "Narration engine is not installed. Ask the operator to install Piper."

    return None


def voice_available(voice: str) -> bool:
    return voice_refusal(voice) is None


def available_voices() -> list:
    return [name for name in VOICES if voice_available(name)]


def describe(voice: str) -> dict:
    """Everything the interface needs, including why it cannot be used."""
    spec = VOICES.get(voice)
    if not spec:
        return {"id": voice, "available": False, "reason": "unknown voice"}
    refusal = voice_refusal(voice)
    return {
        "id": voice,
        "modelId": spec["id"],
        "label": spec["label"],
        "available": refusal is None,
        "reason": refusal,
        "commercialStatus": spec["commercial_status"],
        "commercialNote": spec["commercial_note"],
        "modelCard": spec["model_card"],
        "engineLicence": spec["engine_licence"],
    }


def catalogue() -> list:
    return [describe(name) for name in VOICES]


def default_voice() -> str:
    """The configured default, falling back to any usable voice."""
    configured = os.environ.get("PIPER_DEFAULT_VOICE", "amy")
    if voice_available(configured):
        return configured
    usable = available_voices()
    return usable[0] if usable else configured


def assert_startup_safe(log=None) -> list:
    """Called at process start. Returns warnings; raises only on the one
    combination that must never boot.

    Production with an unverified voice enabled and no clearance is a hard
    refusal rather than a warning: a warning in a log nobody reads is how an
    unlicensed voice ends up in a customer's advert.
    """
    warnings = []
    if not piper_enabled():
        return warnings

    for name, spec in VOICES.items():
        if is_production() and spec["commercial_status"] != "cleared" \
                and not has_commercial_clearance():
            raise RuntimeError(
                f"Refusing to start: PIPER_ENABLED=true in production with "
                f"voice {spec['id']} whose commercial status is "
                f"'{spec['commercial_status']}'. Set {CLEARANCE_VAR}=true only "
                f"after reviewing {spec['model_card']} and the dataset licence "
                f"it refers to.")
        if not files_present(name):
            message = (f"Voice {spec['id']} is enabled but its model files are "
                       f"missing from {voices_dir()}; narration will be "
                       f"refused.")
            warnings.append(message)
            if log:
                log.warning(message)

    if warnings is not None and log and not is_production():
        log.info("narration enabled with unverified voice(s): %s",
                 ", ".join(VOICES[n]["id"] for n in VOICES))
    return warnings
