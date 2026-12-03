package keel.api.projects

import keel.api.approvals.Approval
import keel.api.approvals.ApprovalHandler
import keel.api.approvals.ApprovalService
import keel.api.common.Conflict
import keel.api.common.KvStore
import keel.api.common.Time
import keel.api.knowledge.Layout
import org.slf4j.LoggerFactory
import org.springframework.beans.factory.ObjectProvider
import org.springframework.boot.context.event.ApplicationReadyEvent
import org.springframework.context.event.EventListener
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.stereotype.Component
import java.nio.file.Files
import java.nio.file.LinkOption
import java.nio.file.Path
import java.nio.file.StandardCopyOption
import java.nio.file.attribute.PosixFilePermissions
import java.util.concurrent.ConcurrentHashMap

/**
 * #246 phase 4c: keel offers once to move a legacy project's `.keel` files into keel's own storage (an Inbox question,
 * kind [MOVE]). "deny" is remembered; "move" copies them (the old `.keel` stays) and asks a second question, kind
 * [StorageCleanup.KIND], before anything is deleted. Never while a flow of the project runs or waits.
 */
@Component
class StorageMove(
    private val projects: ProjectService,
    private val approvals: ObjectProvider<ApprovalService>,
    private val jdbc: JdbcTemplate,
    private val kv: KvStore,
) : ApprovalHandler {
    override val kind = MOVE
    override val decisions = listOf("move", "deny")

    /** At start (after the storage modes are set): one question for every project that can move and was not asked. */
    @EventListener(ApplicationReadyEvent::class)
    fun offerAtStart() {
        runCatching { projects.fillStorage(); offerAll() }
            .onFailure { log.warn("could not offer to move keel's files out of the projects: {}", it.message) }
    }

    fun offerAll(): Int = projects.rows().count { offer(it.id) != null }

    /** The move question for [pid], or null: not a legacy project with its own `.keel`, said no before, or asked already. */
    fun offer(pid: String): Approval? {
        val row = projects.find(pid) ?: return null
        if (!movable(pid)) return null
        if (kv.getRaw(DECLINED + pid) != null) return null
        val svc = approvals.getObject()
        if (svc.list(ApprovalService.WAITING, pid).any { it.kind == MOVE || it.kind == StorageCleanup.KIND }) return null
        return svc.create(MOVE, pid, "Move keel's files out of ${row.name}?",
            "keel can keep this project's files (config, rules, specs, knowledge, flow state) in its own storage instead " +
                "of the project's .keel folder, so keel changes nothing in the project. keel copies them and keeps the " +
                "old .keel until you say it may be deleted (a second question). \"deny\" keeps .keel as it is; keel " +
                "does not ask again.",
            mapOf("root" to row.root))
    }

    /** A legacy project whose keel files are in its own `.keel` (folder or link), not committed in docs/ (repo layout). */
    fun movable(pid: String): Boolean {
        if (projects.storageOf(pid) != ProjectService.LEGACY) return false
        val root = runCatching { projects.root(pid) }.getOrNull() ?: return false
        if (!Files.exists(root.resolve(".keel"), LinkOption.NOFOLLOW_LINKS)) return false
        return runCatching { Layout.resolve(root).name != "repo" }.getOrDefault(false)
    }

    override fun decided(approval: Approval, decision: String, why: String) {
        val pid = approval.projectId
        if (decision == "deny") {
            kv.put(DECLINED + pid, Time.now())
            return
        }
        move(pid)
    }

    /** Copies `.keel/…` into the store (docs/ and private/), sets the mode to store and asks before deleting the old one. */
    fun move(pid: String): Path {
        if (!movable(pid)) throw Conflict("This project's keel files cannot be moved (they are not in its own .keel any more).")
        val root = projects.root(pid)
        val store = projects.storeOf(pid, ProjectService.STORE)!!
        // first mark it (no flow starts from now on), then check that none runs or waits: no gap in between
        if (!moving.add(pid)) throw Conflict("keel is moving this project's files already.")
        try {
            refuseWhileFlowsRun(jdbc, pid, "move keel's files")
            val keel = root.resolve(".keel")
            val src = if (Files.isSymbolicLink(keel)) keel.toRealPath() else keel
            makeStore(store)
            Files.walk(src).use { all ->
                all.filter { Files.isRegularFile(it, LinkOption.NOFOLLOW_LINKS) }.forEach { f ->
                    val rel = src.relativize(f).joinToString("/")
                    if (rel == "worktrees" || rel.startsWith("worktrees/")) return@forEach      // flow worktrees are no keel files
                    val target = Layout.keelFile(root, ".keel/$rel", store)
                    Files.createDirectories(target.parent)
                    Files.copy(f, target, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.COPY_ATTRIBUTES)
                }
            }
            projects.setStorage(pid, ProjectService.STORE)
        } finally {
            moving.remove(pid)
        }
        val row = projects.require(pid)
        approvals.getObject().create(StorageCleanup.KIND, pid, "Delete the old .keel folder of ${row.name}?",
            "keel copied this project's files into its own storage and uses them from there now. The old .keel is " +
                "still in the project. \"delete\" removes it (for a .keel link only the link, never what it points to; " +
                "not while old flow worktrees are still in .keel/worktrees), " +
                "keel's code graph index (.codegraph) and the lines keel added to .git/info/exclude. \"deny\" keeps them.",
            mapOf("root" to row.root))
        log.info("moved keel's files of {} into {}", pid, store)
        return store
    }

    /** The store's folders with their modes (engine projects.ensure_store; docker/keel-start lock_data). */
    private fun makeStore(store: Path) {
        for ((dir, mode) in listOf(store to "rwx--x---", store.resolve("docs") to "rwxrwx---", store.resolve("private") to "rwx------")) {
            Files.createDirectories(dir)
            runCatching { Files.setPosixFilePermissions(dir, PosixFilePermissions.fromString(mode)) }
        }
    }

    companion object {
        const val MOVE = "storage-move"
        const val DECLINED = "storage-move-declined:"
        private val log = LoggerFactory.getLogger(StorageMove::class.java)

        /** Projects whose files are being copied now: a flow does not start there meanwhile (FlowService). */
        val moving: MutableSet<String> = ConcurrentHashMap.newKeySet()

        fun refuseWhileFlowsRun(jdbc: JdbcTemplate, pid: String, what: String) {
            val n = jdbc.queryForObject(
                "SELECT COUNT(*) FROM threads WHERE project_id = ? AND status IN ('running','waiting')", Int::class.java, pid) ?: 0
            if (n > 0) throw Conflict("keel cannot $what while a flow of this project runs or waits.",
                "Finish or stop the flow, then answer again from the Inbox.")
        }
    }
}

/** #246 phase 4c: the second question: delete the old `.keel` (only the link of an external one) after the move. */
@Component
class StorageCleanup(
    private val projects: ProjectService,
    private val jdbc: JdbcTemplate,
) : ApprovalHandler {
    override val kind = KIND
    override val decisions = listOf("delete", "deny")

    override fun decided(approval: Approval, decision: String, why: String) {
        if (decision == "deny") return
        cleanup(approval.projectId)
    }

    fun cleanup(pid: String) {
        if (projects.storageOf(pid) != ProjectService.STORE) {
            throw Conflict("This project does not keep its files in keel's storage, so its .keel is still in use.")
        }
        val root = projects.root(pid)
        val keel = root.resolve(".keel")
        if (!StorageMove.moving.add(pid)) throw Conflict("keel is changing this project's files already.")
        try {
            StorageMove.refuseWhileFlowsRun(jdbc, pid, "delete the old .keel")
            if (!Files.isSymbolicLink(keel) && hasWorktrees(keel.resolve("worktrees"))) {
                throw Conflict("Old flow worktrees are still in .keel/worktrees, maybe with work that is not committed.",
                    "Finish or remove those flows (or move their work), then answer again.")
            }
            remove(root, keel)
        } finally {
            StorageMove.moving.remove(pid)
        }
    }

    private fun hasWorktrees(dir: Path): Boolean =
        Files.isDirectory(dir) && Files.list(dir).use { all -> all.anyMatch { Files.isDirectory(it) } }

    private fun remove(root: Path, keel: Path) {
        if (Files.isSymbolicLink(keel)) Files.delete(keel)                // the link only, never its target
        else if (Files.isDirectory(keel)) deleteTree(keel)
        val graph = root.resolve(".codegraph")
        if (Files.isSymbolicLink(graph)) Files.delete(graph) else if (Files.isDirectory(graph)) deleteTree(graph)
        removeExcludeLines(root)
        runCatching { ProcessBuilder("git", "worktree", "prune").directory(root.toFile()).start().waitFor() }
    }

    private fun deleteTree(dir: Path) {
        Files.walk(dir).use { all -> all.sorted(Comparator.reverseOrder()).forEach { Files.deleteIfExists(it) } }
    }

    /** The lines keel added to .git/info/exclude (engine git.exclude: a "# keel…" comment and keel's own patterns). */
    private fun removeExcludeLines(root: Path) {
        // the clone's own exclude file (a worktree or submodule's .git is a file: ask git where it is)
        val f = runCatching {
            val p = ProcessBuilder("git", "rev-parse", "--git-path", "info/exclude").directory(root.toFile()).start()
            val out = p.inputStream.bufferedReader().readText().trim()
            p.waitFor()
            if (p.exitValue() == 0 && out.isNotEmpty()) root.resolve(out) else null
        }.getOrNull() ?: root.resolve(".git/info/exclude")
        if (!Files.isRegularFile(f)) return
        val kept = Files.readAllLines(f).filterNot { it.trim() in KEEL_PATTERNS || it.trim().startsWith("# keel") }
        Files.write(f, kept.joinToString("\n", postfix = if (kept.isEmpty()) "" else "\n").toByteArray())
    }

    companion object {
        const val KIND = "storage-cleanup"
        val KEEL_PATTERNS = setOf("/.keel", "/.keel/", ".keel/ladder.json", ".keel/agents/", ".keel/worktrees/", ".codegraph/")
    }
}
