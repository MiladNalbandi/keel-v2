package keel.api.inbox

import com.fasterxml.jackson.annotation.JsonInclude
import com.fasterxml.jackson.databind.JsonNode
import com.fasterxml.jackson.databind.ObjectMapper
import keel.api.common.ApiException
import keel.api.common.BadRequest
import keel.api.common.Conflict
import keel.api.common.Forbidden
import keel.api.common.NotFound
import keel.api.engine.EngineClient
import keel.api.flow.FlowService
import keel.api.projects.ProjectService
import org.slf4j.LoggerFactory
import org.springframework.beans.factory.ObjectProvider
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.stereotype.Service
import java.util.concurrent.ConcurrentHashMap

/** One thing that waits for a person, in any project (GET /api/inbox). */
data class InboxItem(
    val projectId: String,
    val projectName: String,
    val threadId: String,
    /** The flow's title (what the user asked for). */
    val flow: String,
    val workflowId: String?,
    val step: String?,
    /** gate | clarify | fix | budget | usage, or "dependency" for a new dependency's approval. */
    val kind: String,
    val title: String,
    /** The pause's text, cut to [DETAIL_MAX] characters; `more` says it was cut (the Flow page shows all of it). */
    val detail: String,
    val more: Boolean,
    val options: List<String>,
    val choices: List<String>? = null,
    /** 0.19.0 one entry per choice, in the order of [choices]: {name, label, description, why: required | optional | none,
     *  default} (the engine's runtime/choices.py); the button text and whether a reason is needed, without reading [detail]. */
    val choiceInfo: JsonNode? = null,
    /** 0.18.28 what a plain approve and a plain reject do here ({approve, reject}: {does, reason, choice?}). */
    val plain: JsonNode? = null,
    /** 0.18.28 the waiting step's own name ("verify the suite + commit"). */
    val stepName: String? = null,
    /** Questions to answer in a form (clarify's shape: {id, question, why, options, multiple?}); answers go back as payload.answers. */
    val questions: JsonNode? = null,
    val labels: JsonNode? = null,
    /** The question's id: send it back with an answer so a stale inbox cannot answer the next question. */
    val id: String? = null,
    val phase: String? = null,
    val ac: String? = null,
    val runMode: String? = null,
    /** Gates the run mode already approved in this flow ("auto-approved (mode …)" in the gate log), and the last one. */
    val autoApproved: Int = 0,
    val lastAuto: String? = null,
    /** When it started to wait (the last gate.waiting of the thread). */
    val since: String?,
    /** v0.5.0: a task item (kind task | jira-manual) instead of a flow's pause; answered with POST /api/inbox/tasks/{item_id}/act. */
    val task: InboxTask? = null,
    /** v0.6.x: a command that waits for the person's OK (kind permission: KeelBot's, or keel2 mcp's acting tool); answered
     *  with POST /api/approvals/{id}/decide (once | always | deny). */
    val permission: InboxPermission? = null,
    /** v0.16.0: what the api's own question carries for its card (a plugin install request: title, reason, trust,
     *  permissions, needed plugins); left out of the JSON when there is none. */
    @get:JsonInclude(JsonInclude.Include.NON_NULL)
    val payload: JsonNode? = null,
    /** #267 a question about the flow's connection: the one-time id of this visit (send it back as payload.wait), the
     *  choices only a person makes (switch, move), the API connections it offers ({name, label}), the bound session's
     *  id and the flow's connection in words. Left out when the question has none. */
    @get:JsonInclude(JsonInclude.Include.NON_NULL)
    val wait: String? = null,
    @get:JsonInclude(JsonInclude.Include.NON_NULL)
    val personChoices: List<String>? = null,
    @get:JsonInclude(JsonInclude.Include.NON_NULL)
    val targets: JsonNode? = null,
    @get:JsonInclude(JsonInclude.Include.NON_NULL)
    val session: String? = null,
    @get:JsonInclude(JsonInclude.Include.NON_NULL)
    val connection: String? = null,
)

data class InboxPermission(
    val id: String,
    val session: String,
    val command: String,
    val path: String?,
    /** #226 keel2 mcp's card: the MCP client(s) that asked (its clientInfo name), so the card names who wants it. */
    val clients: List<String> = emptyList(),
)

data class InboxTask(
    val id: String,
    val itemId: Long,
    val key: String?,
    val url: String?,
    val title: String,
    val status: String,
    val stage: String?,
    val prUrl: String?,
    val actions: List<InboxTaskAction>,
)

/** One button: confirm | send_back (a note is needed) | done. */
data class InboxTaskAction(val id: String, val label: String, val needsNote: Boolean = false)

data class InboxView(val items: List<InboxItem>, val count: Int, val kinds: List<String>, val projects: List<InboxProject>)
data class InboxProject(val id: String, val name: String, val count: Int)
data class InboxCount(val count: Int, val projects: Map<String, Int>)
data class InboxAct(val decision: String = "", val why: String? = null, val payload: Map<String, Any?>? = null, val id: String? = null)

/**
 * The inbox: every thread that waits for a person, across all projects, and the items of every [InboxSource] (approvals,
 * tasks, …). The api knows which threads wait (engine events keep `threads.status`); what each one asks comes from the
 * engine (GET /threads/{id}, cached for a few seconds), or from the last state the api saved when the engine is down.
 * Acting goes through FlowService.resume, the same path as the Flow page and MCP.
 */
@Service
class InboxService(
    private val jdbc: JdbcTemplate,
    private val engine: EngineClient,
    private val projects: ProjectService,
    private val flows: FlowService,
    private val mapper: ObjectMapper,
    found: ObjectProvider<InboxSource>,
    private val approvals: ObjectProvider<keel.api.approvals.ApprovalService>,
) {
    private val log = LoggerFactory.getLogger(javaClass)
    private data class Cached(val at: Long, val state: JsonNode)

    private val cache = ConcurrentHashMap<String, Cached>()

    /** Read on first use: a source may itself need a bean that needs this service. */
    private val sources by lazy { found.orderedStream().toList() }

    private data class Row(val tid: String, val pid: String, val title: String, val workflowId: String?, val stateJson: String?, val updatedAt: String?)

    private fun waitingRows(): List<Row> {
        val listed = projects.rows().associateBy { it.id }
        return jdbc.query(
            "SELECT id, project_id, title, workflow_id, state_json, updated_at FROM threads WHERE status = 'waiting' ORDER BY updated_at",
            { rs, _ -> Row(rs.getString(1), rs.getString(2), rs.getString(3) ?: "", rs.getString(4), rs.getString(5), rs.getString(6)) },
        ).filter { it.pid in listed }
    }

    /** Cheap: the database only (for a badge). */
    fun count(): InboxCount {
        val listed = projects.rows().map { it.id }
        val per = waitingRows().groupingBy { it.pid }.eachCount().toMutableMap()
        for (pid in listed) {
            val n = sources.sumOf { waitingOf(it, pid) }
            if (n > 0) per.merge(pid, n, Int::plus)
        }
        // v0.16.0 what belongs to no project (a plugin install request) counts in the total only
        val keelWide = sources.sumOf { runCatching { it.waitingKeelWide() }.getOrDefault(0) }
        return InboxCount(per.values.sum() + keelWide, per)
    }

    /** What waits in one project: its flows at a pause and every source's items (a project's waiting count). */
    fun waiting(pid: String): Int =
        (jdbc.queryForObject("SELECT COUNT(*) FROM threads WHERE project_id = ? AND status = 'waiting'", Int::class.java, pid) ?: 0) +
            sources.sumOf { waitingOf(it, pid) }

    /** A source that fails leaves its items out; the rest of the Inbox still shows. */
    private fun waitingOf(source: InboxSource, pid: String): Int = try {
        source.waiting(pid)
    } catch (e: Exception) {
        log.warn("inbox source {} could not count: {}", source.kind, e.message)
        0
    }

    private fun itemsOf(source: InboxSource): List<InboxItem> = try {
        source.items(null)
    } catch (e: Exception) {
        log.warn("inbox source {} could not list: {}", source.kind, e.message)
        emptyList()
    }

    fun list(project: String? = null, kind: String? = null): InboxView {
        val names = projects.rows().associate { it.id to it.name }
        // an item of no project (keel-wide: a plugin install request) shows too, under keel's name
        val fromSources = sources.flatMap { itemsOf(it) }.filter { it.projectId in names || it.projectId.isBlank() }
            .map { it.copy(projectName = names[it.projectId] ?: KEEL_WIDE) }
        val all = (waitingRows().mapNotNull { item(it, names[it.pid] ?: it.pid) } + fromSources).sortedBy { it.since ?: "" }
        val items = all.filter { (project.isNullOrBlank() || it.projectId == project) && (kind.isNullOrBlank() || it.kind == kind) }
        val perProject = all.filter { it.projectId.isNotBlank() }.groupingBy { it.projectId }.eachCount()
        return InboxView(items, all.size, all.map { it.kind }.distinct().sorted(),
            perProject.map { (id, n) -> InboxProject(id, names[id] ?: id, n) }.sortedBy { it.name.lowercase() })
    }

    /**
     * Answers one inbox item the way the Flow page does; refuses when the thread now waits for something else.
     * [mayDecide]: the caller may answer an approval the api asked itself (a person, keel itself or the MCP admin level),
     * and a gate only a person answers. [by]: who answers, when a part of the api does it for someone (never from a body).
     */
    fun act(tid: String, body: InboxAct, mayDecide: Boolean = true, by: String? = null, person: Boolean = false): JsonNode {
        if (body.decision !in setOf("approve", "reject")) throw BadRequest("decision must be approve or reject")
        if (jdbc.query("SELECT 1 FROM threads WHERE id = ?", { _, _ -> 1 }, tid).firstOrNull() == null) {
            // P4 an approval keel or a part asked itself (keel Product's send to Jira) is no flow: approve or deny it
            val svc = approvals.ifAvailable
            val a = svc?.find(tid)
            if (svc != null && a != null && !svc.engineOwned(a)) {
                if (!mayDecide) throw Forbidden("This needs the MCP admin level, or you in keel's Inbox",
                    "An approval keel asked itself (${a.kind}) is the person's to answer: open keel's Inbox.")
                svc.decide(tid, if (body.decision == "approve") "approve" else "deny", body.why.orEmpty())
                return mapper.valueToTree(mapOf("id" to tid, "status" to "decided"))
            }
            throw NotFound("No flow $tid")
        }
        val now = runCatching { engine.thread(tid) }.getOrNull()
        if (now != null) {
            val waiting = now.get("waiting")
            if (now.get("status")?.asText() != "waiting" || waiting == null || waiting.isNull) {
                flows.save(tid, now)
                cache.remove(tid)
                throw Conflict("This flow is not waiting for you any more", "Reload the inbox: someone answered it, or it moved on.")
            }
            val id = waiting.get("id")?.asText()
            if (!body.id.isNullOrBlank() && id != null && id != body.id) {
                cache.remove(tid)
                throw Conflict("This flow now asks something else", "Reload the inbox and read the new question first.")
            }
        }
        cache.remove(tid)
        if (!mayDecide) flows.requirePerson(tid)
        return flows.resume(tid, body.decision, body.why, body.payload, by, person).also { cache.remove(tid) }
    }

    private fun stateOf(row: Row): JsonNode? {
        val hit = cache[row.tid]
        if (hit != null && System.currentTimeMillis() - hit.at < TTL_MS) return hit.state
        val state = try {
            engine.thread(row.tid).also { flows.save(row.tid, it) }
        } catch (e: ApiException) {
            // The engine is down or forgot the thread: the last state the api saw still says what it asked.
            row.stateJson?.let { runCatching { mapper.readTree(it) }.getOrNull() }
        } ?: return null
        cache[row.tid] = Cached(System.currentTimeMillis(), state)
        return state
    }

    private fun item(row: Row, projectName: String): InboxItem? {
        val state = stateOf(row) ?: return null
        val w = state.get("waiting")
        if (state.get("status")?.asText() != "waiting" || w == null || w.isNull) return null
        val title = w.get("title")?.asText().orEmpty()
        val rawKind = w.get("kind")?.asText() ?: "gate"
        val kind = if (rawKind == "fix" && title.startsWith("Approve new dependency")) "dependency" else rawKind
        val detail = w.get("detail")?.asText().orEmpty()
        val auto = state.get("gate_log")?.takeIf { it.isArray }?.map { it.asText() }.orEmpty().filter { "auto-approved (mode " in it }
        val since = jdbc.queryForObject("SELECT MAX(at) FROM events WHERE thread_id = ? AND type = 'gate.waiting'", String::class.java, row.tid)
            ?: row.updatedAt
        return InboxItem(
            projectId = row.pid, projectName = projectName, threadId = row.tid,
            flow = row.title.ifBlank { state.get("title")?.asText().orEmpty() },
            workflowId = row.workflowId ?: state.get("workflow_id")?.asText(),
            step = w.get("step")?.asText(), kind = kind, title = title,
            detail = if (detail.length > DETAIL_MAX) detail.take(DETAIL_MAX).trimEnd() + "…" else detail, more = detail.length > DETAIL_MAX,
            options = w.get("options")?.takeIf { it.isArray }?.map { it.asText() } ?: listOf("approve", "reject"),
            choices = w.get("choices")?.takeIf { it.isArray }?.map { it.asText() },
            choiceInfo = w.get("choice_info")?.takeIf { it.isArray && it.size() > 0 },
            plain = w.get("plain")?.takeIf { it.isObject }, stepName = w.get("name")?.asText(),
            questions = w.get("questions")?.takeIf { it.isArray && it.size() > 0 },
            labels = w.get("labels")?.takeIf { it.isObject },
            id = w.get("id")?.asText(),
            phase = state.get("phase")?.asText(), ac = state.get("ac")?.takeIf { !it.isNull }?.asText(),
            runMode = state.get("run_mode")?.asText(), autoApproved = auto.size, lastAuto = auto.lastOrNull(), since = since,
            wait = w.get("wait")?.takeIf { it.isTextual }?.asText(),
            personChoices = w.get("person_choices")?.takeIf { it.isArray && it.size() > 0 }?.map { it.asText() },
            targets = w.get("targets")?.takeIf { it.isArray },
            session = w.get("session")?.takeIf { it.isTextual }?.asText(),
            connection = (w.get("connection") ?: state.get("connection")?.get("label"))?.takeIf { it.isTextual }?.asText(),
        )
    }

    companion object {
        const val DETAIL_MAX = 700
        const val TTL_MS = 3_000L
        /** The project name of an item that belongs to no project. */
        const val KEEL_WIDE = "keel"
    }
}
