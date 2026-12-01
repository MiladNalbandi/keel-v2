package keel.api

import keel.api.approvals.ApprovalService
import keel.api.common.Time
import keel.api.support.ApiTest
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.test.web.servlet.result.MockMvcResultMatchers.status
import java.time.Instant
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/** #221 keel2 mcp's confirmation cards (docs/plans/mcp-fewer-oks.md 3.1): one card per call, single use of the
 *  person's allow on the api's row (take), answers that hold 10 minutes, close at keel2 mcp's exit, sync at start. */
class McpCardsApiTest : ApiTest() {
    @Autowired lateinit var jdbc: JdbcTemplate
    @Autowired lateinit var approvals: ApprovalService

    /** A call's key as keel2 mcp sends it: 64 hex characters (a sha256), one per letter here. */
    private fun key(c: Char) = "%064x".format(c.code)

    /** keel2 mcp asks with the call's key; the engine (stub) opens a question, and it waits there for the person. */
    private fun ask(pid: String, key: String, client: String = "Claude Code"): String {
        val q = post("/api/projects/$pid/plugins/ask", mapOf("title" to "$client: push?", "command" to "git push feat/x", "key" to key,
            "tool" to "keel_git_push", "what" to "push the branch", "client" to client, "asker" to "mcp-1")).andExpect(status().isOk).json()
        val id = q["id"].asText()
        engine.helperQuestions += mapOf("id" to id, "kind" to "plugin", "project" to pid, "source" to "mcp", "session" to "mcp",
            "title" to q["title"].asText(), "command" to "git push feat/x", "key" to key, "at" to Instant.now().toString())
        return id
    }

    private fun decide(id: String, decision: String, why: String = "") =
        post("/api/approvals/$id/decide", mapOf("decision" to decision, "why" to why)).andExpect(status().isOk)

    private fun take(id: String, client: String = "Claude Code") =
        post("/api/plugins/asks/$id/take", mapOf("client" to client)).andExpect(status().isOk).json()

    private fun ageAnswer(id: String, seconds: Long) =
        jdbc.update("UPDATE approvals SET decided_at = ? WHERE id = ?", Time.iso(System.currentTimeMillis() - seconds * 1000), id)

    @Test
    fun `the row keeps the call's key, and an allow is taken once - a plain read never takes it`() {
        val (pid, _) = newProject("mcp-take")
        val id = ask(pid, key('a'))
        assertThat(approvals.find(id)!!.askKey).isEqualTo(key('a'))
        assertThat(take(id)["taken"].asBoolean()).isFalse()              // still waiting: nothing to take
        decide(id, "once")
        repeat(3) { assertThat(get("/api/plugins/asks/$id").json()["decision"].asText()).isEqualTo("allow") }
        assertThat(get("/api/plugins/asks/$id").json()["used_at"].isNull).isTrue()
        assertThat(take(id)["taken"].asBoolean()).isTrue()
        val again = take(id, "opencode")
        assertThat(again["taken"].asBoolean()).isFalse()
        assertThat(again["used_by"].asText()).isEqualTo("Claude Code")
        assertThat(again["used_at"].asText()).isNotBlank()
        assertThat(get("/api/plugins/asks/$id").json()["used_by"].asText()).isEqualTo("Claude Code")
        post("/api/plugins/asks/p_ffffffffffff/take", mapOf<String, Any>()).andExpect(status().isNotFound)
        post("/api/plugins/asks/bad/take", mapOf<String, Any>()).andExpect(status().isBadRequest)
    }

    @Test
    fun `two agents racing for one allow get one true`() {
        val (pid, _) = newProject("mcp-race")
        val id = ask(pid, key('b'))
        decide(id, "once")
        val pool = Executors.newFixedThreadPool(8)
        val start = CountDownLatch(1)
        val got = (1..8).map { n -> pool.submit<Boolean> { start.await(); approvals.take(id, "agent $n")["taken"].asBoolean() } }
        start.countDown()
        val taken = got.map { it.get(10, TimeUnit.SECONDS) }
        pool.shutdown()
        assertThat(taken.count { it }).isEqualTo(1)
    }

    @Test
    fun `a repeat call with the same key finds the answered card - a no holds, an unused allow comes back, a used one asks again`() {
        val (pid, _) = newProject("mcp-key")
        val no = ask(pid, key('c'))
        decide(no, "deny", "not on Friday")
        val asks = engine.pluginAsks.get()
        val back = post("/api/projects/$pid/plugins/ask", mapOf("title" to "x", "command" to "git push", "key" to key('c'))).json()
        assertThat(back["id"].asText()).isEqualTo(no)
        assertThat(back["answered"].asBoolean()).isTrue()
        assertThat(back["decision"].asText()).isEqualTo("deny")
        assertThat(back["why"].asText()).isEqualTo("not on Friday")
        assertThat(engine.pluginAsks.get()).isEqualTo(asks)              // no new card

        val yes = ask(pid, key('d'))
        decide(yes, "once")
        val unused = post("/api/projects/$pid/plugins/ask", mapOf("title" to "x", "command" to "git push", "key" to key('d'))).json()
        assertThat(unused["id"].asText()).isEqualTo(yes)
        assertThat(unused["decision"].asText()).isEqualTo("allow")
        assertThat(take(yes)["taken"].asBoolean()).isTrue()
        val fresh = post("/api/projects/$pid/plugins/ask", mapOf("title" to "x", "command" to "git push", "key" to key('d'))).json()
        assertThat(fresh["id"].asText()).isNotEqualTo(yes)               // the call ran: a repeat gets a new card
        assertThat(fresh.has("answered")).isFalse()

        // another project's card with the same key is not this one's
        val (other, _) = newProject("mcp-key-2")
        val elsewhere = post("/api/projects/$other/plugins/ask", mapOf("title" to "x", "command" to "git push", "key" to key('c'))).json()
        assertThat(elsewhere["id"].asText()).isNotEqualTo(no)
        // a key that is no sha256 is ignored (no lookup, no key on the row)
        val odd = post("/api/projects/$pid/plugins/ask", mapOf("title" to "x", "command" to "git push", "key" to "../x")).json()
        assertThat(odd.has("answered")).isFalse()
        assertThat(engine.lastBody("/plugins/ask")!!["key"].isNull).isTrue()
    }

    @Test
    fun `an answer holds 10 minutes - an unused allow then ends, and a no is no longer repeated`() {
        val (pid, _) = newProject("mcp-ttl")
        val yes = ask(pid, key('e'))
        decide(yes, "once")
        ageAnswer(yes, 601)
        assertThat(take(yes)["taken"].asBoolean()).isFalse()
        val next = post("/api/projects/$pid/plugins/ask", mapOf("title" to "x", "command" to "git push", "key" to key('e'))).json()
        assertThat(next["id"].asText()).isNotEqualTo(yes)
        assertThat(approvals.find(yes)!!.status).isEqualTo("expired")
        assertThat(get("/api/plugins/asks/$yes").json()["status"].asText()).isEqualTo("expired")

        val no = ask(pid, key('f'))
        decide(no, "deny")
        ageAnswer(no, 601)
        val after = post("/api/projects/$pid/plugins/ask", mapOf("title" to "x", "command" to "git push", "key" to key('f'))).json()
        assertThat(after["id"].asText()).isNotEqualTo(no)
    }

    @Test
    fun `take and close touch only MCP cards - never a KeelBot approval`() {
        val (pid, _) = newProject("mcp-only")
        jdbc.update("""INSERT INTO approvals(id, project_id, kind, source, title, detail, payload_json, status, requested_by, created_at, decided_at, ask_key)
                       VALUES ('p_9c0ffee00001', ?, 'command', 'keelbot', 't', 'npm i', '{}', 'approved', 'h_a', ?, ?, ?)""",
            pid, Time.now(), Time.now(), key('g'))
        post("/api/plugins/asks/p_9c0ffee00001/take", mapOf<String, Any>()).andExpect(status().isNotFound)
        post("/api/plugins/asks/p_9c0ffee00001/close", mapOf<String, Any>()).andExpect(status().isNotFound)
        assertThat(approvals.find("p_9c0ffee00001")!!.usedAt).isNull()
        assertThat(approvals.find("p_9c0ffee00001")!!.status).isEqualTo("approved")
        // nor is a KeelBot row found by its key
        assertThat(approvals.answeredByKey(pid, key('g'))).isNull()
    }

    @Test
    fun `keel2 mcp's exit closes its waiting card, unless another MCP server still asks it`() {
        val (pid, _) = newProject("mcp-close")
        val id = ask(pid, key('h'))
        engine.pluginAskCloses = false                                   // opencode's server asked it too
        try {
            assertThat(post("/api/plugins/asks/$id/close", mapOf("asker" to "mcp-1")).json()["closed"].asBoolean()).isFalse()
            assertThat(approvals.find(id)!!.status).isEqualTo("waiting")
        } finally {
            engine.pluginAskCloses = true
        }
        assertThat(post("/api/plugins/asks/$id/close", mapOf("asker" to "mcp-2")).json()["closed"].asBoolean()).isTrue()
        assertThat(engine.lastBody("/plugins/ask/$id/close")!!["asker"].asText()).isEqualTo("mcp-2")
        assertThat(approvals.find(id)!!.status).isEqualTo("closed")
        assertThat(get("/api/inbox?project=$pid").json()["items"].size()).isZero()
        assertThat(get("/api/plugins/asks/$id").json()["status"].asText()).isEqualTo("closed")
        // an answered card is not closed by it
        val done = ask(pid, key('i'))
        decide(done, "once")
        assertThat(post("/api/plugins/asks/$done/close", mapOf("asker" to "mcp-1")).json()["closed"].asBoolean()).isFalse()
        assertThat(approvals.find(done)!!.status).isEqualTo("approved")
        engine.helperQuestions.removeIf { it["id"] == id }
    }

    @Test
    fun `after an engine restart the waiting MCP rows close, and an old token's call takes nothing`() {
        val (pid, _) = newProject("mcp-restart")
        val id = ask(pid, key('j'))
        jdbc.update("UPDATE approvals SET created_at = ? WHERE id = ?", Instant.now().minusSeconds(120).toString(), id)
        engine.helperQuestions.removeIf { it["id"] == id }               // the engine restarted: it lost the question
        assertThat(approvals.sync()).isTrue()
        assertThat(approvals.find(id)!!.status).isEqualTo("closed")
        assertThat(get("/api/plugins/asks/$id").json()["status"].asText()).isEqualTo("closed")
        assertThat(take(id)["taken"].asBoolean()).isFalse()
        // the next call asks again, with one new card
        val next = post("/api/projects/$pid/plugins/ask", mapOf("title" to "x", "command" to "git push", "key" to key('j'))).json()
        assertThat(next["id"].asText()).isNotEqualTo(id)
    }

    @Test
    fun `a reused card gets its new title and clients, and the Inbox card names them`() {
        val (pid, _) = newProject("mcp-clients")
        val id = "p_9c0ffee00002"
        val q = mapOf("id" to id, "kind" to "plugin", "project" to pid, "source" to "mcp", "session" to "mcp", "key" to key('k'),
            "title" to "Claude Code wants to push the branch (project mcp-clients)", "command" to "git push feat/x",
            "clients" to listOf("Claude Code"), "at" to Instant.now().toString())
        engine.helperQuestions += q
        approvals.track(mapper.valueToTree(q))
        approvals.track(mapper.valueToTree(q + mapOf("reused" to true, "clients" to listOf("Claude Code", "opencode"),
            "title" to "Claude Code and opencode want to push the branch (project mcp-clients)")))
        val item = get("/api/inbox?project=$pid").json()["items"].single()
        assertThat(item["title"].asText()).isEqualTo("Claude Code and opencode want to push the branch (project mcp-clients)")
        assertThat(item["permission"]["clients"].map { it.asText() }).containsExactly("Claude Code", "opencode")
        assertThat(approvals.find(id)!!.payload!!.has("reused")).isFalse()
        engine.helperQuestions.removeIf { it["id"] == id }
    }

    @Test
    fun `an allow given after the card's 10 minutes is refused, so take never accepts it`() {
        val (pid, _) = newProject("mcp-late")
        val id = ask(pid, key('l'))
        engine.helperQuestions.removeIf { it["id"] == id }                  // the engine ended it (its 10 minutes)
        post("/api/approvals/$id/decide", mapOf("decision" to "once")).andExpect(status().isNotFound)
        assertThat(approvals.find(id)!!.status).isNotEqualTo("approved")
        assertThat(take(id)["taken"].asBoolean()).isFalse()
        val next = post("/api/projects/$pid/plugins/ask", mapOf("title" to "x", "command" to "git push", "key" to key('l'))).json()
        assertThat(next["id"].asText()).isNotEqualTo(id)                     // the next same call asks again
        assertThat(next.has("answered")).isFalse()
    }
}
