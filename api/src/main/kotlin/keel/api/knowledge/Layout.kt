package keel.api.knowledge

import keel.api.common.Yaml
import java.nio.file.Files
import java.nio.file.Path

/**
 * Where keel keeps its files in a project: keel v1's `layout:` key in .keel/config.yml. The engine has the same
 * resolver (engine keel_engine/layout.py); keep the two in step.
 *
 *   repo      the spec folder from `specs.dir`, else docs/specs or specs; docs/knowledge, docs/adr, docs/RUNNING.md
 *   keel      all of it under .keel/ (.keel/specs, .keel/knowledge, .keel/adr, .keel/RUNNING.md), out of git
 *   external  the same paths, but .keel is a symlink to a folder outside the clone
 *
 * Without the key: a .keel link is external, a project with keel files in docs/ stays repo, a new one gets
 * [NEW_PROJECT]. keel writes where the layout says and reads from every place that exists, the layout's own first.
 */
data class Layout(
    val name: String,
    val specs: String,
    val knowledge: String,
    val adr: String,
    val runbook: String,
    val claude: String,
    val specDirs: List<String>,
    val knowledgeDirs: List<String>,
    val adrDirs: List<String>,
    val runbooks: List<String>,
    val link: String? = null,
    /** external: the link's target is not visible here, in words (what to do). */
    val missing: String? = null,
) {
    val hidden: Boolean get() = name != "repo"

    /** The section's file to read: the layout's own, else one in another knowledge folder, else the layout's. */
    fun knowledgeFile(root: Path, section: String): String =
        knowledgeDirs.map { "$it/$section.md" }.firstOrNull { r -> projectFileOrNull(root, r)?.let { Files.isRegularFile(it) && !Files.isSymbolicLink(it) } == true }
            ?: "$knowledge/$section.md"

    /** Every folder keel's own files live in (specs, knowledge, ADRs), for "is this a keel file". */
    fun folders(): List<String> = (specDirs + knowledgeDirs + adrDirs).distinct()

    companion object {
        val LAYOUTS = listOf("repo", "keel", "external")
        private val REPO = mapOf("specs" to "docs/specs", "knowledge" to "docs/knowledge", "adr" to "docs/adr",
            "runbook" to "docs/RUNNING.md", "claude" to "CLAUDE.md")
        private val HIDDEN = mapOf("specs" to ".keel/specs", "knowledge" to ".keel/knowledge", "adr" to ".keel/adr",
            "runbook" to ".keel/RUNNING.md", "claude" to ".keel/CLAUDE.md")
        private val REPO_SPEC_DIRS = listOf("docs/specs", "specs")
        private val LEGACY_FILES = listOf("docs/specs", "docs/knowledge", "docs/adr", "docs/RUNNING.md")

        /** The layout of a project with no `layout:` key and no keel files yet (engine layout.NEW_PROJECT). */
        const val NEW_PROJECT = "keel"

        /** #246 the parts of .keel/ agents may read and write in a store (engine layout.STORE_DOCS); the rest is private. */
        val STORE_DOCS = setOf("specs", "knowledge", "adr", "RUNNING.md", "CLAUDE.md", "hunts", "hunt", "chats", "docs")

        /** #246 phase 4d export: the parts of .keel/ that stay in the repo (engine projects.IN_REPO). */
        val IN_REPO = setOf("config.yml", "rules")

        /** #246 "docs" or "private": where a logical .keel/<name>/… path goes in a store. */
        fun storePart(logical: String): String {
            val parts = logical.replace('\\', '/').split('/')
            return if (parts.size > 1 && parts[1] in STORE_DOCS) "docs" else "private"
        }

        /**
         * #246 the real file of [logical], a path as keel names it (.keel/specs/x.md, .keel/config.yml, …): in the
         * project ([root]/[logical]) when [store] is null (legacy, export), else in the store's docs/ or private/ part
         * (engine layout.keel_file; keep the two in step). Export ([repo] is the project folder): config.yml and rules/
         * in [repo]/.keel/, the rest in the store. `..`, absolute paths, .keel/worktrees and links that leave the store
         * are refused.
         */
        fun keelFile(root: Path, logical: String, store: Path?, repo: Path? = null): Path {
            val raw = logical.replace('\\', '/')
            val parts = raw.split('/')
            require(!raw.startsWith("/") && !raw.startsWith("~") && parts[0] == ".keel" && parts.drop(1).none { it in setOf("", ".", "..") }) {
                "'$logical' is not a path in keel's files (.keel/…)"
            }
            require(!(parts.size > 1 && parts[1] == "worktrees")) { "keel's flow worktrees are not keel files" }
            if (store == null) return parts.fold(root) { p, x -> p.resolve(x) }
            if (repo != null && parts.size > 1 && parts[1] in IN_REPO) return parts.fold(repo) { p, x -> p.resolve(x) }
            val base = store.resolve(storePart(raw))
            val f = parts.drop(1).fold(base) { p, x -> p.resolve(x) }
            val real = realish(f)
            val top = realish(base)
            require(real == top || real.startsWith(top)) { "'$logical' leaves this project's keel storage" }
            return f
        }

        /**
         * #246 the store of the project at [root] (or one of its folders): ProjectService sets it from the database, so
         * every caller that has only a folder gets the same answer. Null (legacy, export, not a project): the project's
         * own .keel/.
         */
        @Volatile
        var storeLookup: (Path) -> Path? = { null }

        /** #246 phase 4d the folder of the export project at [root] (its config and rules stay there), else null. */
        @Volatile
        var exportLookup: (Path) -> Path? = { null }

        /** [keelFile] for the project at [root], its store looked up (#246). */
        fun keelFile(root: Path, logical: String): Path {
            val store = storeLookup(root) ?: return keelFile(root, logical, null)
            return keelFile(root, logical, store, exportLookup(root))
        }

        /**
         * #246 a path keel names relative to the project (docs/specs/x.md, CLAUDE.md, .keel/specs/x.md, a layout's
         * folder): keel's own .keel/… paths through [keelFile], every other path in the project (engine
         * layout.project_file).
         */
        fun projectFile(root: Path, rel: String): Path {
            val r = rel.replace('\\', '/').trimEnd('/')
            return if (r.startsWith(".keel/")) keelFile(root, r) else root.resolve(rel)
        }

        /** [projectFile] for a path someone named: null instead of an error for a .keel/… path that is not keel's. */
        fun projectFileOrNull(root: Path, rel: String): Path? = runCatching { projectFile(root, rel) }.getOrNull()

        /** The real path of [p] as far as it exists (links followed), the rest appended. */
        private fun realish(p: Path): Path {
            var head = p.toAbsolutePath().normalize()
            val tail = ArrayDeque<String>()
            while (!Files.exists(head) && head.parent != null) {
                tail.addFirst(head.fileName.toString())
                head = head.parent
            }
            return tail.fold(head.toRealPath()) { acc, x -> acc.resolve(x) }
        }

        fun missingText(target: String) = "this project keeps keel's files in $target; add that folder too: keel2 add $target"

        fun rawConfig(root: Path): Map<String, Any?> {
            val f = projectFileOrNull(root, ".keel/config.yml") ?: return emptyMap()
            return runCatching { if (Files.isRegularFile(f)) Yaml.readMap(Files.readString(f)) else null }.getOrNull() ?: emptyMap()
        }

        fun hasLegacyFiles(root: Path): Boolean {
            if (LEGACY_FILES.any { Files.exists(root.resolve(it)) }) return true
            val specs = root.resolve("specs")
            return Files.isDirectory(specs) && runCatching { Files.list(specs).use { s -> s.anyMatch { it.toString().endsWith(".md") } } }.getOrDefault(false)
        }

        /** No `layout:` key: a .keel link is external; keel files in docs/, or a config naming keel's folders
         *  (specs.dir, memory.dir, setup.runbook), stay repo; else the new projects' default (engine default_name). */
        fun defaultName(root: Path, linked: Boolean, cfg: Map<String, Any?> = emptyMap()): String = when {
            linked -> "external"
            hasLegacyFiles(root) -> "repo"
            listOf("specs" to "dir", "memory" to "dir", "setup" to "runbook").any { (s, k) -> sub(cfg, s, k) != null } -> "repo"
            else -> NEW_PROJECT
        }

        /** A folder or file the config names, relative to the project; absolute, ~ or .. is ignored (engine _sub). */
        private fun sub(cfg: Map<String, Any?>, sec: String, key: String): String? {
            val raw = ((cfg[sec] as? Map<*, *>)?.get(key))?.toString()?.trim() ?: return null
            if (raw.startsWith("/") || raw.startsWith("~") || raw.startsWith("\\") || raw.replace('\\', '/').split('/').any { it == ".." }) return null
            return raw.trim('/').ifEmpty { null }
        }

        private fun existing(root: Path, first: String, others: List<String>, file: Boolean = false): List<String> {
            val out = mutableListOf(first)
            for (d in others) {
                val f = if (d.isNotEmpty()) projectFileOrNull(root, d) else null
                if (f != null && d !in out && (if (file) Files.isRegularFile(f) else Files.isDirectory(f))) out += d
            }
            return out
        }

        fun resolve(root: Path, cfg: Map<String, Any?>? = null): Layout {
            val keel = root.resolve(".keel")
            var link: String? = null
            var missing: String? = null
            if (Files.isSymbolicLink(keel)) {
                val target = Files.readSymbolicLink(keel)
                link = (if (target.isAbsolute) target else root.resolve(target)).normalize().toString()
                if (!Files.isDirectory(keel)) missing = missingText(link)
            }
            val c = cfg ?: rawConfig(root)
            val name = c["layout"]?.toString()?.trim()?.takeIf { it in LAYOUTS } ?: defaultName(root, link != null, c)
            val p = if (name == "repo") {
                REPO + mapOf(
                    "specs" to (sub(c, "specs", "dir") ?: REPO_SPEC_DIRS.firstOrNull { Files.isDirectory(root.resolve(it)) } ?: REPO.getValue("specs")),
                    "knowledge" to (sub(c, "memory", "dir") ?: REPO.getValue("knowledge")),
                    "runbook" to (sub(c, "setup", "runbook") ?: REPO.getValue("runbook")),
                )
            } else HIDDEN
            val specDirs = existing(root, p.getValue("specs"), listOfNotNull(sub(c, "specs", "dir")) + REPO_SPEC_DIRS + HIDDEN.getValue("specs"))
            val knowledgeDirs = existing(root, p.getValue("knowledge"), listOf(REPO.getValue("knowledge"), HIDDEN.getValue("knowledge")))
            val adrDirs = existing(root, p.getValue("adr"), listOf(REPO.getValue("adr"), HIDDEN.getValue("adr")))
            val runbooks = existing(root, p.getValue("runbook"), listOf(REPO.getValue("runbook"), HIDDEN.getValue("runbook")), file = true)
                .filter { r -> projectFileOrNull(root, r)?.let { Files.isRegularFile(it) && !Files.isSymbolicLink(it) } == true }
            return Layout(name, p.getValue("specs"), p.getValue("knowledge"), p.getValue("adr"), p.getValue("runbook"),
                p.getValue("claude"), specDirs, knowledgeDirs, adrDirs, runbooks, link, missing)
        }
    }
}
