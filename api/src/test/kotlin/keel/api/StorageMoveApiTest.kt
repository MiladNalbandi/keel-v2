package keel.api

import keel.api.approvals.ApprovalService
import keel.api.projects.ProjectService
import keel.api.projects.StorageCleanup
import keel.api.projects.StorageMove
import keel.api.support.ApiTest
import org.assertj.core.api.Assertions.assertThat
import org.assertj.core.api.Assertions.assertThatThrownBy
import org.junit.jupiter.api.Test
import org.springframework.beans.factory.annotation.Autowired
import java.nio.file.Files

/** #246 phase 4c: the move of a legacy project's .keel into keel's storage, with two OKs (move, then delete). */
class StorageMoveApiTest : ApiTest() {

    @Autowired lateinit var projects: ProjectService
    @Autowired lateinit var move: StorageMove
    @Autowired lateinit var approvals: ApprovalService
    @Autowired lateinit var jdbc: org.springframework.jdbc.core.JdbcTemplate
    @Autowired lateinit var flows: keel.api.flow.FlowService

    private fun waiting(pid: String, kind: String) = approvals.list(ApprovalService.WAITING, pid).filter { it.kind == kind }

    @Test
    fun `move copies the files, keeps the old keel folder, and a second yes deletes it`() {
        val (pid, root) = newProject("move-yes", mapOf(
            "README.md" to "# demo\n",
            ".keel/config.yml" to "commands:\n  test: make check\n",
            ".keel/specs/001-a.md" to "# A\n",
            ".keel/knowledge/stack.md" to "# stack\n",
        ))
        Files.createDirectories(root.resolve(".keel/worktrees"))
        Files.writeString(root.resolve(".git/info/exclude"), "# mine\n*.log\n# keel (layout keel): keel's files stay out of git\n/.keel\n/.keel/\n")
        val q = move.offer(pid)!!
        assertThat(move.offer(pid)).isNull()                                  // asked once
        approvals.decide(q.id, "move")
        val store = projects.storeOf(pid)!!
        assertThat(projects.storageOf(pid)).isEqualTo("store")
        assertThat(Files.readString(store.resolve("private/config.yml"))).contains("make check")
        assertThat(store.resolve("docs/specs/001-a.md")).exists()
        assertThat(store.resolve("docs/knowledge/stack.md")).exists()
        assertThat(store.resolve("private/worktrees")).doesNotExist()
        assertThat(root.resolve(".keel/config.yml")).exists()                  // kept until the second yes
        val cleanup = waiting(pid, StorageCleanup.KIND).single()
        approvals.decide(cleanup.id, "delete")
        assertThat(root.resolve(".keel")).doesNotExist()
        assertThat(Files.readString(root.resolve(".git/info/exclude"))).isEqualTo("# mine\n*.log\n")
    }

    @Test
    fun `no is remembered and the project is not asked again`() {
        val (pid, root) = newProject("move-no", mapOf("README.md" to "x\n", ".keel/config.yml" to "x: 1\n"))
        approvals.decide(move.offer(pid)!!.id, "deny")
        assertThat(move.offer(pid)).isNull()
        assertThat(projects.storageOf(pid)).isEqualTo("legacy")
        assertThat(root.resolve(".keel/config.yml")).exists()
    }

    @Test
    fun `an external keel link is copied from its target and only the link is deleted`() {
        val target = Files.createTempDirectory("keel-external")
        Files.createDirectories(target.resolve("specs"))
        Files.writeString(target.resolve("specs/a.md"), "# A\n")
        val (pid, root) = newProject("move-link")
        Files.createSymbolicLink(root.resolve(".keel"), target)
        approvals.decide(move.offer(pid)!!.id, "move")
        assertThat(projects.storeOf(pid)!!.resolve("docs/specs/a.md")).exists()
        approvals.decide(waiting(pid, StorageCleanup.KIND).single().id, "delete")
        assertThat(Files.exists(root.resolve(".keel"), java.nio.file.LinkOption.NOFOLLOW_LINKS)).isFalse()
        assertThat(target.resolve("specs/a.md")).exists()                    // never the link's target
    }

    @Test
    fun `nothing is offered to a project without keel files or in the repo layout, and no move while a flow runs`() {
        val (plain, _) = newProject("move-plain")
        assertThat(move.offer(plain)).isNull()
        val (repo, _) = newProject("move-repo", mapOf("README.md" to "x\n", "docs/specs/a.md" to "# A\n", ".keel/config.yml" to "layout: repo\n"))
        assertThat(move.offer(repo)).isNull()
        val (busy, _) = newProject("move-busy", mapOf("README.md" to "x\n", ".keel/config.yml" to "x: 1\n"))
        val q = move.offer(busy)!!
        jdbc.update("INSERT INTO threads(id, project_id, title, status, created_at, updated_at) VALUES (?, ?, 't', 'running', 'x', 'x')", "t-busy-$busy", busy)
        assertThatThrownBy { approvals.decide(q.id, "move") }.hasMessageContaining("while a flow")
        assertThat(projects.storageOf(busy)).isEqualTo("legacy")
    }

    @Test
    fun `delete keeps the old keel while old flow worktrees are in it, and waits on a running flow`() {
        val (pid, root) = newProject("move-wt", mapOf("README.md" to "x\n", ".keel/config.yml" to "x: 1\n"))
        Files.createDirectories(root.resolve(".keel/worktrees/old-flow"))
        Files.writeString(root.resolve(".keel/worktrees/old-flow/work.txt"), "not committed\n")
        approvals.decide(move.offer(pid)!!.id, "move")
        val cleanup = waiting(pid, StorageCleanup.KIND).single()
        assertThat(move.offer(pid)).isNull()                                  // no new question while the second waits
        assertThatThrownBy { approvals.decide(cleanup.id, "delete") }.hasMessageContaining("worktrees")
        assertThat(root.resolve(".keel/worktrees/old-flow/work.txt")).exists()
        assertThat(waiting(pid, StorageCleanup.KIND)).hasSize(1)               // still asked
        Files.delete(root.resolve(".keel/worktrees/old-flow/work.txt"))
        Files.delete(root.resolve(".keel/worktrees/old-flow"))
        jdbc.update("INSERT INTO threads(id, project_id, title, status, created_at, updated_at) VALUES (?, ?, 't', 'waiting', 'x', 'x')", "t-wt-$pid", pid)
        assertThatThrownBy { approvals.decide(cleanup.id, "delete") }.hasMessageContaining("while a flow")
        jdbc.update("UPDATE threads SET status = 'done' WHERE id = ?", "t-wt-$pid")
        approvals.decide(cleanup.id, "delete")
        assertThat(root.resolve(".keel")).doesNotExist()
        assertThat(StorageMove.moving).doesNotContain(pid)
    }

    @Test
    fun `no on the delete question keeps the old keel`() {
        val (pid, root) = newProject("move-keep", mapOf("README.md" to "x\n", ".keel/config.yml" to "x: 1\n"))
        approvals.decide(move.offer(pid)!!.id, "move")
        approvals.decide(waiting(pid, StorageCleanup.KIND).single().id, "deny")
        assertThat(root.resolve(".keel/config.yml")).exists()
        assertThat(projects.storageOf(pid)).isEqualTo("store")
        assertThat(move.offer(pid)).isNull()
    }

    @Test
    fun `no flow starts while keel moves the project's files`() {
        val (pid, _) = newProject("move-start", mapOf("README.md" to "x\n", ".keel/config.yml" to "x: 1\n"))
        StorageMove.moving.add(pid)
        try {
            assertThatThrownBy { flows.start(pid, "build", "a flow", null) }.hasMessageContaining("moving this project's files")
            assertThatThrownBy { move.move(pid) }.hasMessageContaining("already")
        } finally {
            StorageMove.moving.remove(pid)
        }
        assertThat(projects.storageOf(pid)).isEqualTo("legacy")
    }
}
