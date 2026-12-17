package keel.api.flow

import keel.api.common.BadRequest
import keel.api.common.Conflict
import keel.api.connections.ConnectionService
import keel.api.connections.ModelServerService
import keel.api.connections.SecretService
import keel.api.engine.EngineClient
import keel.api.settings.Model
import org.springframework.stereotype.Component

/**
 * #267 one connection per flow (docs/plans/flow-connection.md; the engine's models/connection.py has the same rules).
 *
 * A flow starts on ONE connection: an API provider (`claude`, `codex`, `copilot`, `vertex`, one local model server
 * `local:<server>`, `fake`), or one connected session (`session:<id>`). Every model call of the flow runs there; the
 * engine pins each step's model to it and stops a call when it is not ready. The api resolves it at the start, checks it
 * is set up, and sends the flow only that connection's keys.
 */
@Component
class FlowConnections(
    private val connections: ConnectionService,
    private val secrets: SecretService,
    private val servers: ModelServerService,
    private val engine: EngineClient,
) {
    companion object {
        private val MAPPER = com.fasterxml.jackson.databind.ObjectMapper()
        val LABELS = mapOf("claude" to "Anthropic", "codex" to "OpenAI", "copilot" to "GitHub Copilot", "vertex" to "Vertex AI",
            "local" to "Local", "fake" to "Fake model")
        val API_PROVIDERS = listOf("claude", "codex", "copilot", "vertex", "local", "fake")
        /** The key names that carry a provider's login or config: only the flow's connection's may reach it. */
        val KEY_NAMES = setOf("claude", "codex", "copilot", "copilot_login", "vertex", "local")

        fun endpointOf(model: Model): String? = model.model.substringBefore("/", "").ifBlank { null }

        /** Is this model on the connection? (the engine's connection.same) */
        fun onConnection(conn: Map<String, Any?>, model: Model): Boolean {
            if (conn["kind"] != "api") return false
            val provider = conn["provider"] as? String ?: return false
            if (model.provider != provider) return false
            val ep = conn["endpoint"] as? String
            return provider != "local" || ep == null || endpointOf(model) == ep
        }

        fun label(conn: Map<String, Any?>): String {
            if (conn["kind"] == "session") return "Connected session · ${conn["client"] ?: "an MCP client"}"
            if (conn["kind"] == "legacy" || conn["kind"] == null) return "Several models (started before keel 0.45)"
            val p = conn["provider"] as? String ?: ""
            val m = ((conn["model"] as? Map<*, *>)?.get("model") as? String)?.takeIf { it.isNotBlank() }
            val ep = (conn["endpoint"] as? String)?.let { " · $it" } ?: ""
            return "${LABELS[p] ?: p}$ep" + (m?.substringAfter("/")?.let { " · $it" } ?: "")
        }

        fun name(conn: Map<String, Any?>): String = when (conn["kind"]) {
            "session" -> "session:${conn["session"]}"
            "api" -> if (conn["provider"] == "local" && conn["endpoint"] != null) "local:${conn["endpoint"]}" else conn["provider"] as String
            else -> "legacy"
        }

        private fun modelMap(m: Model): Map<String, Any?> =
            mapOf("provider" to m.provider, "mode" to "api", "model" to m.model, "effort" to m.effort).filterValues { it != null }
    }

    /**
     * The flow's connection at the start, in this order (plan 4.2): an explicit [raw] wins; else the provider of the start's
     * [startModel] (a quality run); else the session the options name (`runner: session`); else the [default]'s provider.
     * A [startModel] and a [raw] that disagree are refused.
     */
    fun resolve(raw: Any?, startModel0: Model?, default0: Model, options: Map<String, Any?>?): Map<String, Any?> {
        val startModel = startModel0?.let(::canonical)
        val default = canonical(default0)
        val asked: Map<String, Any?> = when (raw) {
            null -> when {
                startModel != null -> api(startModel.provider, endpointOf(startModel), startModel)
                options?.get("runner") == "session" && options["session"] != null -> mapOf("kind" to "session", "session" to options["session"])
                else -> api(default.provider, endpointOf(default).takeIf { default.provider == "local" }, default)
            }
            is String -> parse(raw.trim(), startModel ?: default)
            is Map<*, *> -> parseMap(raw, startModel ?: default)
            else -> throw BadRequest("connection is a name (claude, local:<server>, session:<id>) or an object")
        }
        if (asked["kind"] == "api" && startModel != null && !onConnection(asked, startModel)) {
            throw BadRequest("The model ${startModel.provider} · ${startModel.model} is not on the connection ${label(asked)}.",
                "Start the flow on that model's connection, or drop the model.")
        }
        return asked + ("label" to label(asked))
    }

    private fun parse(v: String, model: Model): Map<String, Any?> = when {
        v == "session" -> throw BadRequest("Name the connected session: session:<id>.", "keel_sessions lists the connected sessions.")
        v.startsWith("session:") -> mapOf("kind" to "session", "session" to v.removePrefix("session:"))
        v.startsWith("local:") -> api("local", v.removePrefix("local:"), model)
        else -> api(v, null, model)
    }

    private fun parseMap(m: Map<*, *>, model: Model): Map<String, Any?> {
        val kind = m["kind"] as? String ?: if (m["session"] != null) "session" else "api"
        if (kind == "session") return mapOf("kind" to "session", "session" to m["session"]?.toString())
        if (kind != "api") throw BadRequest("connection kind \"$kind\" is not api or session.")
        val own = (m["model"] as? Map<*, *>)?.let { Model(it["provider"]?.toString() ?: "", "api", it["model"]?.toString() ?: "", it["effort"]?.toString()) }
        return api(m["provider"]?.toString() ?: "", m["endpoint"]?.toString(), own?.let(::canonical) ?: model)
    }

    /** An API connection; its model: [model] when it is on it, else the provider's default (a local server: none). */
    private fun api(provider: String, endpoint0: String?, model: Model): Map<String, Any?> {
        // a bare `local` is the one server when there is only one (plan 4.6), else the server the model names; with
        // several servers and none named, the start is refused (a local connection is always ONE server)
        val names = if (provider == "local") servers.local().endpoints.map { it.name } else emptyList()
        val endpoint = endpoint0 ?: if (provider == "local") (names.singleOrNull() ?: endpointOf(model)?.takeIf { it in names }) else null
        if (provider == "local" && endpoint == null && names.size > 1) throw BadRequest(
            "Name the local model server this flow runs on: keel has ${names.size} of them.",
            "Pick one: ${names.joinToString { "local:$it" }} (or save a model with its server: <server>/<model>).")
        if (provider !in API_PROVIDERS) throw BadRequest("keel has no connection called \"$provider\".",
            "One of: ${API_PROVIDERS.joinToString()}, local:<server> or session:<id>.")
        val base = mapOf("kind" to "api", "provider" to provider) + (endpoint?.let { mapOf("endpoint" to it) } ?: emptyMap())
        val own = if (onConnection(base, model)) model else when (provider) {
            "fake" -> Model("fake", "api", "fake")
            "local" -> localModel(endpoint ?: "", emptyList())
                ?: throw BadRequest("The connection ${label(base)} has no model yet: the server lists none, or it does not answer.",
                    "Start the server, or pick one of its models in Settings › Models & keys.")
            else -> Model(provider, "api", ConnectionService.DEFAULT_MODELS[provider] ?: provider)
        }
        return base + ("model" to modelMap(own))
    }

    /** null when the connection is set up now; else why not, in the engine's words ("connection X is not connected: ..."). */
    fun notReady(conn: Map<String, Any?>): String? {
        if (conn["kind"] != "api") return null
        val p = conn["provider"] as String
        if (p == "local") {
            val ep = conn["endpoint"] as? String
            val names = servers.local().endpoints.map { it.name }
            if (names.isEmpty() || (ep != null && ep !in names)) return "connection ${label(conn)} is not connected: keel has no local model server" +
                (ep?.let { " called $it" } ?: "") + "."
            return null
        }
        if (connections.isSetUp(p)) return null
        return "connection ${label(conn)} is not connected: " + when (p) {
            "copilot" -> "keel has no GitHub token, and this computer's GitHub login was not tested yet."
            "vertex" -> "Vertex AI is not set up."
            else -> "keel has no API key for ${LABELS[p] ?: p}."
        }
    }

    /**
     * Refuses a start on a connection that is not set up (409), naming the ones that are. #271 [agents]: the flow's agents
     * that would call it (null: not known, so a connection that is not set up is refused); an empty list (a flow of
     * checks only, no agent and no child flow) calls no model, so nothing is refused.
     */
    fun requireReady(conn: Map<String, Any?>, agents: List<String>? = null) {
        if (agents != null && agents.isEmpty()) return
        val why = notReady(conn) ?: return
        val ok = ready().joinToString { it["label"] as String }.ifBlank { "none yet" }
        val who = agents?.let { " These agents of the flow would call it: ${it.joinToString()}." } ?: ""
        throw Conflict(why + who, "Set it up in Settings › Models & keys, start this flow on another model or a connected one ($ok), " +
            "or on a connected session where the flow allows it.")
    }

    /**
     * #267 the model a local server's connection runs (plan 4.2 "the connection's model"): one of [preferred] on that
     * server, else the first model the server lists in keel's catalog; null when it lists none (it does not answer).
     */
    private fun localModel(server: String, preferred0: List<Model>, listed: () -> List<String> = ::serverModels): Model? {
        val preferred = preferred0.map(::canonical)
        preferred.firstOrNull { it.provider == "local" && endpointOf(it) == server }?.let { return it }
        return listed().firstOrNull { it.startsWith("$server/") }?.let { Model("local", "api", it) }
    }

    /**
     * #267 a local model id as `<server>/<model>`: a bare id (or one whose first part names no server) is the only
     * server's when there is exactly one (the engine's canonical_local does the same), so matching a server never
     * drops the model the person saved.
     */
    fun canonical(m: Model): Model {
        if (m.provider != "local") return m
        val names = servers.local().endpoints.map { it.name }
        if (m.model.substringBefore("/", "") in names) return m
        return names.singleOrNull()?.let { m.copy(model = "$it/${m.model}") } ?: m
    }

    /** The local servers' models as keel's catalog lists them ("<server>/<model>"); empty when the engine cannot ask. */
    private fun serverModels(): List<String> = runCatching {
        engine.post("/providers/models", mapOf("keys" to servers.catalogKeys())).path("local").path("modes").path("api").map { it.path("id").asText() }
    }.getOrDefault(emptyList())

    /** The keys a flow on this connection gets: its own provider's key or config only (a session: none). */
    fun keys(conn: Map<String, Any?>?): Map<String, String> {
        if (conn == null || conn["kind"] != "api") return emptyMap()
        val p = conn["provider"] as String
        val out = secrets.engineKeys(p, "api").toMutableMap()
        if (p == "copilot" && out["copilot"] == null && connections.copilotMachineLogin()) out["copilot_login"] = "machine"
        // a local connection is ONE server: its config only, never the other servers' URLs or keys
        val ep = conn["endpoint"] as? String
        if (p == "local" && ep != null) out["local"]?.let { raw ->
            val cfg = runCatching { MAPPER.readTree(raw) as com.fasterxml.jackson.databind.node.ObjectNode }.getOrNull()
            if (cfg != null) {
                val only = MAPPER.createArrayNode().apply { cfg.path("endpoints").filter { it.path("name").asText() == ep }.forEach { add(it) } }
                cfg.set<com.fasterxml.jackson.databind.JsonNode>("endpoints", only)
                out["local"] = MAPPER.writeValueAsString(cfg)
            } else out.remove("local")        // a config that does not parse: none of it (never every server's)
        }
        return out
    }

    /** Keys of plugins and MCP servers may not carry a provider's login: the flow's connection decides that. */
    fun withoutConnectionKeys(keys: Map<String, String>): Map<String, String> = keys.filterKeys { it !in KEY_NAMES }

    /** The API connections that are set up now, each with its default model: the targets a person may pick. */
    fun ready(defaultModel0: Model? = null, localOnly: Boolean = false): List<Map<String, Any?>> {
        val defaultModel = defaultModel0?.let(::canonical)
        return API_PROVIDERS.filter { it != "fake" && (!localOnly || it in keel.api.settings.LocalOnly.ALLOWED) }.flatMap { p ->
        if (p == "local") {
            // #267 every server is a connection of its own; its model: the default when it is on it, else the first one
            // the server lists (a server that lists none does not answer: not ready, not offered)
            val listed by lazy { serverModels() }
            servers.local().takeIf { it.enabled }?.endpoints.orEmpty().mapNotNull { e ->
                val m = localModel(e.name, listOfNotNull(defaultModel)) { listed } ?: return@mapNotNull null
                api("local", e.name, m).let { it + ("label" to label(it)) }
            }
        } else if (connections.isSetUp(p)) listOf(api(p, null, defaultModel ?: Model(p, "api", ConnectionService.DEFAULT_MODELS[p] ?: p)).let { it + ("label" to label(it)) })
        else emptyList()
    }
    }
}
