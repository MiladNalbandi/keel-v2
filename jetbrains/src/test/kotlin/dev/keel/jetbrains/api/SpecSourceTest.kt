package dev.keel.jetbrains.api

import org.junit.Test
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull

/** #246 "Open the spec": the file in the project folder, else the text from keel (its own storage). */
class SpecSourceTest {
    private fun has(vararg files: String): (String) -> Boolean = { it in files }

    @Test
    fun `the flow's spec file in the project folder opens as a file`() {
        assertEquals(SpecSource.File(".keel/specs/001-cart.md"), specSource("Cart", ".keel/specs/001-cart.md", has(".keel/specs/001-cart.md")))
    }

    @Test
    fun `the file named after the title still counts, as before`() {
        assertEquals(SpecSource.File(".keel/specs/the-cart.md"), specSource("The Cart!", null, has(".keel/specs/the-cart.md")))
    }

    @Test
    fun `a spec that is not in the project folder comes from keel`() {
        assertEquals(SpecSource.Keel, specSource("Cart", ".keel/specs/001-cart.md", has()))
    }

    @Test
    fun `nothing to open before the spec step`() {
        assertNull(specSource("Cart", null, has()))
    }

    @Test
    fun `a path outside the project is never opened as a file`() {
        assertEquals(SpecSource.Keel, specSource("x", "../secret.md", has("../secret.md")))
        assertEquals(SpecSource.Keel, specSource("x", "/etc/passwd", has("/etc/passwd")))
        assertEquals(SpecSource.Keel, specSource("x", "C:\\secret.md", has("C:\\secret.md")))
        assertEquals(SpecSource.Keel, specSource("x", "..\\secret.md", has("..\\secret.md")))
    }
}
