"""
Unit test suite for Gemini Live API & Gemini Interactions API bridges
=====================================================================
"""

from xobpm import (
    GeminiInteractionsBridge,
    GeminiLiveApiBridge,
)


class TestGeminiInteractionsBridge:
    """Validates translation of xobpm MCP tools into Gemini Interactions API function declarations."""

    def test_function_declarations_conformance(self) -> None:
        bridge = GeminiInteractionsBridge()
        declarations = bridge.get_function_declarations()
        assert len(declarations) == len(bridge.mcp.get_tool_definitions())
        assert len({d["name"] for d in declarations}) == len(declarations)
        names = {d["name"] for d in declarations}
        assert "apparat_classify_call" in names
        assert "apparat_execute_pipeline" in names
        assert "apparat_hitl_decision" in names
        assert "apparat_rollback" in names
        assert "apparat_governance_matrix" in names
        assert "xobpm_resolve_intent" in names

        for decl in declarations:
            assert "name" in decl
            assert "description" in decl
            assert "parameters" in decl
            assert decl["parameters"]["type"] == "object"

    def test_execute_function_call(self) -> None:
        bridge = GeminiInteractionsBridge()
        res = bridge.execute_function_call(
            name="apparat_classify_call",
            arguments={"intent": "read_rack_schema", "source_id": "gemini://agent-01"},
        )
        assert res["name"] == "apparat_classify_call"
        assert "response" in res
        assert "result" in res["response"]
        assert res["response"]["result"]["verdict"] == "ALLOW_SAFE"


class TestGeminiLiveApiBridge:
    """Validates Gemini Live API streaming configuration, VAD interruption, and space creation."""

    def test_live_connect_config_generation(self) -> None:
        bridge = GeminiLiveApiBridge()
        config = bridge.build_live_connect_config(voice_name="Puck")
        assert config["model"] == "gemini-3.1-flash-live-preview"
        assert config["generationConfig"]["responseModalities"] == ["AUDIO"]
        assert config["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Puck"
        assert config["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "minimal"
        assert "inputAudioTranscription" in config
        assert "outputAudioTranscription" in config

    def test_live_translation_config_generation(self) -> None:
        bridge = GeminiLiveApiBridge()
        config = bridge.build_live_connect_config(target_language_code="es")
        assert config["model"] == "gemini-3.5-live-translate-preview"
        assert config["generationConfig"]["translationConfig"]["targetLanguageCode"] == "es"
        assert config["generationConfig"]["translationConfig"]["echoTargetLanguage"] is True

    def test_streaming_space_creation_adaptation(self) -> None:
        bridge = GeminiLiveApiBridge()
        # Simulate network jitter and trust loss
        status = bridge.adapt_streaming_to_health_stress(delta_health=-0.80, delta_trust=-0.80)
        assert status["rate_limit_rps"] < 100
        assert status["backoff_delay_s"] > 2.0
        assert status["reverb_decay_s"] > 5.0
        assert status["circuit_state"] == "OPEN"

    def test_interruption_event_handling(self) -> None:
        bridge = GeminiLiveApiBridge()
        vad_res = bridge.handle_interruption_event()
        assert vad_res["action"] == "FLUSH_AUDIO_QUEUE"
        assert vad_res["interrupted"] is True
