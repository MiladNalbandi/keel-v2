package keel.api.projects

import keel.api.approvals.Approval
import keel.api.approvals.ApprovalHandler
import keel.api.approvals.ApprovalService
import keel.api.common.BadRequest
import keel.api.common.Conflict
import org.slf4j.LoggerFactory
import org.springframework.beans.factory.ObjectProvider
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.stereotype.Component
import java.nio.file.Files
import java.nio.file.LinkOption
import java.nio.file.Path
import java.nio.file.StandardCopyOption

/**
 * #246 phase 4d: the export switch of a project in keel's storage. On (store → export): keel copies the project's
 * config and rules (.keel/config.yml, .keel/rules/) into the repo's `.keel/`, where the team can commit them, and
 * reads them from there; everything else stays in keel's storage. Off (export → store): keel copies them back into its
 * storage and asks (an Inbox question, kind [KIND]) before it deletes them from the repo. Never while a flow of the
 * project runs or waits, and no flow starts meanwhile (StorageMove.moving).
 */
@Component
class StorageExport(
    private val projects: ProjectService,
    private val approvals: ObjectProvider<ApprovalService>,
    private val jdbc: JdbcTemplate,
    private val move: StorageMove,
) : ApprovalHandler {
    override val kind = KIND
    override val decisions = listOf("delete", "deny")

    /**
     * Sets the mode of [pid] to [mode] (export or store) by the switch; the project's mode afterwards. A legacy project
     * asked for "store" moves its .keel files into keel's storage (the Inbox question's action, also after a "no").
     */
    fun switch(pid: String, mode: String): String {
        projects.require(pid)
        val now = projects.storageOf(pid)
        if (mode != ProjectService.EXPORT && mode != ProjectService.STORE) {
            throw BadRequest("The export switch sets \"export\" or \"store\", not \"$mode\".")
        }
        if (now == mode) return now
        if (now == ProjectService.LEGACY && mode == ProjectService.STORE) {
            if (!move.movable(pid)) {
                throw Conflict("This project's keel files are committed in the repo (or it has none), so keel does not move them.")
            }
            move.move(pid)
            approvals.getObject().list(ApprovalService.WAITING, pid).filter { it.kind == StorageMove.MOVE }
                .forEach { approvals.getObject().end(it.id, ApprovalService.CLOSED, "Moved from Settings.") }
            return ProjectService.STORE
        }
        if (now == ProjectService.LEGACY) {
            throw Conflict("This project keeps keel's files in its own .keel folder, so there is nothing to export.",
                "Move them into keel's storage first (Settings › General › Where these are saved).")
        }
        val root = projects.root(pid)
        val store = projects.storeOf(pid, ProjectService.STORE)!!
        val keel = root.resolve(".keel")
        if ((listOf(keel) + REPO_PARTS.map { keel.resolve(it) }).any { Files.isSymbolicLink(it) }) {
            throw Conflict("The project's .keel (or a part of it keel exports) is a link, so keel does not go through it.")
        }
        if (mode == ProjectService.EXPORT) {
            if (approvals.getObject().list(ApprovalService.WAITING, pid).any { it.kind == StorageCleanup.KIND }) {
                throw Conflict("The old .keel folder from the move is still in the project (the Inbox asks about it).",
                    "Answer that question first, then switch the export on.")
            }
        }
        guarded(pid, "switch the export") {
            if (mode == ProjectService.EXPORT) {
                // the repo's own files win: a teammate may have committed them already
                for (part in REPO_PARTS) copy(store.resolve("private").resolve(part), keel.resolve(part), replace = false)
            } else {
                // the repo's files were the ones keel read: the store gets exactly them (a rule deleted there stays gone).
                // The rules go into a new folder first and replace the old one only when the whole copy worked.
                val rules = keel.resolve("rules")
                if (Files.isDirectory(rules, LinkOption.NOFOLLOW_LINKS)) {
                    val fresh = store.resolve("private/rules.new")
                    deleteTree(fresh)
                    copy(rules, fresh, replace = true)
                    Files.createDirectories(fresh)
                    val old = store.resolve("private/rules.old")
                    deleteTree(old)
                    val now = store.resolve("private/rules")
                    if (Files.exists(now, LinkOption.NOFOLLOW_LINKS)) Files.move(now, old)
                    Files.move(fresh, now)
                    deleteTree(old)
                }
                copy(keel.resolve("config.yml"), store.resolve("private/config.yml"), replace = true)
            }
            projects.setStorage(pid, mode)
        }
        if (mode == ProjectService.STORE && REPO_PARTS.any { Files.exists(root.resolve(".keel").resolve(it), LinkOption.NOFOLLOW_LINKS) }) {
            val svc = approvals.getObject()
            if (svc.list(ApprovalService.WAITING, pid).none { it.kind == KIND }) {
                svc.create(KIND, pid, "Delete the exported config and rules from ${projects.require(pid).name}?",
                    "keel copied .keel/config.yml and .keel/rules/ back into its own storage and reads them from there " +
                        "now. The repo still has them. \"delete\" removes them from the project folder (and .keel when " +
                        "nothing else is in it); a file that differs from keel's copy (changed after the switch) stays. If " +
                        "they are committed, commit that change yourself. \"deny\" keeps them (keel does not read them).",
                    mapOf("root" to root.toString()))
            }
        }
        log.info("storage of {} is {} now (export switch)", pid, mode)
        return mode
    }

    override fun decided(approval: Approval, decision: String, why: String) {
        if (decision == "deny") return
        val pid = approval.projectId
        if (projects.storageOf(pid) != ProjectService.STORE) {
            throw Conflict("This project exports its config and rules again, so keel reads them from the repo.")
        }
        val root = projects.root(pid)
        val store = projects.storeOf(pid, ProjectService.STORE)!!.resolve("private")
        guarded(pid, "delete the exported files") {
            val keel = root.resolve(".keel")
            if (Files.isSymbolicLink(keel)) return@guarded               // not keel's folder: never follow it
            for (part in REPO_PARTS) {
                val p = keel.resolve(part)
                if (Files.isSymbolicLink(p)) continue
                if (!Files.exists(p)) continue
                // only the files keel has the same copy of: one a teammate added or changed later is not lost
                val files = Files.walk(p).use { all -> all.filter { Files.isRegularFile(it, LinkOption.NOFOLLOW_LINKS) }.toList() }
                for (f in files) {
                    val copy = store.resolve(keel.relativize(f).toString())
                    if (Files.isRegularFile(copy) && Files.mismatch(f, copy) == -1L) Files.delete(f)
                }
                pruneEmpty(p)
            }
            pruneEmpty(keel)
        }
    }

    private fun guarded(pid: String, what: String, body: () -> Unit) {
        if (!StorageMove.moving.add(pid)) throw Conflict("keel is changing this project's files already.")
        try {
            StorageMove.refuseWhileFlowsRun(jdbc, pid, what)
            body()
        } finally {
            StorageMove.moving.remove(pid)
        }
    }

    /** Copies a file or folder [from] to [to] (folders: file by file); [replace] false keeps the files already there. */
    private fun copy(from: Path, to: Path, replace: Boolean) {
        if (!Files.exists(from, LinkOption.NOFOLLOW_LINKS) || Files.isSymbolicLink(from)) return
        if (Files.isRegularFile(from, LinkOption.NOFOLLOW_LINKS)) {
            copyFile(from, to, replace)
            return
        }
        Files.walk(from).use { all ->
            all.filter { Files.isRegularFile(it, LinkOption.NOFOLLOW_LINKS) }.forEach { f ->
                copyFile(f, from.relativize(f).fold(to) { p, x -> p.resolve(x.toString()) }, replace)
            }
        }
    }

    private fun copyFile(f: Path, target: Path, replace: Boolean) {
        if (!replace && Files.exists(target, LinkOption.NOFOLLOW_LINKS)) return
        Files.createDirectories(target.parent)
        Files.copy(f, target, StandardCopyOption.REPLACE_EXISTING)
    }

    /** Removes [p] and the folders under it that are empty (deepest first); keeps any with a file left. */
    private fun pruneEmpty(p: Path) {
        if (!Files.isDirectory(p, LinkOption.NOFOLLOW_LINKS)) return
        Files.walk(p).use { all -> all.sorted(Comparator.reverseOrder()).toList() }.forEach { d ->
            if (Files.isDirectory(d, LinkOption.NOFOLLOW_LINKS) && Files.list(d).use { it.findAny().isEmpty }) Files.delete(d)
        }
    }

    private fun deleteTree(p: Path) {
        if (Files.isSymbolicLink(p)) { Files.delete(p); return }
        if (!Files.exists(p)) return
        Files.walk(p).use { all -> all.sorted(Comparator.reverseOrder()).forEach { Files.deleteIfExists(it) } }
    }

    companion object {
        const val KIND = "storage-unexport"
        /** The parts of .keel/ an export keeps in the repo (Layout.IN_REPO, engine projects.IN_REPO). */
        val REPO_PARTS = listOf("config.yml", "rules")
        private val log = LoggerFactory.getLogger(StorageExport::class.java)
    }
}
