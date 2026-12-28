"""arcfront-voice: the voice capture + eval layer for Arcfront's Decision-Arc stack.

Turns real spoken healthcare work into per-turn, verifiable eval data — the same
"every turn from situation to outcome" model Arcfront already applies to text/workflow
records, extended to real-time speech.
"""

__version__ = "0.1.0"

from arcfront_voice.config.schema import PracticeConfig, load_practice
from arcfront_voice.runtime.engine import ConversationEngine, Conversation
from arcfront_voice.eval.scorecard import Scorecard, score_conversation

__all__ = [
    "PracticeConfig",
    "load_practice",
    "ConversationEngine",
    "Conversation",
    "Scorecard",
    "score_conversation",
]
