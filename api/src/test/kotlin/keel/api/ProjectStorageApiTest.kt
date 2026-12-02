package keel.api

import keel.api.knowledge.Layout
import keel.api.projects.ProjectService
import keel.api.support.ApiTest
import org.assertj.core.api.Assertions.assertThat
import org.assertj.core.api.Assertions.assertThatThrownBy
import org.junit.jupiter.api.Test
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.test.web.servlet.result.MockMvcResultMatchers.status
import java.nio.file.Files

/** #246 phase 1: a project's storage mode is stored once (legacy until it is set) and the project list carries it. */
class ProjectStorageApiTest : ApiTest() {

    @Autowired lateinit var service: ProjectService

    @Test
    fun `a project is legacy until its storage is set, and a keel folder made later does not change it`() {
        val (pid, root) = newProject("storage-shop")
        val one = get("/api/projects/$pid").andExpect(status().isOk).json()
        assertThat(one["storage"].asText()).isEqualTo("legacy")
        assertThat(one["store"].isNull).isTrue()

        service.setStorage(pid, "store")
        Files.createDirectories(root.resolve(".keel"))
        val listed = get("/api/projects").json().first { it["id"].asText() == pid }
        assertThat(listed["storage"].asText()).isEqualTo("store")
        assertThat(listed["store"].asText()).endsWith("/projects/$pid")

        service.setStorage(pid, "export")
        assertThat(get("/api/projects/$pid").json()["store"].isNull).isTrue()
        assertThatThrownBy { service.setStorage(pid, "cloud") }.hasMessageContaining("No storage mode")
    }

    @Test
    fun `keelFile maps logical paths into the project or the store`() {
        val root = Files.createTempDirectory("keel-root")
        val store = Files.createTempDirectory("keel-store")
        assertThat(Layout.keelFile(root, ".keel/config.yml", null)).isEqualTo(root.resolve(".keel/config.yml"))
        assertThat(Layout.keelFile(root, ".keel/specs/a.md", store)).isEqualTo(store.resolve("docs/specs/a.md"))
        assertThat(Layout.keelFile(root, ".keel/RUNNING.md", store)).isEqualTo(store.resolve("docs/RUNNING.md"))
        assertThat(Layout.keelFile(root, ".keel/config.yml", store)).isEqualTo(store.resolve("private/config.yml"))
        assertThat(Layout.keelFile(root, ".keel/project-rules.json", store)).isEqualTo(store.resolve("private/project-rules.json"))
        for (bad in listOf("/etc/passwd", ".keel/../x", ".keel/specs/../../x", "specs/a.md", ".keel//a", ".keel/worktrees/a")) {
            assertThatThrownBy { Layout.keelFile(root, bad, store) }.isInstanceOf(IllegalArgumentException::class.java)
        }
        Files.createDirectories(store.resolve("docs"))
        Files.createSymbolicLink(store.resolve("docs/specs"), root)
        assertThatThrownBy { Layout.keelFile(root, ".keel/specs/a.md", store) }.hasMessageContaining("leaves")
    }

    @Test
    fun `a store project's config, specs and knowledge are read from its store`() {
        val (pid, root) = newProject("storage-read")
        service.setStorage(pid, "store")
        val store = service.storeOf(pid)!!
        Files.createDirectories(store.resolve("private"))
        Files.writeString(store.resolve("private/config.yml"), "commit:\n  author_name: Store Person\n")
        Files.createDirectories(store.resolve("docs/specs"))
        Files.writeString(store.resolve("docs/specs/001-a.md"), "# A\n\n## Acceptance criteria\n- AC-1 works\n")
        Files.createDirectories(store.resolve("docs/knowledge"))
        Files.writeString(store.resolve("docs/knowledge/stack.md"), "# stack\n")

        assertThat(service.storeOfRoot(root)).isEqualTo(store)
        assertThat(service.storeOfRoot(root.resolve("src"))).isEqualTo(store)
        assertThat(service.configured(root)).isTrue()
        assertThat(Layout.resolve(root).knowledgeFile(root, "stack")).isEqualTo(".keel/knowledge/stack.md")
        val docs = get("/api/projects/$pid/keel-docs").andExpect(status().isOk).json().map { it["path"].asText() }
        assertThat(docs).contains(".keel/specs/001-a.md", ".keel/config.yml")
        assertThat(Files.exists(root.resolve(".keel"))).isFalse()

        service.setStorage(pid, "legacy")
        assertThat(service.storeOfRoot(root)).isNull()
        assertThat(service.configured(root)).isFalse()
    }

    @Test
    fun `a legacy project inside a store project's folder keeps its own files`() {
        val (outer, root) = newProject("storage-outer")
        service.setStorage(outer, "store")
        val innerRoot = root.resolve("inner")
        Files.createDirectories(innerRoot)
        git(innerRoot, "init", "-q", "-b", "main")
        Files.writeString(innerRoot.resolve("README.md"), "# inner\n")
        git(innerRoot, "add", "-A")
        git(innerRoot, "commit", "-q", "-m", "first commit")
        val inner = post("/api/projects", mapOf("root" to innerRoot.toString())).json()["id"].asText()
        assertThat(service.storageOf(inner)).isEqualTo("legacy")
        assertThat(service.storeOfRoot(innerRoot.resolve("src"))).isNull()          // the nearest project wins, as in the engine
        assertThat(service.storeOfRoot(root.resolve("src"))).isEqualTo(service.storeOf(outer))
    }

    @Test
    fun `a store project's flow worktrees are in keel's own folder, a legacy project's in its own`() {
        val (pid, root) = newProject("storage-worktrees")
        assertThat(service.worktreesBase(pid, root)).isEqualTo(root.resolve(".keel/worktrees"))
        service.setStorage(pid, "store")
        val base = service.worktreesBase(pid, root)
        assertThat(base).isEqualTo(service.worktreesHome().resolve(pid))
        assertThat(base.startsWith(root)).isFalse()
    }
}
