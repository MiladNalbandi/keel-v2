package keel.api.support

import com.fasterxml.jackson.databind.JsonNode
import com.fasterxml.jackson.module.kotlin.jacksonObjectMapper
import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpServer
import java.net.InetSocketAddress
import java.util.concurrent.CopyOnWriteArrayList

/** A tiny fake of the Python engine's HTTP API, enough for the api's tests. */
class StubEngine private constructor(private val server: HttpServer) {
    private val mapper = jacksonObjectMapper()
    val url: String get() = "http://127.0.0.1:${server.address.port}"

    /** query: the URL's query string (v0.15.2: an extra route can answer per project). */
    data class Call(val method: String, val path: String, val body: JsonNode?, val query: String? = null)
    val calls = CopyOnWriteArrayList<Call>()

    fun lastBody(path: String): JsonNode? = calls.lastOrNull { it.path == path }?.body

    private fun git(root: java.nio.file.Path, vararg args: String): Boolean {
        val p = ProcessBuilder(listOf("git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args))
            .directory(root.toFile()).redirectErrorStream(true).start()
        p.inputStream.readAllBytes()
        return p.waitFor() == 0
    }

    val featureTemplate = mapOf(
        "id" to "feature", "name" to "feature (keel)", "based_on" to null, "keel_rules" to true, "version" to 1,
        "steps" to listOf(
            mapOf("id" to "spec", "kind" to "agent", "name" to "spec", "agent" to "explorer", "model" to "default", "phase" to "spec"),
            mapOf("id" to "g-spec", "kind" to "gate", "name" to "spec approval", "lock" to true, "phase" to "spec", "back" to "spec"),
            mapOf("id" to "red", "kind" to "agent", "name" to "red", "agent" to "test-author", "per_ac" to true, "phase" to "red"),
            mapOf("id" to "vred", "kind" to "code", "name" to "verify_red", "action" to "verify_red", "per_ac" to true, "lock" to true, "phase" to "red"),
            mapOf("id" to "green", "kind" to "agent", "name" to "green", "agent" to "implementer", "per_ac" to true, "phase" to "green"),
            mapOf("id" to "ac_gate", "kind" to "gate", "name" to "AC gate", "per_ac" to true, "phase" to "gate", "back" to "green"),
            mapOf("id" to "ship_verify", "kind" to "code", "name" to "verify fast + module", "action" to "verify_fast", "phase" to "ship",
                "included_from" to "ship"),
        ),
        "yaml" to "",
    )

    val knowledgeTemplate = mapOf(
        "id" to "knowledge-refresh", "name" to "knowledge refresh (keel)", "based_on" to null, "keel_rules" to true, "version" to 1,
        "steps" to listOf(
            mapOf("id" to "write", "kind" to "parallel", "name" to "librarians", "agent" to "librarian", "per_ac" to true, "phase" to "memory"),
            mapOf("id" to "check", "kind" to "code", "name" to "memory_check", "action" to "memory_check", "phase" to "memory"),
            mapOf("id" to "commit", "kind" to "code", "name" to "commit", "action" to "commit", "phase" to "memory"),
        ),
        "yaml" to "",
    )

    /** What POST /providers/test answers; null = OK. */
    @Volatile var providerTestAnswer: Map<String, Any?>? = null

    /** 0.34 the Org plugin's POST /org/orgs/{oid}/missions: its answer (status, body); null = a queued mission for the body's role. */
    @Volatile var orgMissionAnswer: Pair<Int, Any?>? = null

    /** What POST /agents/ask answers (the Doctor's model call); null = "fake" (rules only). */
    /** v0.11.0 the CI/CD plugin's runs (newest first); a test adds a failed one with ciRun. */
    val ciRuns = java.util.concurrent.CopyOnWriteArrayList<Map<String, Any?>>()
    fun ciRun(id: Long, branch: String, failed: Boolean) = ciRuns.add(0, mapOf("id" to id, "workflow" to "ci", "title" to "feat: x",
        "branch" to branch, "sha" to "abc1234def", "event" to "push", "status" to "completed",
        "conclusion" to if (failed) "failure" else "success", "url" to "https://github.com/o/r/actions/runs/$id",
        "created_at" to java.time.Instant.now().toString(), "updated_at" to java.time.Instant.now().toString(), "failed" to failed))
    val ciFixTemplate = mapOf(
        "id" to "ci-fix", "name" to "ci fix (keel)", "based_on" to null, "keel_rules" to false, "version" to 1, "plugin" to "ci",
        "steps" to listOf(mapOf("id" to "failure", "kind" to "code", "name" to "read why CI failed", "action" to "ci:logs")))

    @Volatile var askAnswer: Map<String, Any?>? = null

    /** v0.13.0 more engine templates (an add-on's workflows, with "addon"), after keel's own. */
    val extraTemplates = CopyOnWriteArrayList<Map<String, Any?>>()

    /** v0.13.0 an add-on's engine routes (exact path → answer), before keel's own. */
    val extraRoutes = java.util.concurrent.ConcurrentHashMap<String, (JsonNode?) -> Pair<Int, Any?>>()

    /** Extra ThreadState fields per thread id (for example a "fix" wait), merged over the default. */
    val overrides = java.util.concurrent.ConcurrentHashMap<String, Map<String, Any?>>()

    /** The index status per project (GET /projects/{p}/index); POST /projects/{p}/scan sets it to "indexing". */
    val index = java.util.concurrent.ConcurrentHashMap<String, Map<String, Any?>>()

    /** Maps built per project (POST /projects/{p}/map), like the engine stores them. */
    val maps = java.util.concurrent.ConcurrentHashMap<String, Map<String, Any?>>()

    /** Run modes set per thread (POST /threads/{id}/mode), shown as run_mode in the thread state. */
    val modes = java.util.concurrent.ConcurrentHashMap<String, String>()

    /** 0.40 rules modes set per thread (POST /threads/{id}/rules), shown as rules_mode in the thread state. */
    val rulesModes = java.util.concurrent.ConcurrentHashMap<String, String>()

    /** Thread ids the next POST /threads answer, in order (empty: "t-stub-1"). */
    val nextThreadIds = java.util.concurrent.ConcurrentLinkedQueue<String>()

    /** 0.18.57 What a started thread works on (review-pr: "pr:20"), answered with its POST /threads as the engine does. */
    val threadSources = java.util.concurrent.ConcurrentHashMap<String, String>()

    /** Helper sessions (POST /helper/sessions), like the engine keeps them; a test can set "project" to another one. */
    val helperSessions = java.util.concurrent.ConcurrentHashMap<String, MutableMap<String, Any?>>()

    /** KeelBot's commands waiting for the person (GET /helper/permissions); a test adds them. */
    val helperQuestions = CopyOnWriteArrayList<Map<String, Any?>>()
    /** #221 keel2 mcp's questions so far (POST /plugins/ask), and what the engine's close answers (another asker left: false). */
    val pluginAsks = java.util.concurrent.atomic.AtomicLong(0)
    @Volatile var pluginAskCloses: Boolean = true
    /** What GET /evals answers (tests change it). */
    @Volatile var evalSets: List<Map<String, Any?>> = listOf(mapOf("name" to "tiny", "description" to "a tiny eval", "project" to "project",
        "problems" to emptyList<Any>(), "cases" to listOf(mapOf("id" to "one", "title" to "Rank players", "workflow" to "feature",
            "request" to "Show each player's rank.", "acs" to emptyList<Any>(), "cap_tokens" to 50_000))))
    /** What GET /helper/sessions/{sid}/handover (and POST .../release) answer for a side session; tests set it. */
    @Volatile var helperHandover: Map<String, Any?> = mapOf("branch" to "keel/helper/abc", "base" to "0000000", "commits" to emptyList<Any>(),
        "uncommitted" to emptyList<Any>(), "asked" to listOf("Add a price helper"), "answer" to "Added it.", "title" to "Add a price helper")

    /** v0.16.0 what POST /threads answers instead of a thread (a workflow that needs plugins: 409 {error, missing}). */
    @Volatile var threadRefusal: Pair<Int, Map<String, Any?>>? = null

    /** 0.18.64 the start note POST /threads answers with (how far the base is behind each remote); null: none. */
    @Volatile var baseNote: String? = null

    /** v0.16.0 the engine's marketplace (keel_engine/marketplace): its catalog, what is installed, sources and rules. */
    val market = StubMarket()

    /** Unlocks posted per thread (POST /threads/{id}/unlocks), like the engine keeps them. */
    val unlocks = java.util.concurrent.ConcurrentHashMap<String, MutableList<Map<String, Any?>>>()

    /** The engine's review settings view with keel's defaults: two reviewers, a lens each, the checker on [default]. */
    fun reviewConfigView(default: JsonNode?): Map<String, Any?> {
        val reviewer = { name: String, focus: String, lens: String ->
            mapOf("name" to name, "focus" to focus, "model" to "default", "effort" to null, "agent" to null, "lenses" to listOf(lens))
        }
        val model = default?.takeIf { it.isObject }
        return mapOf(
            "config" to mapOf(
                "reviewers" to listOf(reviewer("correctness and security", "correctness and security", "data-migration"),
                    reviewer("tests, the description and design", "tests, the ticket and design", "config-secrets")),
                "checker" to mapOf("model" to "stronger", "effort" to null, "should_fix" to true),
                "fix" to mapOf("flow" to "small", "model" to "flow", "run_mode" to null, "one_flow_per_file" to false),
                "final" to mapOf("model" to "stronger", "effort" to null), "drop_correctness" to false,
                // 0.18.67 keel's default is flow (the review flow); the stub keeps the classic reviewers most tests walk
                "depth" to "standard", "find_runs" to "classic"),
            "lenses" to listOf(
                mapOf("name" to "data-migration", "title" to "Data migration and backfill", "source" to "keel", "reviewer" to "A",
                    "checklist" to "Data migration and backfill: defaults and NOT NULL on existing rows"),
                mapOf("name" to "config-secrets", "title" to "Secrets and config", "source" to "keel", "reviewer" to "B",
                    "checklist" to "Secrets and config: every env key the code reads")),
            "uses" to mapOf("reviewers" to listOf(model, model), "checker" to model, "final" to model),
            "find_text" to "Two keel reviewers read the change (A: correctness and security, B: tests, the description and design). " +
                "Then a fresh run checks every serious claim against the code. Only checked findings are shown here; nothing is posted.",
        )
    }

    private fun state(id: String, status: String = "running"): Map<String, Any?> = mapOf(
        "thread_id" to id, "project_id" to "p", "workflow_id" to "feature", "title" to "t", "status" to status,
        "current" to "spec", "phase" to "spec", "ac" to null,
        "acs" to listOf(mapOf("id" to "AC-001", "layer" to "API", "title" to "a", "status" to "todo")),
        "usage" to mapOf("tokens_in" to 0, "tokens_out" to 0, "cost_usd" to 0, "premium_requests" to 0, "cap_tokens" to 500000),
        "checkpoints" to 1, "updated_at" to "2026-10-03T00:00:00Z",
        "blockers" to listOf(mapOf("gate" to "coverage", "why" to "Coverage is 61%", "fix" to "Add tests for Score.kt")),
        "ladder" to listOf(mapOf("n" to 1, "name" to "build", "cmd" to "./gradlew build", "status" to "pass")),
        "run_mode" to (modes[id] ?: "manual"),
        "rules_mode" to (rulesModes[id] ?: "normal"),
    ) + overrides[id].orEmpty()

    private fun route(method: String, path: String, body: JsonNode?, query: String? = null): Pair<Int, Any?> = when {
        extraRoutes.containsKey(path) -> extraRoutes.getValue(path)(body)
        path.startsWith("/marketplace/") -> market.route(method, path, body, query)
        path == "/threads" && method == "POST" && threadRefusal != null -> threadRefusal!!
        path == "/health" -> 200 to mapOf("ok" to true, "version" to "stub", "fake" to true)
        Regex("^/org/orgs/[^/]+/missions$").matches(path) && method == "POST" -> orgMissionAnswer ?: (200 to mapOf(
            "id" to "m_stub" + (calls.count { it.path == path } + 100), "org_id" to path.split("/")[3],
            "role" to (body?.path("role")?.asText()?.ifEmpty { null } ?: "lead"), "status" to "queued",
            "task_id" to body?.path("task_id")?.asText(), "title" to body?.path("title")?.asText()))
        // keel 0.18.65 Settings › Review with nothing written: keel's two reviewers (engine runtime/review_config.py)
        path == "/review-config/view" -> 200 to reviewConfigView(body?.path("models")?.path("default"))
        path == "/setup/status" -> 200 to mapOf("state" to "running", "mode" to "container", "busy" to true,
            "line" to "installing php8.3-cli for billing-router…", "missing" to listOf("php8.3-cli"), "failed" to emptyList<String>())
        path == "/diagrams/ascii" -> if (body?.path("kind")?.asText() == "pie") 400 to mapOf("error" to "no diagram kind \"pie\"")
            else 200 to mapOf("kind" to body?.path("kind")?.asText(), "text" to "stub ${body?.path("kind")?.asText()} ${body?.path("width")?.asInt()}\n", "lines" to 1)
        path == "/agents/ask" -> 200 to (askAnswer ?: mapOf("ok" to true, "fake" to true, "text" to ""))
        path == "/templates" -> 200 to listOf(featureTemplate, knowledgeTemplate, ciFixTemplate) + extraTemplates
        path == "/plugins/ci/runs" -> 200 to ciRuns.filter { body?.path("branch")?.asText().isNullOrBlank() || it["branch"] == body?.path("branch")?.asText() }
        path == "/plugins/ci/run" -> 200 to (ciRuns.firstOrNull { it["id"] == body?.path("run")?.asLong() }?.plus(mapOf("jobs" to emptyList<Any>(), "log" to "FAIL"))
            ?: mapOf("error" to "no run"))
        path == "/plugins/ci/rerun" -> 200 to mapOf("id" to body?.path("run")?.asLong(), "rerun" to true)
        // v0.10.0 plugins: the catalog, and the engine's database and git calls (echoed so tests see what went out)
        path == "/plugins" -> 200 to listOf(
            mapOf("name" to "db", "title" to "Database", "installable" to true, "tools" to mapOf("server" to "keel-db", "read" to listOf("db_query")),
                "actions" to listOf(mapOf("name" to "db:check", "with" to mapOf("sql" to "required"), "summary" to "a data check"))),
            mapOf("name" to "git", "title" to "Git", "installable" to true, "tools" to mapOf("server" to "keel-git", "read" to listOf("git_status")),
                "actions" to listOf(mapOf("name" to "git:push", "with" to emptyMap<String, Any>(), "summary" to "push"))),
            mapOf("name" to "ci", "title" to "CI/CD", "installable" to true, "tools" to mapOf("server" to "keel-ci", "read" to listOf("ci_runs")),
                "actions" to listOf(mapOf("name" to "ci:wait", "with" to emptyMap<String, Any>(), "summary" to "wait for CI")),
                "workflows" to listOf("ci-fix")),
            mapOf("name" to "review", "title" to "Code Review", "installable" to true, "needs" to listOf("github"), "actions" to emptyList<Any>()))
        path == "/plugins/db/test" -> 200 to (if (body?.path("connection")?.path("url")?.asText()?.contains("wrong") == true)
            mapOf("ok" to false, "error" to "keel could not reach local: password authentication failed", "hint" to "Check the password.")
            else mapOf("ok" to true, "server" to "PostgreSQL 16.4", "tables" to 23, "ms" to 12))
        path == "/plugins/db/databases" -> if (body?.path("connection")?.path("url")?.asText()?.contains("wrong") == true)
            502 to mapOf("error" to "keel could not reach ${body.path("connection").path("name").asText()}: auth failed for " +
                body.path("connection").path("url").asText(), "hint" to "Check the password.")
            else 200 to mapOf("databases" to listOf(mapOf("name" to "app"), mapOf("name" to "scores")))
        path == "/plugins/db/suggest" -> 200 to listOf(
            mapOf("name" to "db", "kind" to "postgres", "url" to "postgres://app:app@localhost:15432/scores", "env" to "local", // keel:allow-secret
                "source" to "docker-compose.yml (service db)", "shown" to "postgres://app:•••@localhost:15432/scores")) // keel:allow-secret
        path == "/plugins/db/schema" -> 200 to mapOf("connection" to body?.path("connection")?.path("name")?.asText(), "kind" to "postgres",
            "tables" to listOf(mapOf("name" to "scores", "columns" to emptyList<Any>(), "fks" to emptyList<Any>())))
        // #96 an agent's query on a private connection: an id, never the rows; the person's results routes
        path == "/plugins/db/query" && body?.path("private")?.asBoolean() == true -> 200 to mapOf("private" to true,
            "id" to "r_000000000001", "connection" to body.path("connection").path("name").asText(), "columns" to listOf("n"))
        path == "/plugins/db/results" -> 200 to listOf(mapOf("id" to "r_000000000001", "project" to body?.path("project")?.asText(),
            "connection" to "local", "sql" to "select 1", "who" to "test", "columns" to listOf("n"), "count" to 1))
        path == "/plugins/db/result" -> if (body?.path("id")?.asText() == "r_000000000001")
            200 to mapOf("id" to "r_000000000001", "project" to body.path("project").asText(), "columns" to listOf("n"),
                "rows" to listOf(listOf(1)), "count" to 1)
            else 404 to mapOf("error" to "This result is gone.")
        path == "/plugins/db/forget" -> 200 to mapOf("ok" to true)
        path == "/plugins/db/query" -> 200 to mapOf("connection" to body?.path("connection")?.path("name")?.asText(),
            "kind" to if (body?.path("change")?.asBoolean() == true) "change" else "read", "sql" to body?.path("sql")?.asText(),
            "columns" to listOf("n"), "rows" to listOf(listOf(1)), "count" to 1, "changed" to 2, "done" to (body?.path("confirm")?.asBoolean() == true))
        path.startsWith("/plugins/git/") -> 200 to mapOf("op" to path.removePrefix("/plugins/git/"), "branch" to "feat/x", "sha" to "abc1234def",
            "subject" to "s", "files" to listOf("a"))
        // keel2 mcp's question (engine approvals.ask_person): a new id each time, with the call's key when it has one
        path == "/plugins/ask" -> 200 to (mapOf("id" to "p_%012x".format(pluginAsks.incrementAndGet()), "kind" to "plugin", "source" to "mcp",
            "session" to "mcp", "project" to body?.path("project")?.asText(), "title" to body?.path("title")?.asText(),
            "command" to body?.path("command")?.asText()) + (body?.path("key")?.takeIf { it.isTextual }?.let { mapOf("key" to it.asText()) } ?: emptyMap()))
        path.matches(Regex("/plugins/ask/[^/]+/close")) -> 200 to mapOf("closed" to pluginAskCloses)
        path.startsWith("/plugins/ask/") -> 200 to mapOf("id" to path.substringAfterLast("/"), "decision" to "allow", "why" to "")
        path == "/providers/models" -> 200 to mapOf(
            "fake" to listOf(mapOf("id" to "fake", "label" to "Fake model")),
            "claude" to listOf(mapOf("id" to "claude-sonnet", "label" to "Sonnet")),
        )
        path == "/workflows/validate" -> {
            val yaml = body?.get("yaml")?.asText() ?: ""
            val at = yaml.lines().indexOfFirst { it.contains("INVALID") } + 1
            if (yaml.contains("INVALID")) 200 to mapOf("ok" to false, "errors" to listOf("step INVALID is not allowed"),
                "lines" to listOf(mapOf("line" to at, "message" to "step INVALID is not allowed")))
            else 200 to mapOf("ok" to true, "errors" to emptyList<String>(), "lines" to emptyList<Any>())
        }
        // the engine's starter (keel_engine/workflows/editor.py), in short
        path == "/workflows/starter" -> {
            val q = query.orEmpty().split('&').filter { '=' in it }.associate {
                it.substringBefore('=') to java.net.URLDecoder.decode(it.substringAfter('='), Charsets.UTF_8)
            }
            val name = q["name"]?.ifBlank { null } ?: "My workflow"
            200 to mapOf("yaml" to "# $name: a small workflow to start from. Change it, then Save.\n\nid: ${q["id"] ?: "my-workflow"}\n" +
                "name: $name\nversion: 1\nkeel_rules: ${q["keel_rules"] ?: "true"}\n\nsteps:\n\n" +
                "  - id: plan\n    kind: agent\n    name: plan\n    phase: spec\n    agent: explorer\n\n" +
                "  - id: plan_ok\n    kind: gate\n    name: plan approval\n    phase: spec\n    back: plan\n    lock: true\n")
        }
        path == "/workflows/estimate" -> 200 to mapOf(
            "tokens" to 1000, "low" to 800, "high" to 1500, "cost_usd" to 0.0, "premium_requests" to 0,
            "by_provider" to mapOf("fake" to 1000), "per_step" to emptyList<Any>(),
        )
        path == "/helper/sessions" && method == "POST" -> {
            val id = "h_stub_${helperSessions.size + 1}"
            val sess = mutableMapOf<String, Any?>("id" to id, "project" to body?.get("project_id")?.asText(), "root" to body?.get("root")?.asText(),
                "mode" to (body?.get("mode")?.asText() ?: "ask"), "title" to (body?.get("title")?.asText()?.ifBlank { null } ?: "New chat"),
                "model" to body?.get("model")?.let { mapper.convertValue(it, Map::class.java) }, "status" to "idle", "turns" to 0,
                "thread_id" to body?.get("thread_id")?.asText(),
                "messages" to emptyList<Any>())
            helperSessions[id] = sess
            200 to sess
        }
        path == "/helper/sessions" -> 200 to helperSessions.values.toList()
        // core approvals (engine keel_engine/approvals.py): the same waiting questions as KeelBot's old routes
        path == "/approvals" -> 200 to helperQuestions.toList()
        path.matches(Regex("/approvals/[^/]+")) -> {
            val id = path.split('/')[2]
            val q = helperQuestions.firstOrNull { it["id"] == id }
            when {
                method != "POST" -> 200 to (if (q != null) mapOf("id" to id, "waiting" to true) else mapOf("id" to id, "decision" to "allow", "why" to ""))
                q == null -> 404 to mapOf("error" to "That question was answered already, or its command ended.")
                else -> { helperQuestions.remove(q); 200 to mapOf("id" to id, "decision" to body?.get("decision")?.asText()) }
            }
        }
        path == "/helper/permissions" -> 200 to helperQuestions.toList()
        path.matches(Regex("/helper/permissions/[^/]+")) && method == "POST" -> {
            val id = path.split('/')[3]
            val q = helperQuestions.firstOrNull { it["id"] == id }
            if (q == null) 404 to mapOf("error" to "That question was answered already.")
            else { helperQuestions.remove(q); 200 to mapOf("id" to id, "decision" to body?.get("decision")?.asText()) }
        }
        path.matches(Regex("/helper/sessions/[^/]+/changes")) -> 200 to listOf(mapOf("path" to "src/a.kt", "status" to "modified",
            "added" to 2, "removed" to 1, "diff" to "@@ -1 +1,2 @@"))
        path.matches(Regex("/helper/sessions/[^/]+/undo")) -> 200 to emptyList<Any>()
        // 0.18.19 undo / redo a whole KeelBot answer
        path.matches(Regex("/helper/sessions/[^/]+/(undo|redo)-turn")) -> 200 to mapOf("n" to 3, "text" to "add b",
            "files" to listOf("src/a.kt", "src/b.kt"), "messages" to listOf(3, 4))
        path.matches(Regex("/helper/sessions/[^/]+/(handover|release)")) -> 200 to helperHandover
        path.matches(Regex("/helper/sessions/[^/]+/done")) -> 200 to mapOf("ok" to true, "sha" to "abc1234", "message" to "green: helper: x",
            "files" to listOf("src/a.kt"))
        // 0.18.18 the person's earlier prompts of a project, newest first (keel TUI's ↑ / ↓)
        path == "/helper/prompts" -> 200 to (if (query?.contains("project=") != true) emptyList() else listOf("And the tests?", "Where does it start?"))
        path == "/helper/commands" -> 200 to listOf(mapOf("name" to "explain", "description" to "Explain", "plugin" to "core", "source" to "keel"))
        path.matches(Regex("/helper/sessions/[^/]+/turn")) -> {
            val id = path.split('/')[3]
            if (!helperSessions.containsKey(id)) 404 to mapOf("error" to "No KeelBot session $id.")
            else 200 to mapOf("session" to id, "call_id" to "call-$id", "n" to 1, "command" to null)
        }
        path.matches(Regex("/helper/sessions/[^/]+/stop")) -> 200 to helperSessions[path.split('/')[3]]
        path.matches(Regex("/helper/sessions/[^/]+/compact")) -> 200 to mapOf("before" to 48000, "after" to 6000)
        // 0.18.18 keel TUI's `!command`, run through keel's guard
        path.matches(Regex("/helper/sessions/[^/]+/run")) -> 200 to mapOf("command" to body?.get("command")?.asText(), "exit" to 0,
            "output" to "README.md\n", "refused" to null)
        path.matches(Regex("/helper/sessions/[^/]+/export")) -> 200 to mapOf("path" to ".keel/chats/${path.split('/')[3]}.md", "messages" to 2)
        path.matches(Regex("/helper/sessions/[^/]+")) -> {
            val id = path.split('/')[3]
            val sess = helperSessions[id]
            when {
                sess == null -> 404 to mapOf("error" to "No KeelBot session $id.")
                method == "DELETE" -> { helperSessions.remove(id); 200 to mapOf("ok" to true) }
                method == "PATCH" -> {
                    body?.get("title")?.asText()?.let { sess["title"] = it }
                    body?.get("model")?.let { sess["model"] = mapper.convertValue(it, Map::class.java) }
                    200 to sess
                }
                else -> 200 to sess
            }
        }
        // v0.8.0: the eval sets, and a case's project made for real (a git repo with one commit on main)
        path == "/evals" -> 200 to evalSets
        path == "/evals/prepare" -> {
            val dest = java.nio.file.Paths.get(body!!["dest"].asText())
            java.nio.file.Files.createDirectories(dest)
            java.nio.file.Files.writeString(dest.resolve("README.md"), "# eval\n")
            git(dest, "init", "-q", "-b", "main")
            git(dest, "add", "-A")
            git(dest, "commit", "-qm", "chore: eval project")
            200 to mapOf("path" to dest.toString(), "set" to body["name"].asText(), "cases" to emptyList<Any>())
        }
        // v0.7.x: a flow's worktree, made for real in the test project (the board reads its git)
        path == "/worktrees" && method == "POST" -> {
            val root = java.nio.file.Paths.get(body!!["root"].asText())
            val name = body["name"].asText()
            val branch = body["branch"].asText()
            val dir = root.resolve(".keel/worktrees").resolve(name)
            val start = body.get("start")?.takeIf { !it.isNull }?.asText() ?: "HEAD"
            val ok = git(root, "worktree", "add", "-q", "-b", branch, dir.toString(), start)
            if (!ok) 409 to mapOf("error" to "git could not make the worktree $name.")
            else 200 to mapOf("path" to dir.toString(), "branch" to branch, "base" to start)
        }
        path == "/worktrees/remove" -> {
            val root = java.nio.file.Paths.get(body!!["root"].asText())
            git(root, "worktree", "remove", "--force", root.resolve(".keel/worktrees").resolve(body["name"].asText()).toString())
            200 to mapOf("ok" to true)
        }
        // 0.18.65 the project's base (runtime/bases.py view) and the person's choice
        path == "/base" -> 200 to mapOf("name" to "main", "ref" to "github/main", "canonical" to "github", "missing" to null,
            "choice" to body?.path("choice")?.asText())
        // 0.18.64 every remote fetched for real (`git fetch <name>`), one result each, as the engine answers
        path == "/remotes/fetch" && method == "POST" -> {
            val root = java.nio.file.Paths.get(body!!["root"].asText())
            val names = ProcessBuilder("git", "remote").directory(root.toFile()).start().inputStream.bufferedReader().readText()
                .lines().filter { it.isNotBlank() }
            val fetched = names.map { n -> if (git(root, "fetch", "-q", n)) mapOf("remote" to n, "ok" to true)
                else mapOf("remote" to n, "ok" to false, "error" to "fetch failed") }
            200 to mapOf("base" to "main", "remotes" to fetched, "fetched" to fetched,
                "note" to fetched.filter { it["ok"] == false }.joinToString("; ") { "fetch from ${it["remote"]} failed: fetch failed; the base may be stale" })
        }
        path.matches(Regex("/threads/[^/]+/sync")) && method == "POST" -> {
            val id = path.split('/')[2]
            200 to mapOf("ok" to true, "synced" to true, "mode" to (body?.get("mode")?.asText() ?: "merge"),
                "onto" to (body?.get("onto")?.asText() ?: "origin/main"), "note" to "merged", "thread" to state(id))
        }
        path == "/threads" && method == "POST" -> (nextThreadIds.poll() ?: "t-stub-1").let { id ->
            200 to (mapOf("thread_id" to id) + (threadSources[id]?.let { mapOf("source" to it) } ?: emptyMap()) +
                (baseNote?.let { mapOf("base_note" to it) } ?: emptyMap()))
        }
        path.matches(Regex("/threads/[^/]+")) -> 200 to state(path.removePrefix("/threads/"))
        // 0.18.64 a flow's document: GET reads it, PUT replaces it (a test reads what was sent with lastBody)
        path.matches(Regex("/threads/[^/]+/document")) -> 200 to mapOf("thread_id" to path.split('/')[2],
            "path" to ".keel/specs/clarify/2026-10-28-t.md", "kind" to "clarify", "exists" to true, "waiting" to "result",
            "text" to (if (method == "PUT") body?.get("text")?.asText() else "# t\n"), "edited" to (method == "PUT"))
        // 0.18.64 the AC gate's code: one RED commit with one test file (a test reads the query it got from calls)
        path.matches(Regex("/threads/[^/]+/ac-code")) -> 200 to mapOf("thread_id" to path.split('/')[2], "ac" to "AC-1",
            "red" to mapOf("sha" to "a1b2c3d4", "short" to "a1b2c3d", "subject" to "test(AC-1): an order keeps its lines",
                "files" to listOf(mapOf("path" to "tests/test_orders.py", "status" to "added", "added" to 2, "removed" to 0,
                    "bucket" to "test", "diff" to "@@ -0,0 +1,2 @@\n+a\n+b", "lines" to 3, "truncated" to false))),
            "green" to null, "commits" to 1, "files" to 1, "added" to 2, "removed" to 0, "truncated" to false)
        // 0.18.64 a model for one flow: echoes what it got as the engine's view
        path.matches(Regex("/threads/[^/]+/models")) -> 200 to mapOf("thread_id" to path.split('/')[2],
            "changed" to listOfNotNull(body?.get("step")?.asText()?.let { "step:$it" } ?: body?.get("agent")?.asText()),
            "models" to (body?.get("model")?.let { mapOf("picked" to mapper.convertValue(it, Map::class.java)) } ?: emptyMap<String, Any>()))
        path.endsWith("/mode") && method == "POST" -> {
            val id = path.split('/')[2]
            val mode = body?.get("mode")?.asText() ?: ""
            if (mode !in setOf("manual", "important", "auto", "readonly")) 400 to mapOf("error" to "\"$mode\" is not a run mode.")
            else { modes[id] = mode; 200 to state(id) }
        }
        path.endsWith("/rules") && method == "POST" -> {
            val id = path.split('/')[2]
            val mode = body?.get("mode")?.asText() ?: ""
            if (mode !in setOf("normal", "safety-only")) 400 to mapOf("error" to "\"$mode\" is not a rules mode.")
            else { rulesModes[id] = mode; 200 to state(id) }
        }
        path.endsWith("/resume") -> {
            val id = path.split('/')[2]
            overrides.remove(id)
            val unlock = body?.get("payload")?.get("unlock")?.let { mapper.convertValue(it, Map::class.java) }
            200 to (state(id, "running") + (if (unlock != null) mapOf("unlocks" to listOf(unlock)) else emptyMap()))
        }
        path.endsWith("/unlocks") && method == "POST" -> {
            val id = path.split('/')[2]
            val phase = body?.get("phase")?.asText() ?: state(id)["phase"]
            val item = mapOf("path" to body?.get("path")?.asText(), "phase" to phase, "by" to "api", "reason" to body?.get("reason")?.asText())
            val list = unlocks.getOrPut(id) { java.util.concurrent.CopyOnWriteArrayList() }
            if (list.none { it["path"] == item["path"] && it["phase"] == item["phase"] }) list += item
            200 to list
        }
        path.endsWith("/unlocks") -> 200 to unlocks[path.split('/')[2]].orEmpty()
        path.endsWith("/stop") -> 200 to state(path.split('/')[2], "stopped")
        path.endsWith("/history") -> 200 to listOf(mapOf("id" to "c1", "n" to 1, "step" to "spec", "at" to "2026-10-03T00:00:00Z", "note" to "start"))
        path == "/providers/test" -> 200 to (providerTestAnswer ?: mapOf("ok" to true, "text" to "OK", "ms" to 3))
        path.matches(Regex("/projects/[^/]+/scan")) -> {
            val pid = path.split('/')[2]
            index[pid] = mapOf("project" to pid, "root" to body?.get("root")?.asText(), "status" to "indexing", "files" to 0, "symbols" to 0,
                "rebuild" to (body?.get("rebuild")?.asBoolean() ?: false))
            200 to index[pid]
        }
        path.matches(Regex("/projects/[^/]+/index")) -> {
            val pid = path.split('/')[2]
            200 to (index[pid] ?: mapOf("project" to pid, "status" to "idle", "files" to 0, "symbols" to 0))
        }
        path.matches(Regex("/projects/[^/]+/map")) && method == "POST" -> {
            val pid = path.split('/')[2]
            maps[pid] = mapOf("sha" to "abc1234", "at" to "2026-10-05T00:00:00Z", "counts" to mapOf("tables" to 1),
                "levels" to mapOf("er" to mapOf("nodes" to emptyList<Any>(), "edges" to emptyList<Any>(), "width" to 100, "height" to 100)),
                "root" to body?.get("root")?.asText())
            200 to maps[pid]
        }
        path.matches(Regex("/projects/[^/]+/map")) -> 200 to (maps[path.split('/')[2]] ?: mapOf("missing" to "No map yet. Build it to draw one."))
        path.matches(Regex("/projects/[^/]+/graph")) -> 200 to mapOf("available" to true, "counts" to mapOf("units" to 2),
            "groups" to listOf(mapOf("id" to "package:com.x.app", "kind" to "package", "name" to "com.x.app", "label" to "app", "path" to listOf("app"))),
            "units" to listOf(mapOf("id" to "class:svc", "name" to "Svc", "kind" to "class", "group" to "package:com.x.app")), "links" to emptyList<Any>())
        path.matches(Regex("/projects/[^/]+/graph/search")) -> 200 to mapOf("available" to true,
            "results" to listOf(mapOf("id" to "class:svc", "name" to "Svc", "q" to body?.get("q")?.asText())))
        path.matches(Regex("/projects/[^/]+/graph/node")) -> 200 to mapOf("available" to true, "level" to "unit",
            "focus" to mapOf("id" to body?.get("id")?.asText(), "name" to "Svc"), "depth" to body?.get("depth")?.asInt(), "nodes" to emptyList<Any>(), "edges" to emptyList<Any>())
        path.matches(Regex("/projects/[^/]+/hunts")) -> 200 to listOf(mapOf("run" to "2026-10-05-01", "mode" to "semi", "open" to 1,
            "counts" to mapOf("candidate" to 0, "proven" to 1, "unproven" to 0, "false" to 0)))
        path.matches(Regex("/projects/[^/]+/hunts/[^/]+/close")) -> {
            val id = body?.get("id")?.asText()
            200 to mapOf("run" to path.split('/')[4], "candidates" to listOf(mapOf("id" to id, "status" to "proven",
                "close" to mapOf("as" to body?.get("as")?.asText(), "note" to body?.get("note")?.asText()))))
        }
        path.matches(Regex("/projects/[^/]+/hunts/[^/]+")) -> {
            val run = path.split('/')[4]
            if (run == "nope") 404 to mapOf("error" to "No hunt nope in project ${path.split('/')[2]}.")
            else 200 to mapOf("run" to run, "candidates" to listOf(mapOf("id" to "F-001", "status" to "proven", "severity" to "high")),
                "groups" to emptyList<Any>(), "report_markdown" to "# Bug hunt")
        }
        path == "/steps/explain" -> {
            val step = body?.get("step_id")?.asText()
            if (step == "nope") 404 to mapOf("error" to "No step 'nope' in workflow feature.")
            else 200 to mapOf("id" to step, "name" to step, "kind" to "agent", "phase" to "red", "thread" to (body?.has("thread_id") == true),
                "rules" to mapOf("buckets" to emptyList<Any>(), "shell_refused" to emptyList<Any>()), "next" to emptyList<Any>())
        }
        path == "/mcp/tools" -> 200 to mapOf("ok" to true, "tools" to listOf(mapOf("name" to "keel_next", "description" to "next step")))
        else -> 404 to mapOf("error" to "no route $path")
    }

    private fun handle(ex: HttpExchange) {
        val text = ex.requestBody.readAllBytes().toString(Charsets.UTF_8)
        val body = if (text.isBlank()) null else runCatching { mapper.readTree(text) }.getOrNull()
        val path = ex.requestURI.path
        calls += Call(ex.requestMethod, path, body, ex.requestURI.query)
        val (code, res) = route(ex.requestMethod, path, body, ex.requestURI.query)
        val bytes = mapper.writeValueAsBytes(res)
        ex.responseHeaders.add("Content-Type", "application/json")
        ex.sendResponseHeaders(code, bytes.size.toLong())
        ex.responseBody.use { it.write(bytes) }
    }

    companion object {
        fun start(): StubEngine {
            val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
            val stub = StubEngine(server)
            server.createContext("/") { stub.handle(it) }
            server.start()
            return stub
        }
    }
}
