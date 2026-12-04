package keel.api.projects

import com.fasterxml.jackson.databind.JsonNode
import com.fasterxml.jackson.databind.ObjectMapper
import keel.api.common.BadRequest
import keel.api.common.NotFound
import keel.api.common.Proc
import keel.api.common.Slug
import keel.api.common.Time
import keel.api.engine.EngineClient
import keel.api.inbox.InboxService
import keel.api.knowledge.Layout
import org.slf4j.LoggerFactory
import org.springframework.beans.factory.ObjectProvider
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.stereotype.Service
import java.nio.file.Files
import java.nio.file.Path
import java.nio.file.Paths
import java.util.concurrent.Executors

data class ProjectRow(val id: String, val name: String, val root: String)

/** v0.15.7 a folder the bulk add did not add, and why. */
data class Skipped(val root: String, val why: String)

data class Project(
    val id: String,
    val name: String,
    val root: String,
    val branch: String?,
    val flow: String?,
    val phase: String,
    val acs: List<Int>,
    val waiting: Int,
    val running: Int,
    /** v0.7.x: flows that run or wait, in the project folder and in worktrees */
    val flows: Int = 0,
    /** keel 0.18.55 keel knows this project: it has a .keel/config.yml (the init flow writes it) */
    val configured: Boolean = false,
    /** 0.22.0 the folder on the person's computer ([root] is where keel sees it); null when keel does not know it */
    val host: String? = null,
    /** #246 where keel keeps this project's files: legacy (its own .keel/), store (keel's storage) or export */
    val storage: String = ProjectService.LEGACY,
    /** #246 store: the project's folder in keel's storage ($KEEL_DATA/projects/<id>); null otherwise */
    val store: String? = null,
)

/**
 * keel 0.18.57 where the main project folder is on the person's computer ([host], KEEL_HOST_WORKSPACE from keel2) and
 * where this keel sees it ([container], KEEL_WORKSPACE): the plain start mounts it at /workspace, --docker at its own
 * path, native runs on it. A project is one folder on the person's computer, whichever way keel sees it.
 */
data class HostMount(val container: String, val host: String) {
    private val c = container.trim().trimEnd('/')
    private val h = host.trim().trimEnd('/')

    /** Whether keel knows where its folder is on the person's computer; unknown, a path says nothing about the folder. */
    val known: Boolean get() = c.isNotEmpty() && h.isNotEmpty()

    /** The folder's path on the person's computer (a folder outside the main one is mounted at its own path). */
    fun hostOf(root: String): String = when {
        c.isEmpty() || h.isEmpty() -> root
        root == c -> h
        root.startsWith("$c/") -> h + root.removePrefix(c)
        else -> root
    }

    /**
     * A project saved before keel knew host paths (0.18.56 and older): a repo in /workspace/<repo> is taken to be the
     * same repo in the main folder now (as the engine's relocate does for flows). /workspace itself is not guessed:
     * the main project is known by its name there (ProjectService.registerWorkspace).
     */
    fun legacyHostOf(root: String): String = when {
        h.isEmpty() -> root
        root.startsWith("$LEGACY_MOUNT/") -> h + root.removePrefix(LEGACY_MOUNT)
        else -> root
    }

    companion object {
        const val LEGACY_MOUNT = "/workspace"
    }
}

@Service
class ProjectService(
    private val jdbc: JdbcTemplate,
    private val mapper: ObjectMapper,
    private val engine: EngineClient,
    /** The Inbox needs the project list, so it is looked up when a count is asked for. */
    private val inbox: ObjectProvider<InboxService>,
    private val props: keel.api.common.KeelProperties,
    private val kv: keel.api.common.KvStore,
) {
    companion object {
        const val LEGACY = "legacy"
        const val STORE = "store"
        const val EXPORT = "export"
        val STORAGE_MODES = setOf(LEGACY, STORE, EXPORT)

        /** #246 the modes with a store and keel's own worktrees folder (engine projects.stored). */
        fun stored(storage: String?) = storage == STORE || storage == EXPORT
    }

    init {
        installStoreLookup()
    }

    /** #246 every Layout.keelFile(root, …) asks this service: the store of the project whose folder holds `root`. */
    fun installStoreLookup() {
        Layout.storeLookup = { root -> storeOfRoot(root) }
        Layout.exportLookup = { root -> exportRootOf(root) }
    }

    /**
     * #246 the store of the project whose folder is [root] or holds it: the nearest such project of any mode (as the
     * engine's projects.of), and its store only when that project is `store`; null otherwise. A database error is not
     * read as "legacy" (that would put a store project's files into its folder): it fails the call.
     */
    fun storeOfRoot(root: Path): Path? {
        val hit = nearest(root) ?: return null
        return storeOf(hit.first, hit.third ?: LEGACY)
    }

    /** #246 phase 4d the folder of the export project whose folder is [root] or holds it; null for any other mode. */
    fun exportRootOf(root: Path): Path? = nearest(root)?.takeIf { it.third == EXPORT }?.second

    private fun nearest(root: Path): Triple<String, Path, String?>? {
        val p = root.toAbsolutePath().normalize()
        val rows = jdbc.query("SELECT id, root, storage FROM projects") { rs, _ ->
            Triple(rs.getString(1), Paths.get(rs.getString(2)).toAbsolutePath().normalize(), rs.getString(3)?.trim())
        }
        return rows.filter { p.startsWith(it.second) }.maxByOrNull { it.second.nameCount }
    }

    private val log = LoggerFactory.getLogger(javaClass)

    /** 0.18.57 how this keel sees the main project folder (tests set another one). */
    var mount = HostMount(
        props.workspace.takeIf { it.isNotBlank() }?.let { Paths.get(it).toAbsolutePath().normalize().toString() } ?: "",
        props.hostWorkspace,
    )

    private fun hostKey(id: String) = "project.host.$id"

    /** Saves where the project's folder is on the person's computer, so another mount finds it again. */
    private fun rememberHost(row: ProjectRow): ProjectRow {
        if (mount.known && !row.root.contains(PARKED)) runCatching { kv.put(hostKey(row.id), mount.hostOf(row.root)) }
        return row
    }

    /**
     * 0.18.57 the project whose folder on the person's computer is the one at [root], seen through another mount
     * before (/workspace/shop then, ~/Projects/shop now, or back): it moves to [root] with its id, history, Jira
     * connection and caps, instead of a new "<name>-2". Only a project keel cannot reach where it was saved.
     */
    private fun movedHere(root: String): ProjectRow? {
        if (!mount.known) return null
        val host = mount.hostOf(root)
        val rows = jdbc.query("SELECT id, name, root FROM projects WHERE root <> ?", { rs, _ -> ProjectRow(rs.getString(1), rs.getString(2), rs.getString(3)) }, root)
        fun gone(r: ProjectRow) = !Files.exists(Paths.get(r.root.substringBefore(PARKED)).resolve(".git"))
        val known = rows.associateWith { r -> runCatching { kv.get<String>(hostKey(r.id)) }.getOrNull() }
        val row = rows.firstOrNull { r -> known[r] == host && gone(r) }
            ?: rows.firstOrNull { r -> known[r] == null && !r.root.contains(PARKED) && mount.legacyHostOf(r.root) == host && gone(r) }
            ?: return null
        jdbc.update("UPDATE projects SET root = ?, hidden = 0 WHERE id = ?", root, row.id)
        log.info("project {} is at {} now (it was {})", row.id, root, row.root)
        return rememberHost(row.copy(root = root))
    }

    private val scans = Executors.newSingleThreadExecutor { r -> Thread(r, "project-scan").apply { isDaemon = true } }

    /**
     * Asks the engine to scan the project (stack, code graph index, map). Fire and forget: the engine answers at once
     * and reports progress as index.* events. At startup the engine may not be up yet, so this retries for a minute.
     */
    fun triggerScan(row: ProjectRow, rebuild: Boolean = false) {
        scans.execute {
            for (attempt in 1..30) {
                try {
                    engine.scan(row.id, row.root, rebuild)
                    return@execute
                } catch (e: keel.api.engine.EngineDown) {
                    Thread.sleep(2000)
                } catch (e: Exception) {
                    log.info("scan of {} not started: {}", row.id, e.message)
                    return@execute
                }
            }
            log.info("scan of {} not started: the engine did not answer", row.id)
        }
    }

    /**
     * Projects that are reachable now. A parked workspace project, or one whose folder is not mounted in this
     * container (keel was started for another project, or with/without --docker), is kept with its history but not
     * listed; it comes back when its folder is mounted again.
     */
    fun rows(): List<ProjectRow> =
        jdbc.query("SELECT id, name, root FROM projects WHERE root NOT LIKE '%$PARKED%' AND hidden = 0 ORDER BY name") { rs, _ -> ProjectRow(rs.getString(1), rs.getString(2), rs.getString(3)) }
            .filter { java.nio.file.Files.isDirectory(Paths.get(it.root)) }

    /**
     * The mounted folder (/workspace) is the same path for every project the launcher starts, so it is known by
     * its name: another name there parks the old project (history kept, not listed) and the same name re-attaches it.
     */
    fun registerWorkspace(rootText: String, name: String, scan: Boolean = true): ProjectRow {
        val root = Paths.get(rootText).toAbsolutePath().normalize().toString()
        val id = keel.api.common.Slug.of(name)
        val here = jdbc.query("SELECT id, name, root FROM projects WHERE root = ?", { rs, _ -> ProjectRow(rs.getString(1), rs.getString(2), rs.getString(3)) }, root).firstOrNull()
        if (here != null && (here.id == id || mount.known && mount.hostOf(root) == runCatching { kv.get<String>(hostKey(here.id)) }.getOrNull())) return rememberHost(here)
        if (here != null) jdbc.update("UPDATE projects SET root = ? WHERE id = ?", "$root$PARKED${here.id}", here.id)
        // 0.18.57 the same folder on the person's computer, seen through another mount before (plain <-> --docker)
        movedHere(root)?.let { moved -> return moved.also { if (scan) triggerScan(it) } }
        val parked = find(id)
        if (parked != null) {
            jdbc.update("UPDATE projects SET root = ?, name = ? WHERE id = ?", root, name, id)
            return rememberHost(ProjectRow(id, name, root)).also { if (scan) triggerScan(it) }
        }
        return register(root, name, scan)
    }

    fun find(pid: String): ProjectRow? =
        jdbc.query("SELECT id, name, root FROM projects WHERE id = ?", { rs, _ -> ProjectRow(rs.getString(1), rs.getString(2), rs.getString(3)) }, pid).firstOrNull()

    fun require(pid: String): ProjectRow =
        find(pid) ?: throw NotFound("No project called \"$pid\"", "GET /api/projects lists the projects keel knows.")

    fun root(pid: String): Path = Paths.get(require(pid).root)

    /** v0.15.7 every project's folder (not a parked one) → its id, to mark the repos that are projects already. */
    fun idsByRoot(): Map<String, String> =
        jdbc.query("SELECT id, root FROM projects WHERE root NOT LIKE '%$PARKED%'") { rs, _ -> rs.getString(2) to rs.getString(1) }.toMap()

    /**
     * v0.15.7 registers many folders at once, each like [register] (the same checks). A folder that is a project
     * already, or that [register] refuses, is skipped with the reason; the rest are added and scanned.
     */
    fun registerMany(roots: List<String>, names: Map<String, String> = emptyMap()): Pair<List<ProjectRow>, List<Skipped>> {
        val added = mutableListOf<ProjectRow>()
        val skipped = mutableListOf<Skipped>()
        val ids = idsByRoot()
        for (text in roots.map { it.trim() }.distinct()) {
            val norm = text.takeIf { it.isNotEmpty() }?.let { Paths.get(it).toAbsolutePath().normalize().toString() }
            val already = norm?.let { ids[it] } ?: added.firstOrNull { it.root == norm }?.id
            if (already != null) {
                skipped += Skipped(text, "already a project ($already)")
                continue
            }
            try {
                added += register(text, names[text])
            } catch (e: keel.api.common.ApiException) {
                skipped += Skipped(text, e.message)
            }
        }
        return added to skipped
    }

    /** Registers a folder (a new one is scanned). Same root again returns the existing project. */
    fun register(rootText: String, name: String? = null, scan: Boolean = true): ProjectRow {
        if (rootText.isBlank()) throw BadRequest("root is empty", "Send the absolute path of the repo inside the container.")
        val root = Paths.get(rootText).toAbsolutePath().normalize()
        if (!Files.isDirectory(root)) throw BadRequest(notMounted(root.toString()))
        val existing = jdbc.query("SELECT id, name, root FROM projects WHERE root = ?", { rs, _ -> ProjectRow(rs.getString(1), rs.getString(2), rs.getString(3)) }, root.toString()).firstOrNull()
        if (existing != null) {
            // v0.16.0 a removed project (hidden) comes back with its history when its folder is added again
            jdbc.update("UPDATE projects SET hidden = 0 WHERE id = ? AND hidden = 1", existing.id)
            return rememberHost(existing)
        }
        // 0.18.57 the same folder on the person's computer, seen through another mount before (plain <-> --docker)
        movedHere(root.toString())?.let { moved -> return moved.also { if (scan) triggerScan(it) } }
        val base = Slug.of(name?.takeIf { it.isNotBlank() } ?: root.fileName?.toString() ?: "project")
        var id = base
        var n = 2
        while (find(id) != null) id = "$base-${n++}"
        val display = name?.takeIf { it.isNotBlank() } ?: root.fileName?.toString() ?: id
        jdbc.update("INSERT INTO projects(id, name, root, created_at, storage) VALUES (?, ?, ?, ?, ?)", id, display, root.toString(),
            Time.now(), firstStorage(root))
        return rememberHost(ProjectRow(id, display, root.toString())).also { if (scan) triggerScan(it) }
    }

    /** v0.8.0: a quality run's eval project: it runs flows like any project, but no list, Inbox or notification shows it. */
    fun registerHidden(root: Path, name: String): ProjectRow {
        val base = Slug.of(name)
        var id = base
        var n = 2
        while (find(id) != null) id = "$base-${n++}"
        jdbc.update("INSERT INTO projects(id, name, root, created_at, hidden, storage) VALUES (?, ?, ?, ?, 1, ?)", id, name,
            root.toAbsolutePath().normalize().toString(), Time.now(), firstStorage(root))   // #246 its mode, as register's
        return ProjectRow(id, name, root.toAbsolutePath().normalize().toString())
    }

    /** v0.16.0 off the list, history kept (DELETE /api/projects/{pid}). Not while a flow runs or waits there. */
    fun remove(pid: String) {
        require(pid)
        val busy = jdbc.queryForObject("SELECT COUNT(*) FROM threads WHERE project_id = ? AND status IN ('running','waiting')", Int::class.java, pid) ?: 0
        if (busy > 0) throw keel.api.common.Conflict("A flow runs or waits on $pid", "Stop it first, or let it finish.")
        jdbc.update("UPDATE projects SET hidden = 1 WHERE id = ?", pid)
    }

    fun hidden(pid: String): Boolean =
        (jdbc.queryForObject("SELECT COALESCE(MAX(hidden), 0) FROM projects WHERE id = ?", Int::class.java, pid) ?: 0) == 1

    /** The phase of the project's running or waiting flow; "none" when no flow is active. */
    fun activePhase(pid: String): String = jdbc.query(
        "SELECT phase FROM threads WHERE project_id = ? AND worktree IS NULL AND status IN ('running','waiting') ORDER BY updated_at DESC LIMIT 1",
        { rs, _ -> rs.getString(1) }, pid,
    ).firstOrNull()?.takeIf { it.isNotBlank() } ?: "none"

    fun branch(root: Path): String? {
        val r = Proc.run(listOf("git", "rev-parse", "--abbrev-ref", "HEAD"), root, 5)
        if (r.ok) return r.out.trim().ifBlank { null }
        // A repo with no commits yet has no HEAD to parse, but it has a branch name.
        val s = Proc.run(listOf("git", "symbolic-ref", "--short", "HEAD"), root, 5)
        return if (s.ok) s.out.trim().ifBlank { null } else null
    }

    fun view(row: ProjectRow): Project {
        val root = Paths.get(row.root)
        val thread = jdbc.query(
            "SELECT workflow_id, status, phase, state_json FROM threads WHERE project_id = ? AND worktree IS NULL ORDER BY CASE WHEN status IN ('running','waiting') THEN 0 ELSE 1 END, updated_at DESC LIMIT 1",
            { rs, _ -> listOf(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4)) }, row.id,
        ).firstOrNull()
        val active = thread != null && thread[1] in setOf("running", "waiting")
        val threadState = thread?.get(3)?.let { runCatching { mapper.readTree(it) }.getOrNull() }

        // Only a running or waiting flow gives the project a flow, a phase and AC counts.
        val flow = if (active) thread!![0] else null
        val phase = (if (active) thread!![2] else null) ?: "none"
        val acs = acCounts(if (active) threadState else null)
        // what waits for a person: the Inbox's count (flows at a pause, and every Inbox source: approvals, task items, ...)
        val waiting = inbox.getObject().waiting(row.id)
        val running = jdbc.queryForObject("SELECT COUNT(*) FROM agent_calls WHERE project_id = ? AND status = 'running'", Int::class.java, row.id) ?: 0
        val flows = jdbc.queryForObject("SELECT COUNT(*) FROM threads WHERE project_id = ? AND status IN ('running','waiting')", Int::class.java, row.id) ?: 0
        val host = if (mount.known) mount.hostOf(row.root) else runCatching { kv.get<String>(hostKey(row.id)) }.getOrNull()
        val storage = storageOf(row.id)
        return Project(row.id, row.name, row.root, branch(root), flow, phase, acs, waiting, running, flows, configured(root), host,
            storage, storeOf(row.id, storage)?.toString())
    }

    /**
     * #246 the storage mode a project gets once, when keel first sees it (never guessed again): legacy when the folder
     * has keel's files already (a .keel folder or link, or keel files in docs/: the repo layout), else the default for
     * new projects (KEEL_STORAGE_DEFAULT: store since phase 4e).
     */
    fun firstStorage(root: Path): String {
        val keel = root.resolve(".keel")
        if (Files.exists(keel, java.nio.file.LinkOption.NOFOLLOW_LINKS)) return LEGACY
        if (runCatching { Layout.resolve(root).name == "repo" }.getOrDefault(true)) return LEGACY
        return props.storageDefault.trim().takeIf { it in STORAGE_MODES && it != EXPORT } ?: LEGACY
    }

    /** #246 at start: the mode of every project known before (storage NULL), once. */
    @org.springframework.context.event.EventListener(org.springframework.boot.context.event.ApplicationReadyEvent::class)
    fun fillStorageAtStart() {
        if (props.storageDefault.trim() !in setOf(LEGACY, STORE)) {
            log.warn("KEEL_STORAGE_DEFAULT is \"{}\": not legacy or store, so new projects get legacy", props.storageDefault)
        }
        runCatching { fillStorage() }
            .onSuccess { if (it > 0) log.info("storage mode set for {} project(s) known before #246", it) }
            .onFailure { log.warn("could not set the storage mode of older projects: {}", it.message) }
    }

    /** #246 projects known before this version (storage NULL) get their mode once, by the same rule. */
    fun fillStorage(): Int {
        val rows = jdbc.query("SELECT id, root FROM projects WHERE storage IS NULL") { rs, _ -> rs.getString(1) to rs.getString(2) }
        var n = 0
        for ((pid, rootText) in rows) {
            val root = runCatching { Paths.get(rootText) }.getOrNull() ?: continue
            if (!Files.isDirectory(root)) continue                // parked or not mounted: decided when it is back
            n += jdbc.update("UPDATE projects SET storage = ? WHERE id = ? AND storage IS NULL", firstStorage(root), pid)
        }
        return n
    }

    /** #246 the project's storage mode as stored (a row that names none, or an unknown one, is legacy). */
    fun storageOf(pid: String): String {
        val row = jdbc.query("SELECT storage, root FROM projects WHERE id = ?", { rs, _ -> rs.getString(1) to rs.getString(2) }, pid)
            .firstOrNull() ?: return LEGACY
        row.first?.trim()?.takeIf { it in STORAGE_MODES }?.let { return it }
        // a project that was parked or not mounted at start (storage NULL) gets its mode once its folder is back
        val root = runCatching { Paths.get(row.second) }.getOrNull()
        if (row.first == null && root != null && Files.isDirectory(root)) {
            jdbc.update("UPDATE projects SET storage = ? WHERE id = ? AND storage IS NULL", firstStorage(root), pid)
            return jdbc.query("SELECT storage FROM projects WHERE id = ?", { rs, _ -> rs.getString(1) }, pid).firstOrNull()
                ?.trim()?.takeIf { it in STORAGE_MODES } ?: LEGACY
        }
        return LEGACY
    }

    /**
     * #246 where keel puts the flow worktrees of project [pid] (engine tools/worktrees.py base): <root>/.keel/worktrees
     * for legacy and export, keel's own folder for a store project (KEEL_WORKTREES, else `worktrees` next to the data
     * folder; keel2 sets it to a path on the person's computer), <home>/<id>.
     */
    fun worktreesBase(pid: String, root: Path): Path =
        if (stored(storageOf(pid))) worktreesHome().resolve(pid) else root.resolve(".keel/worktrees")

    /** #246 keel's worktrees folder for store projects (engine projects.worktrees_home). */
    fun worktreesHome(): Path =
        System.getenv("KEEL_WORKTREES")?.trim()?.takeIf { it.isNotEmpty() }?.let { Paths.get(it) }
            ?: (runCatching { props.dataDir.toRealPath() }.getOrNull() ?: props.dataDir.toAbsolutePath().normalize()).parent.resolve("worktrees")

    /** #246 store and export: $KEEL_DATA/projects/<id> (not created here); null for legacy. */
    fun storeOf(pid: String, storage: String = storageOf(pid)): Path? =
        if (stored(storage)) props.dataDir.resolve("projects").resolve(pid) else null

    /**
     * #246 sets a project's storage mode (only the migration and the export switch do: it is never guessed) and tells
     * the engine, which drops its cached answer (POST /projects/storage-changed; its cache lives 30 s if this is lost).
     */
    fun setStorage(pid: String, storage: String) {
        require(pid)
        if (storage !in STORAGE_MODES) throw BadRequest("No storage mode called \"$storage\"", "Use one of ${STORAGE_MODES.joinToString()}.")
        jdbc.update("UPDATE projects SET storage = ? WHERE id = ?", storage, pid)
        runCatching { engine.post("/projects/storage-changed", mapOf("id" to pid)) }
            .onFailure { log.info("engine not told about the storage of {}: {}", pid, it.message) }
    }

    /** keel 0.18.55 the same test as the engine's (rules/__init__.py `configured`): the project has a .keel/config.yml. */
    fun configured(root: Path): Boolean = Files.isRegularFile(Layout.keelFile(root, ".keel/config.yml"))

    private fun acCounts(thread: JsonNode?): List<Int> {
        val list = thread?.get("acs")
        if (list != null && list.isArray && list.size() > 0) {
            return listOf(list.count { it.get("status")?.asText() == "done" }, list.size())
        }
        return listOf(0, 0)
    }
}

/** v0.15.8 a folder keel cannot see (not mounted): what the person does about it, in one sentence. */
fun notMounted(path: String) = "keel can't see $path. Run `keel2 add $path` in a terminal first, then add it here."

/** Marker appended to a parked workspace project's root. */
const val PARKED = "#parked:"
