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
    @Autowired lateinit var jdbc: org.springframework.jdbc.core.JdbcTemplate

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

        service.setStorage(pid, "export")                                   // #246 4d: export has a store too
        assertThat(get("/api/projects/$pid").json()["store"].asText()).endsWith("/projects/$pid")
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

    @Test
    fun `a new project's mode follows KEEL_STORAGE_DEFAULT unless it has keel files of its own`() {
        val plain = Files.createTempDirectory("keel-first").resolve("plain").also { Files.createDirectories(it) }
        val withKeel = Files.createTempDirectory("keel-first").resolve("withkeel").also { Files.createDirectories(it.resolve(".keel")) }
        val repoLayout = Files.createTempDirectory("keel-first").resolve("repo").also { Files.createDirectories(it.resolve("docs/specs")) }
        // the api tests pin legacy (test application.properties); keel itself defaults to store since phase 4e
        assertThat(service.firstStorage(plain)).isEqualTo("legacy")
        // with the flip: store for a folder without keel files, legacy for one that has them
        val flipped = ProjectService::class.java.getDeclaredField("props").apply { isAccessible = true }
        val before = flipped.get(service) as keel.api.common.KeelProperties
        try {
            flipped.set(service, before.copy(storageDefault = "store"))
            assertThat(service.firstStorage(plain)).isEqualTo("store")
            assertThat(service.firstStorage(withKeel)).isEqualTo("legacy")
            assertThat(service.firstStorage(repoLayout)).isEqualTo("legacy")
            // register writes it at once (and the eval projects' registerHidden too)
            val added = post("/api/projects", mapOf("root" to plain.toString())).andExpect(status().isOk).json()
            assertThat(added["storage"].asText()).isEqualTo("store")
            assertThat(service.storageOf(service.registerHidden(withKeel, "first-hidden").id)).isEqualTo("legacy")
            assertThat(jdbc.queryForObject("SELECT storage FROM projects WHERE root = ?", String::class.java,
                withKeel.toAbsolutePath().normalize().toString())).isEqualTo("legacy")
        } finally {
            flipped.set(service, before)
        }
    }

    @Test
    fun `a project that was not there at start gets its mode when its folder is back`() {
        val (pid, root) = newProject("storage-back")
        jdbc.update("UPDATE projects SET storage = NULL, root = ? WHERE id = ?", root.resolve("gone").toString(), pid)
        service.fillStorage()                                           // not there: not decided
        assertThat(service.storageOf(pid)).isEqualTo("legacy")
        assertThat(jdbc.queryForObject("SELECT storage FROM projects WHERE id = ?", String::class.java, pid)).isNull()
        jdbc.update("UPDATE projects SET root = ? WHERE id = ?", root.toString(), pid)
        assertThat(service.storageOf(pid)).isEqualTo("legacy")         // back: decided now (it has no .keel; tests pin legacy)
        assertThat(jdbc.queryForObject("SELECT storage FROM projects WHERE id = ?", String::class.java, pid)).isEqualTo("legacy")
    }

    @Test
    fun `a project known before gets its mode once and keeps it`() {
        val (pid, root) = newProject("storage-fill")
        jdbc.update("UPDATE projects SET storage = NULL WHERE id = ?", pid)
        assertThat(service.fillStorage()).isGreaterThanOrEqualTo(1)
        assertThat(service.storageOf(pid)).isEqualTo("legacy")
        Files.createDirectories(root.resolve(".keel"))
        service.setStorage(pid, "store")
        assertThat(service.fillStorage()).isEqualTo(0)                  // set rows are never guessed again
        assertThat(service.storageOf(pid)).isEqualTo("store")
    }
}
