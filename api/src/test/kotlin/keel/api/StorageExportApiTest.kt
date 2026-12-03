package keel.api

import keel.api.approvals.ApprovalService
import keel.api.knowledge.Layout
import keel.api.projects.ProjectService
import keel.api.projects.StorageExport
import keel.api.projects.StorageMove
import keel.api.support.ApiTest
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.test.web.servlet.result.MockMvcResultMatchers.status
import java.nio.file.Files

/** #246 phase 4d: the export switch keeps config and rules in the repo's .keel/; off copies them back and asks to delete. */
class StorageExportApiTest : ApiTest() {

    @Autowired lateinit var projects: ProjectService
    @Autowired lateinit var approvals: ApprovalService
    @Autowired lateinit var jdbc: org.springframework.jdbc.core.JdbcTemplate
    @Autowired lateinit var move: StorageMove

    private fun storeProject(name: String): Pair<String, java.nio.file.Path> {
        val (pid, root) = newProject(name)
        projects.setStorage(pid, "store")
        val store = projects.storeOf(pid)!!
        Files.createDirectories(store.resolve("private/rules"))
        Files.writeString(store.resolve("private/config.yml"), "commands:\n  test: make check\n")
        Files.writeString(store.resolve("private/rules/a.yaml"), "id: a\n")
        Files.createDirectories(store.resolve("docs/specs"))
        Files.writeString(store.resolve("docs/specs/001-a.md"), "# A\n")
        return pid to root
    }

    private fun waiting(pid: String) = approvals.list(ApprovalService.WAITING, pid).filter { it.kind == StorageExport.KIND }

    @Test
    fun `export puts config and rules into the repo and keel reads them there, the rest stays in the store`() {
        val (pid, root) = storeProject("export-on")
        val store = projects.storeOf(pid)!!
        val view = post("/api/projects/$pid/storage", mapOf("mode" to "export")).andExpect(status().isOk).json()
        assertThat(view["storage"].asText()).isEqualTo("export")
        assertThat(Files.readString(root.resolve(".keel/config.yml"))).contains("make check")
        assertThat(root.resolve(".keel/rules/a.yaml")).exists()
        assertThat(root.resolve(".keel/specs")).doesNotExist()
        assertThat(Layout.keelFile(root, ".keel/config.yml")).isEqualTo(root.resolve(".keel/config.yml"))
        assertThat(Layout.keelFile(root.resolve("src"), ".keel/rules/a.yaml")).isEqualTo(root.resolve(".keel/rules/a.yaml"))
        assertThat(Layout.keelFile(root, ".keel/specs/001-a.md")).isEqualTo(store.resolve("docs/specs/001-a.md"))
        assertThat(projects.worktreesBase(pid, root)).isEqualTo(projects.worktreesHome().resolve(pid))
        Files.writeString(root.resolve(".keel/config.yml"), "commands:\n  test: make team\n")
        assertThat(projects.configured(root)).isTrue()
        assertThat(Files.readString(Layout.keelFile(root, ".keel/config.yml"))).contains("make team")
    }

    @Test
    fun `a config the repo has already wins over keel's copy`() {
        val (pid, root) = storeProject("export-team")
        Files.createDirectories(root.resolve(".keel"))
        Files.writeString(root.resolve(".keel/config.yml"), "commands:\n  test: make team\n")
        post("/api/projects/$pid/storage", mapOf("mode" to "export")).andExpect(status().isOk)
        assertThat(Files.readString(root.resolve(".keel/config.yml"))).contains("make team")
    }

    @Test
    fun `off copies them back into the store and a yes deletes them from the repo`() {
        val (pid, root) = storeProject("export-off")
        val store = projects.storeOf(pid)!!
        post("/api/projects/$pid/storage", mapOf("mode" to "export")).andExpect(status().isOk)
        Files.writeString(root.resolve(".keel/config.yml"), "commands:\n  test: make team\n")
        post("/api/projects/$pid/storage", mapOf("mode" to "store")).andExpect(status().isOk)
        assertThat(projects.storageOf(pid)).isEqualTo("store")
        assertThat(Files.readString(store.resolve("private/config.yml"))).contains("make team")
        assertThat(root.resolve(".keel/config.yml")).exists()                  // kept until the yes
        val q = waiting(pid).single()
        approvals.decide(q.id, "delete")
        assertThat(root.resolve(".keel")).doesNotExist()
        assertThat(store.resolve("private/rules/a.yaml")).exists()
    }

    @Test
    fun `no keeps the repo files, and a legacy project or a running flow is refused`() {
        val (pid, root) = storeProject("export-no")
        post("/api/projects/$pid/storage", mapOf("mode" to "export"))
        post("/api/projects/$pid/storage", mapOf("mode" to "store"))
        approvals.decide(waiting(pid).single().id, "deny")
        assertThat(root.resolve(".keel/config.yml")).exists()

        val (legacy, _) = newProject("export-legacy")
        post("/api/projects/$legacy/storage", mapOf("mode" to "export")).andExpect(status().isConflict)
        post("/api/projects/$legacy/storage", mapOf("mode" to "cloud")).andExpect(status().isBadRequest)

        val (busy, _) = storeProject("export-busy")
        jdbc.update("INSERT INTO threads(id, project_id, title, status, created_at, updated_at) VALUES (?, ?, 't', 'running', 'x', 'x')", "t-exp-$busy", busy)
        post("/api/projects/$busy/storage", mapOf("mode" to "export")).andExpect(status().isConflict)
        assertThat(projects.storageOf(busy)).isEqualTo("store")
        assertThat(StorageMove.moving).doesNotContain(busy)
    }

    @Test
    fun `a legacy project moves into keel's storage from Settings, and its Inbox question ends`() {
        val (pid, root) = newProject("export-move", mapOf("README.md" to "x\n", ".keel/config.yml" to "x: 1\n"))
        val q = move.offer(pid)!!
        val view = post("/api/projects/$pid/storage", mapOf("mode" to "store")).andExpect(status().isOk).json()
        assertThat(view["storage"].asText()).isEqualTo("store")
        assertThat(projects.storeOf(pid)!!.resolve("private/config.yml")).exists()
        assertThat(approvals.find(q.id)!!.status).isEqualTo(ApprovalService.CLOSED)
        assertThat(approvals.list(ApprovalService.WAITING, pid).map { it.kind }).containsExactly(keel.api.projects.StorageCleanup.KIND)
        assertThat(root.resolve(".keel/config.yml")).exists()

        val (repo, _) = newProject("export-move-repo", mapOf("README.md" to "x\n", "docs/specs/a.md" to "# A\n", ".keel/config.yml" to "layout: repo\n"))
        post("/api/projects/$repo/storage", mapOf("mode" to "store")).andExpect(status().isConflict)
    }

    @Test
    fun `off takes the repo's rules as they are, and delete keeps a file keel has no same copy of`() {
        val (pid, root) = storeProject("export-mirror")
        val store = projects.storeOf(pid)!!
        post("/api/projects/$pid/storage", mapOf("mode" to "export")).andExpect(status().isOk)
        Files.delete(root.resolve(".keel/rules/a.yaml"))                         // the team deleted a rule
        Files.writeString(root.resolve(".keel/rules/b.yaml"), "id: b\n")
        post("/api/projects/$pid/storage", mapOf("mode" to "store")).andExpect(status().isOk)
        assertThat(store.resolve("private/rules/a.yaml")).doesNotExist()
        assertThat(store.resolve("private/rules/b.yaml")).exists()
        Files.writeString(root.resolve(".keel/rules/c.yaml"), "id: c\n")         // a teammate's file after the switch
        approvals.decide(waiting(pid).single().id, "delete")
        assertThat(root.resolve(".keel/rules/c.yaml")).exists()
        assertThat(root.resolve(".keel/rules/b.yaml")).doesNotExist()
        assertThat(root.resolve(".keel/config.yml")).doesNotExist()
    }

    @Test
    fun `export is refused while the old keel folder waits for its delete question, and through a link`() {
        val (pid, root) = newProject("export-stale", mapOf("README.md" to "x\n", ".keel/config.yml" to "x: old\n"))
        post("/api/projects/$pid/storage", mapOf("mode" to "store")).andExpect(status().isOk)
        post("/api/projects/$pid/storage", mapOf("mode" to "export")).andExpect(status().isConflict)
        assertThat(projects.storageOf(pid)).isEqualTo("store")

        val (linked, lroot) = storeProject("export-link")
        val elsewhere = Files.createTempDirectory("keel-elsewhere")
        Files.createSymbolicLink(lroot.resolve(".keel"), elsewhere)
        post("/api/projects/$linked/storage", mapOf("mode" to "export")).andExpect(status().isConflict)
        assertThat(elsewhere.resolve("config.yml")).doesNotExist()
    }
}

