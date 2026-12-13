"""voice_labeler — offline speaker-labelled transcription for the memory aid."""
from .config import Config
from .pipeline import CancelledError, StageError, VERSION, VoiceLabeler

__all__ = ["VoiceLabeler", "Config", "CancelledError", "StageError", "VERSION"]
__version__ = VERSION
