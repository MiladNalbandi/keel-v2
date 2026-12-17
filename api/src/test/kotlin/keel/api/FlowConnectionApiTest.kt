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
        assertThat(again["hint"].asText()).contains("a connected one (Anthropic · ").doesNotContain("· .")
    }

    @Test
    fun `#271 a start whose agents have no key is refused before the branch, naming the agents`() {
        delete("/api/secrets/ANTHROPIC_API_KEY")
        val (pid, root) = newProject("no-key-default")
        put("/api/projects/$pid/settings", mapOf("default_model" to mapOf("provider" to "claude", "mode" to "api", "model" to "sonnet")))
            .andExpect(status().isOk)
        val err = post("/api/projects/$pid/flows", mapOf("workflow_id" to "feature", "title" to "Euro prices"))
            .andExpect(status().isConflict).json()
        assertThat(err["error"].asText()).contains("no API key for Anthropic")
            .contains("explorer").contains("test-author").contains("implementer")
        assertThat(err["hint"].asText()).contains("Settings › Models & keys").contains("another model")
        // nothing was made or checked out, and the engine never saw the start
        assertThat(git(root, "rev-parse", "--abbrev-ref", "HEAD").trim()).isEqualTo("main")
        assertThat(git(root, "branch", "--list", "feat/*").trim()).isEmpty()
        assertThat(engine.lastBody("/threads")?.get("title")?.asText()).isNotEqualTo("Euro prices")
    }

    @Test
    fun `#271 a flow without agent steps starts without a key`() {
        delete("/api/secrets/ANTHROPIC_API_KEY")
        val checks = engine.featureTemplate + mapOf("id" to "checks-only", "name" to "checks-only (keel)",
            "steps" to listOf(mapOf("id" to "v", "kind" to "code", "name" to "verify", "action" to "verify_fast", "phase" to "ship")),
            "yaml" to "id: checks-only\nname: checks-only (keel)\nsteps: []\n")
        engine.extraTemplates += checks
        try {
            val (pid, _) = newProject("no-key-no-agents")
            put("/api/projects/$pid/settings", mapOf("default_model" to mapOf("provider" to "claude", "mode" to "api", "model" to "sonnet")))
                .andExpect(status().isOk)
            engine.nextThreadIds.add("t-no-agents")
            post("/api/projects/$pid/flows", mapOf("workflow_id" to "checks-only", "title" to "Checks")).andExpect(status().isOk)
        } finally {
            engine.extraTemplates -= checks
        }
    }

    @Test
    fun `#271 a flow whose only work is a child flow is refused without a key`() {
        delete("/api/secrets/ANTHROPIC_API_KEY")
        val handOver = engine.featureTemplate + mapOf("id" to "hand-over", "name" to "hand-over (keel)",
            "steps" to listOf(mapOf("id" to "to_fix", "kind" to "start_flow", "name" to "to fix", "flow" to "fix", "phase" to "ship")),
            "yaml" to "id: hand-over\nname: hand-over (keel)\nsteps: []\n")
        engine.extraTemplates += handOver
        try {
            val (pid, _) = newProject("no-key-child-flow")
            put("/api/projects/$pid/settings", mapOf("default_model" to mapOf("provider" to "claude", "mode" to "api", "model" to "sonnet")))
                .andExpect(status().isOk)
            val err = post("/api/projects/$pid/flows", mapOf("workflow_id" to "hand-over", "title" to "Hand over"))
                .andExpect(status().isConflict).json()
            assertThat(err["error"].asText()).contains("no API key for Anthropic").contains("the fix flow")
        } finally {
            engine.extraTemplates -= handOver
        }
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

    @Test
    fun `every local model server is a connection of its own with its own model`() {
        val (pid, _) = newProject("conn-two-servers")
        put("/api/providers/local/endpoints/gpu-box", mapOf("kind" to "ollama", "url" to "http://127.0.0.1:11434")).andExpect(status().isOk)
        put("/api/providers/local/endpoints/laptop", mapOf("kind" to "ollama", "url" to "http://127.0.0.1:11435")).andExpect(status().isOk)
        put("/api/providers/local", mapOf("enabled" to true)).andExpect(status().isOk)
        engine.extraRoutes["/providers/models"] = { _ -> 200 to mapOf("local" to mapOf("modes" to mapOf("api" to listOf(
            mapOf("id" to "gpu-box/qwen3"), mapOf("id" to "laptop/llama3"))))) }
        try {
            put("/api/secrets/ANTHROPIC_API_KEY", mapOf("value" to "sk-ant-conn-test")).andExpect(status().isOk)
            put("/api/projects/$pid/settings", mapOf("default_model" to mapOf("provider" to "claude", "mode" to "api", "model" to "sonnet")))
                .andExpect(status().isOk)
            // an Anthropic default: both servers are offered, each with a model of its own
            val ready = get("/api/projects/$pid/flow-connections").json()["ready"]
            val local = ready.filter { it["provider"].asText() == "local" }.associate { it["name"].asText() to it["model"]["model"].asText() }
            assertThat(local).isEqualTo(mapOf("local:gpu-box" to "gpu-box/qwen3", "local:laptop" to "laptop/llama3"))
            // a start on one server runs that server's model
            engine.nextThreadIds.add("t-two-servers")
            post("/api/projects/$pid/flows", mapOf("workflow_id" to "feature", "title" to "x", "connection" to "local:laptop"))
                .andExpect(status().isOk)
            val sent = engine.lastBody("/threads")!!["connection"]
            assertThat(sent["endpoint"].asText()).isEqualTo("laptop")
            assertThat(sent["model"]["model"].asText()).isEqualTo("laptop/llama3")
            // its keys: that one server only, never the other server's address or key
            val sentLocal = mapper.readTree(engine.lastBody("/threads")!!["keys"]["local"].asText())
            assertThat(sentLocal["endpoints"].map { it["name"].asText() }).containsExactly("laptop")
        } finally {
            engine.extraRoutes.remove("/providers/models")
            delete("/api/providers/local/endpoints/gpu-box")
            delete("/api/providers/local/endpoints/laptop")
        }
    }

    @Test
    fun `a bare local model id is the only server's`() {
        val (pid, _) = newProject("conn-bare-local")
        put("/api/providers/local/endpoints/box", mapOf("kind" to "ollama", "url" to "http://127.0.0.1:11434")).andExpect(status().isOk)
        put("/api/providers/local", mapOf("enabled" to true)).andExpect(status().isOk)
        try {
            put("/api/projects/$pid/settings", mapOf("default_model" to mapOf("provider" to "local", "mode" to "api", "model" to "qwen3")))
                .andExpect(status().isOk)
            val got = get("/api/projects/$pid/flow-connections").json()
            assertThat(got["default"]["name"].asText()).isEqualTo("local:box")
            assertThat(got["default"]["model"]["model"].asText()).isEqualTo("box/qwen3")      // the model the person saved
            engine.nextThreadIds.add("t-bare-local")
            post("/api/projects/$pid/flows", mapOf("workflow_id" to "feature", "title" to "x")).andExpect(status().isOk)
            assertThat(engine.lastBody("/threads")!!["connection"]["model"]["model"].asText()).isEqualTo("box/qwen3")
        } finally {
            delete("/api/providers/local/endpoints/box")
        }
    }

    @Test
    fun `with several local servers a flow names its server, it never gets all of them`() {
        val (pid, _) = newProject("conn-local-ambiguous")
        put("/api/providers/local/endpoints/gpu-box", mapOf("kind" to "ollama", "url" to "http://127.0.0.1:11434")).andExpect(status().isOk)
        put("/api/providers/local/endpoints/laptop", mapOf("kind" to "ollama", "url" to "http://127.0.0.1:11435")).andExpect(status().isOk)
        put("/api/providers/local", mapOf("enabled" to true)).andExpect(status().isOk)
        try {
            put("/api/projects/$pid/settings", mapOf("default_model" to mapOf("provider" to "local", "mode" to "api", "model" to "qwen3")))
                .andExpect(status().isOk)
            val err = post("/api/projects/$pid/flows", mapOf("workflow_id" to "feature", "title" to "x"))
                .andExpect(status().isBadRequest).json()
            assertThat(err["error"].asText()).contains("Name the local model server")
            assertThat(err["hint"].asText()).contains("local:gpu-box").contains("local:laptop")
            // the Start drawer still opens: the default says to pick a server
            val got = get("/api/projects/$pid/flow-connections").json()
            assertThat(got["default"]["not_ready"].asText()).contains("Name the local model server")
        } finally {
            delete("/api/providers/local/endpoints/gpu-box")
            delete("/api/providers/local/endpoints/laptop")
        }
    }
}
