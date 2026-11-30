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
}
