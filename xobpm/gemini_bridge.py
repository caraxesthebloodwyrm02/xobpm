"""xobpm.gemini_bridge — Gemini Interactions & Live API Integration Layer.

Bridges xobpm Apparat SISA governance, DSP parameter sweeps, and live audio
session space creation to the Gemini Interactions API and Gemini Live API:
* Gemini Interactions API (`gemini-3.6-flash`, `gemini-3.1-pro-preview`):
  - Function calling declarations for all xobpm MCP tools
  - Structured step execution (`function_call` -> `function_result`)
  - Streaming delta listener for DSP parameter automation
* Gemini Live API (`gemini-3.1-flash-live-preview`, `gemini-3.5-live-translate-preview`):
  - Bidirectional audio streaming integration (16kHz PCM input, 24kHz PCM output)
  - Dynamic 'Create Space' backoff and rate-throttling on network jitter / GoAway
  - Voice Activity Detection (VAD) interruption and audio queue flushing
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .mcp_server import XobpmMcpServer
from .session import LiveSession


@dataclass
class GeminiFunctionDeclaration:
    """Standardized representation of a Gemini Interactions API tool function."""

    name: str
    description: str
    parameters: dict[str, Any]


class GeminiInteractionsBridge:
    """Adapts xobpm MCP governance tools for Google Gemini Interactions API."""

    def __init__(self, mcp_server: XobpmMcpServer | None = None):
        self.mcp = mcp_server or XobpmMcpServer()

    def get_function_declarations(self) -> list[dict[str, Any]]:
        """Converts xobpm MCP tool schemas into Gemini Interactions API function declarations."""
        declarations = []
        for tool in self.mcp.get_tool_definitions():
            declarations.append({
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["inputSchema"],
            })
        return declarations

    def execute_function_call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Executes a Gemini function_call step and returns the function_result dictionary."""
        result = self.mcp.handle_tool_call(name, arguments)
        return {
            "name": name,
            "response": {"result": result},
        }


class GeminiLiveApiBridge:
    """Manages Gemini Live API bidirectional streaming parameters and space-creation backoff."""

    RECOMMENDED_LIVE_MODEL = "gemini-3.1-flash-live-preview"
    TRANSLATION_LIVE_MODEL = "gemini-3.5-live-translate-preview"

    def __init__(self, session: LiveSession | None = None):
        self.session = session or LiveSession("gemini-live-session-01")
        self.audio_input_mime = "audio/pcm;rate=16000"
        self.audio_output_mime = "audio/pcm;rate=24000"
        self.active_model = self.RECOMMENDED_LIVE_MODEL
        self.thinking_level = "minimal"

    def build_live_connect_config(
        self,
        voice_name: str = "Puck",
        enable_transcription: bool = True,
        target_language_code: str | None = None,
    ) -> dict[str, Any]:
        """Generates the connection configuration dictionary for Gemini Live API WebSocket connect."""
        config: dict[str, Any] = {
            "model": self.TRANSLATION_LIVE_MODEL if target_language_code else self.active_model,
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {
                            "voiceName": voice_name,
                        }
                    }
                },
                "thinkingConfig": {
                    "thinkingLevel": self.thinking_level,
                },
            },
            "systemInstruction": {
                "parts": [
                    {
                        "text": "You are xobpm Gemini Live Audio Controller. Manage acoustic parameters and space creation with precision."
                    }
                ]
            },
        }

        if enable_transcription:
            config["inputAudioTranscription"] = {}
            config["outputAudioTranscription"] = {}

        if target_language_code:
            config["generationConfig"]["translationConfig"] = {
                "targetLanguageCode": target_language_code,
                "echoTargetLanguage": True,
            }

        return config

    def adapt_streaming_to_health_stress(self, delta_health: float, delta_trust: float) -> dict[str, Any]:
        """Applies xobpm dynamic space creation to the Gemini Live streaming session."""
        self.session.modulate_health(delta_health=delta_health, delta_trust=delta_trust, reason="GEMINI_LIVE_JITTER")

        return {
            "rate_limit_rps": self.session.routing.current_rate_limit_rps,
            "backoff_delay_s": self.session.routing.current_backoff_delay_s,
            "reverb_decay_s": self.session.dsp.reverb_decay,
            "reverb_wet": self.session.dsp.reverb_wet,
            "circuit_state": self.session.routing.circuit_state.value,
            "active_route": self.session.routing.active_route,
        }

    def handle_interruption_event(self) -> dict[str, Any]:
        """Handles Voice Activity Detection (VAD) user interruption signal."""
        # Flush audio queue and snap dry
        return {
            "action": "FLUSH_AUDIO_QUEUE",
            "interrupted": True,
            "status": "READY_FOR_INPUT",
        }
