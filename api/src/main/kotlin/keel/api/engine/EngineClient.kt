package keel.api.engine

import com.fasterxml.jackson.databind.JsonNode
import com.fasterxml.jackson.databind.ObjectMapper
import keel.api.common.ApiException
import keel.api.common.KeelProperties
import keel.api.common.RestClients
import org.springframework.http.HttpStatus
import org.springframework.http.MediaType
import org.springframework.stereotype.Component
import org.springframework.web.client.ResourceAccessException
import org.springframework.web.client.RestClient
import org.springframework.web.client.RestClientResponseException
import java.time.Duration

class EngineDown : ApiException(
    HttpStatus.SERVICE_UNAVAILABLE,
    "The engine is not running",
    "Start it with `cd engine && uv run keel-engine`, or check KEEL_ENGINE_URL.",
)

/**
 * The engine refused a call: its status (a 5xx becomes 502), its error and hint, and its whole answer in [body], so a
 * caller can pass on more of it (the marketplace's refusals list what is missing). Shown like any [ApiException].
 */
class EngineError(status: HttpStatus, message: String, hint: String?, val body: JsonNode?) : ApiException(status, message, hint)

/** Talks to the Python engine (FastAPI). Every call maps "cannot connect" to a 503 with a hint. */
@Component
class EngineClient(private val props: KeelProperties, private val mapper: ObjectMapper) {

    private fun client(readTimeout: Duration): RestClient {
        return RestClients.builder(Duration.ofSeconds(3), readTimeout)
            .baseUrl(props.engineUrl.trimEnd('/'))
            .defaultHeader("X-Keel-Token", props.token)
            .build()
    }

    private val fast by lazy { client(Duration.ofSeconds(30)) }
    private val slow by lazy { client(Duration.ofSeconds(180)) }
    /** v0.16.0 a plugin's install or update answers when its download and checks are done (up to 200 MB). */
    private val install by lazy { client(Duration.ofMinutes(20)) }

    fun get(path: String, long: Boolean = false): JsonNode = call {
        (if (long) slow else fast).get().uri(path).retrieve().body(JsonNode::class.java) ?: mapper.nullNode()
    }

    /** [path] is a template: `{name}` takes its value from [vars], encoded (a search word may hold any character). */
    fun get(path: String, vars: Map<String, Any?>): JsonNode = call {
        fast.get().uri(path, vars.mapValues { it.value ?: "" }).retrieve().body(JsonNode::class.java) ?: mapper.nullNode()
    }

    fun post(path: String, body: Any?, long: Boolean = false): JsonNode = call {
        (if (long) slow else fast).post().uri(path)
            .contentType(MediaType.APPLICATION_JSON)
            .body(mapper.valueToTree<JsonNode>(body ?: emptyMap<String, Any>()))
            .retrieve().body(JsonNode::class.java) ?: mapper.nullNode()
    }

    /** A call that waits for a download: the engine answers when it is done (a plugin's install or update). */
    fun postWaiting(path: String, body: Any?): JsonNode = call {
        install.post().uri(path)
            .contentType(MediaType.APPLICATION_JSON)
            .body(mapper.valueToTree<JsonNode>(body ?: emptyMap<String, Any>()))
            .retrieve().body(JsonNode::class.java) ?: mapper.nullNode()
    }

    fun patch(path: String, body: Any?): JsonNode = call {
        fast.patch().uri(path)
            .contentType(MediaType.APPLICATION_JSON)
            .body(mapper.valueToTree<JsonNode>(body ?: emptyMap<String, Any>()))
            .retrieve().body(JsonNode::class.java) ?: mapper.nullNode()
    }

    fun put(path: String, body: Any?): JsonNode = call {
        fast.put().uri(path)
            .contentType(MediaType.APPLICATION_JSON)
            .body(mapper.valueToTree<JsonNode>(body ?: emptyMap<String, Any>()))
            .retrieve().body(JsonNode::class.java) ?: mapper.nullNode()
    }

    fun delete(path: String): JsonNode = call {
        fast.delete().uri(path).retrieve().body(JsonNode::class.java) ?: mapper.nullNode()
    }

    /** v0.17.2 DELETE with a template, like [get] with vars: `{name}` takes its value from [vars], encoded once. */
    fun delete(path: String, vars: Map<String, Any?>): JsonNode = call {
        fast.delete().uri(path, vars.mapValues { it.value ?: "" }).retrieve().body(JsonNode::class.java) ?: mapper.nullNode()
    }

    /** Docker's healthcheck asks /api/health every 15 s: one client for it, not a new JDK HttpClient (and its selector
     *  thread) per call, which piled up dozens of idle threads between garbage collections. */
    private val probe by lazy { client(Duration.ofSeconds(2)) }

    /** True when GET /health answers within a short time. */
    fun health(): JsonNode? = try {
        probe.get().uri("/health").retrieve().body(JsonNode::class.java)
    } catch (e: Exception) {
        null
    }

    private fun call(block: () -> JsonNode): JsonNode {
        try {
            return block()
        } catch (e: ResourceAccessException) {
            throw EngineDown()
        } catch (e: RestClientResponseException) {
            val body = runCatching { mapper.readTree(e.responseBodyAsString) }.getOrNull()
            val msg = body?.get("error")?.asText() ?: body?.get("detail")?.toString() ?: "The engine refused the request"
            val hint = body?.get("hint")?.asText()
            val status = HttpStatus.resolve(e.statusCode.value()) ?: HttpStatus.BAD_GATEWAY
            throw EngineError(if (status.is5xxServerError) HttpStatus.BAD_GATEWAY else status, msg, hint, body)
        }
    }

    // ---- typed helpers -------------------------------------------------------------------

    fun templates(): JsonNode = get("/templates")
    fun validate(yaml: String): JsonNode = post("/workflows/validate", mapOf("yaml" to yaml))
    /** A new workflow's YAML: small, valid as it is, in keel's style. */
    fun starter(name: String, id: String, keelRules: Boolean): JsonNode =
        get("/workflows/starter?name={name}&id={id}&keel_rules={rules}", mapOf("name" to name, "id" to id, "rules" to keelRules))
    fun estimate(body: Map<String, Any?>): JsonNode = post("/workflows/estimate", body)
    fun startThread(body: Any): JsonNode = post("/threads", body, long = true)
    fun thread(id: String): JsonNode = get("/threads/$id")
    fun resume(id: String, body: Map<String, Any?>): JsonNode = post("/threads/$id/resume", body, long = true)
    fun stop(id: String): JsonNode = post("/threads/$id/stop", null)
    fun setMode(id: String, mode: String, by: String? = null): JsonNode =
        post("/threads/$id/mode", mapOf("mode" to mode) + (by?.let { mapOf("by" to it) } ?: emptyMap()))
    /** 0.18.64 the flow's models, and a model for this flow only (an agent, a step, an agent's steps in a phase). */
    fun threadModels(id: String): JsonNode = get("/threads/$id/models")
    /** 0.40 (#201) the flow's rules mode (normal | safety-only). */
    fun setRules(id: String, mode: String, by: String? = null): JsonNode =
        post("/threads/$id/rules", mapOf("mode" to mode) + (by?.let { mapOf("by" to it) } ?: emptyMap()))
    fun setThreadModels(id: String, body: Map<String, Any?>): JsonNode = post("/threads/$id/models", body)
    /** #267 the threads the engine waits to continue after a restart (running, or a person's switch not taken yet). */
    fun threadsToContinue(): List<String> = get("/threads-to-continue").path("threads").map { it.asText() }
    fun continueThread(id: String, keys: Map<String, String>?, root: String?,
                       switchKeys: Map<String, Map<String, String>>? = null): JsonNode =
        post("/threads/$id/continue", mapOf("keys" to keys, "root" to root, "switch_keys" to switchKeys).filterValues { it != null })
    fun history(id: String): JsonNode = get("/threads/$id/history")
    fun unlocks(id: String): JsonNode = get("/threads/$id/unlocks")
    fun addUnlock(id: String, body: Map<String, Any?>): JsonNode = post("/threads/$id/unlocks", body)
    /** 0.18.64 the flow's document (its clarify document or spec) from its file; replaced while the flow waits at a gate. */
    fun document(id: String): JsonNode = get("/threads/$id/document")
    fun writeDocument(id: String, body: Map<String, Any?>): JsonNode = put("/threads/$id/document", body)
    /** 0.18.64 the AC gate's code: the criterion's RED and GREEN commits with each file's diff; [sha] + [path]: one file. */
    fun acCode(id: String, ac: String, sha: String?, path: String?): JsonNode =
        get("/threads/{id}/ac-code?ac={ac}&sha={sha}&path={path}", mapOf("id" to id, "ac" to ac, "sha" to sha, "path" to path))
    fun rewind(id: String, checkpointId: String, keys: Map<String, String>? = null, root: String? = null): JsonNode =
        post("/threads/$id/rewind", mapOf("checkpoint_id" to checkpointId, "keys" to keys, "root" to root).filterValues { it != null }, long = true)
    fun mcpTools(spec: Any): JsonNode = post("/mcp/tools", spec, long = true)
    fun providerTest(body: Map<String, Any?>): JsonNode = post("/providers/test", body, long = true)
    fun models(): JsonNode = get("/providers/models")

    // ---- project scan: the parts' on_scan hooks (the code graph's index, the map). The Graph and Map plugins read what
    // it built with get/post, in their own controllers
    fun scan(pid: String, root: String, rebuild: Boolean = false): JsonNode = post("/projects/$pid/scan", mapOf("root" to root, "rebuild" to rebuild))

    // ---- bug hunt backlog (engine runtime/hunt.py) ------------------------------------------
    fun hunts(pid: String): JsonNode = get("/projects/$pid/hunts")
    fun hunt(pid: String, run: String): JsonNode = get("/projects/$pid/hunts/$run")
    fun closeHunt(pid: String, run: String, body: Map<String, Any?>): JsonNode = post("/projects/$pid/hunts/$run/close", body)

    // ---- explain a step (engine runtime/explain.py) -----------------------------------------
    fun explainStep(body: Map<String, Any?>): JsonNode = post("/steps/explain", body)
}
