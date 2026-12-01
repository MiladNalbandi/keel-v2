package keel.api

import keel.api.auth.WebKey
import keel.api.support.ApiTest
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.test.web.servlet.result.MockMvcResultMatchers.status

/** A gate a workflow says only a person answers (`person: true`): an MCP client with the write level is refused at both doors. */
class PersonGateApiTest : ApiTest() {
    @Autowired lateinit var key: WebKey

    /** keel's own screens: the person's key, without the internal token every other test request carries */
    private fun asPerson(url: String, body: Any) = bare.perform(
        org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post(url).header("Authorization", "Bearer ${key.value}")
            .contentType(org.springframework.http.MediaType.APPLICATION_JSON).content(mapper.writeValueAsString(body)))
    private fun waiting(tid: String, pid: String, person: Boolean) {
        val question = mapOf("step" to "g", "kind" to "gate", "title" to "g", "detail" to "", "options" to listOf("approve", "reject")) +
            (if (person) mapOf("person" to true) else emptyMap())
        engine.extraRoutes["/threads/$tid"] = { _ -> 200 to mapOf("thread_id" to tid, "project_id" to pid, "status" to "waiting", "waiting" to question) }
        engine.extraRoutes["/threads/$tid/resume"] = { _ -> 200 to mapOf("thread_id" to tid, "project_id" to pid, "status" to "running") }
        post("/internal/events", listOf(mapOf("type" to "thread.started", "thread_id" to tid, "project_id" to pid, "at" to java.time.Instant.now().toString(), "data" to mapOf("title" to "t"))), mapOf("X-Keel-Token" to TOKEN))
    }

    private fun mcp(level: String): Map<String, String> {
        val token = post("/api/mcp/token", mapOf("level" to level), mapOf("X-Keel-Token" to TOKEN)).json()["token"].asText()
        return mapOf("X-Keel-Via" to "mcp", "X-Keel-Mcp-Token" to token)
    }

    private fun answers(tid: String) = engine.calls.count { it.path == "/threads/$tid/resume" && it.method == "POST" }

    @Test
    fun `an MCP client with the write level cannot answer a person's gate, at the flow or in the Inbox`() {
        val (pid, _) = newProject("person-mcp")
        waiting("t_person", pid, true)
        val body = mapOf("decision" to "approve")
        val res = post("/api/threads/t_person/resume", body, mcp("write")).andExpect(status().isForbidden).json()
        assertThat(res["error"].asText()).contains("Only a person")
        post("/api/inbox/t_person/act", body, mcp("write")).andExpect(status().isForbidden)
        assertThat(answers("t_person")).isEqualTo(0)
    }

    @Test
    fun `the person answers it, and so does the admin level`() {
        val (pid, _) = newProject("person-ok")
        waiting("t_person2", pid, true)
        post("/api/threads/t_person2/resume", mapOf("decision" to "approve")).andExpect(status().isOk)
        post("/api/threads/t_person2/resume", mapOf("decision" to "approve"), mcp("admin")).andExpect(status().isOk)
        assertThat(answers("t_person2")).isEqualTo(2)
    }

    @Test
    fun `any other gate takes an MCP client's answer as before`() {
        val (pid, _) = newProject("person-plain")
        waiting("t_plain", pid, false)
        post("/api/threads/t_plain/resume", mapOf("decision" to "approve"), mcp("write")).andExpect(status().isOk)
        assertThat(answers("t_plain")).isEqualTo(1)
    }

    @Test
    fun `#267 keel's screens answer as the person, an MCP admin never does, and a switch target's key goes only with a person's switch`() {
        val (pid, _) = newProject("person-switch")
        val tid = "t_switch"
        val question = mapOf("step" to "plan", "kind" to "connection", "title" to "Run this step on an API connection?", "detail" to "",
            "options" to listOf("approve", "reject"), "person" to true, "person_choices" to listOf("switch"), "pending" to "needs_switch",
            "targets" to listOf(mapOf("name" to "claude", "label" to "Anthropic · sonnet")))
        engine.extraRoutes["/threads/$tid"] = { _ -> 200 to mapOf("thread_id" to tid, "project_id" to pid, "status" to "waiting",
            "waiting" to question, "connection" to mapOf("kind" to "session", "session" to "s-1")) }
        engine.extraRoutes["/threads/$tid/resume"] = { _ -> 200 to mapOf("thread_id" to tid, "project_id" to pid, "status" to "running") }
        post("/internal/events", listOf(mapOf("type" to "thread.started", "thread_id" to tid, "project_id" to pid,
            "at" to java.time.Instant.now().toString(), "data" to mapOf("title" to "t"))), mapOf("X-Keel-Token" to TOKEN))
        put("/api/secrets/ANTHROPIC_API_KEY", mapOf("value" to "sk-ant-person")).andExpect(status().isOk)
        try {
            val pick = mapOf("choice" to "switch", "switch_to" to "claude", "wait" to "w1")
            fun last() = engine.lastBody("/threads/$tid/resume")!!
            // the Flow page and the Inbox: the person, with the target's key apart from the flow's keys
            asPerson("/api/threads/$tid/resume", mapOf("decision" to "approve", "payload" to pick)).andExpect(status().isOk)
            assertThat(last()["person"].asBoolean()).isTrue()
            assertThat(last()["target_keys"]["claude"].asText()).isEqualTo("sk-ant-person")
            assertThat(last().path("keys").path("claude").isMissingNode).isTrue()
            asPerson("/api/inbox/$tid/act", mapOf("decision" to "approve", "payload" to pick)).andExpect(status().isOk)
            assertThat(last()["person"].asBoolean()).isTrue()
            // an MCP client at the admin level is never the person, and gets no key sent along
            post("/api/threads/$tid/resume", mapOf("decision" to "approve", "payload" to pick), mcp("admin")).andExpect(status().isOk)
            assertThat(last()["person"].asBoolean(false)).isFalse()
            assertThat(last().has("target_keys")).isFalse()
            // a reject, or a target the question did not list: no key either
            asPerson("/api/threads/$tid/resume", mapOf("decision" to "reject", "payload" to pick)).andExpect(status().isOk)
            assertThat(last().has("target_keys")).isFalse()
            asPerson("/api/threads/$tid/resume", mapOf("decision" to "approve", "payload" to pick + ("switch_to" to "codex"))).andExpect(status().isOk)
            assertThat(last().has("target_keys")).isFalse()
        } finally {
            delete("/api/secrets/ANTHROPIC_API_KEY")
        }
    }
}
