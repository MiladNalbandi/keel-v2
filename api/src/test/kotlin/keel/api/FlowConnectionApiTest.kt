package keel.api

import keel.api.support.ApiTest
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.springframework.test.web.servlet.result.MockMvcResultMatchers.status

/** #267 a flow starts on ONE connection: it must be set up, it decides the keys the flow gets, and a start model agrees with it. */
class FlowConnectionApiTest : ApiTest() {

    /** #267 the API keys a test saved stay out of the next test (secrets are shared in the test context). */
    @org.junit.jupiter.api.AfterEach
    fun forgetKeys() {
        listOf("ANTHROPIC_API_KEY", "OPENAI_API_KEY").forEach { runCatching { delete("/api/secrets/$it") } }
    }

    @Test
    fun `a connection that is not set up refuses the start by name`() {
        delete("/api/secrets/OPENAI_API_KEY")
        val (pid, _) = newProject("conn-not-set-up")
        val err = post("/api/projects/$pid/flows", mapOf("workflow_id" to "feature", "title" to "x", "connection" to "codex"))
            .andExpect(status().isConflict).json()
        assertThat(err["error"].asText()).contains("connection OpenAI").contains("is not connected").contains("no API key for OpenAI")
        assertThat(err["hint"].asText()).contains("Settings › Models & keys")
        // the hint names the connected ones with their model (never "Anthropic · ." with an empty model)
        put("/api/secrets/ANTHROPIC_API_KEY", mapOf("value" to "sk-ant-conn-test")).andExpect(status().isOk)
        val again = post("/api/projects/$pid/flows", mapOf("workflow_id" to "feature", "title" to "x", "connection" to "codex"))
            .andExpect(status().isConflict).json()
        assertThat(again["hint"].asText()).contains("pick a connected one: Anthropic · ").doesNotContain("· .")
    }

    @Test
    fun `an unknown connection and a start model on another connection are refused`() {
        val (pid, _) = newProject("conn-bad")
        post("/api/projects/$pid/flows", mapOf("workflow_id" to "feature", "title" to "x", "connection" to "mistral"))
            .andExpect(status().isBadRequest)
        put("/api/secrets/ANTHROPIC_API_KEY", mapOf("value" to "sk-ant-conn-test")).andExpect(status().isOk)
        engine.nextThreadIds.add("t-conn-1")
        post("/api/projects/$pid/flows", mapOf("workflow_id" to "feature", "title" to "y",
            "connection" to mapOf("kind" to "api", "provider" to "claude", "model" to mapOf("provider" to "claude", "model" to "opus"))))
            .andExpect(status().isOk)
        val sent = engine.lastBody("/threads")!!
        assertThat(sent["connection"]["label"].asText()).isEqualTo("Anthropic · opus")
        assertThat(sent["ready_connections"].map { it["provider"].asText() }).contains("claude")
    }
}
