# Examples of testing.md

The examples that the rules of [testing.md](../testing.md) point at, by number.

## Example 1

```kotlin
// BAD: Vague, doesn't describe behavior
@Test
fun testLoad()

@Test
fun verseTest()

@Test
fun test1()

// GOOD: Describes action/condition and expected outcome
@Test
fun `returns verses for valid book and chapter`()

@Test
fun `returns book not found when book does not exist`()

@Test
fun `emits loading state before success`()
```

## Example 2

```swift
// BAD: Verbose prose, no structure
func testAppLaunchesAndShowsReader()
func testTapSearchIconOpensSearchScreen()
func testLanguageChipsAreVisible()

// GOOD: action_condition_result
func test_launch_showsReaderScreen()
func test_openSearch_showsScopeChips()
func test_closeSearch_returnsToReader()
func test_launch_showsLanguageChips()
```

## Example 3

```kotlin
// BAD: Mixed setup, action, and checks
@Test
fun `test search`() {
    val repo = FakeSearchRepository()
    repo.setResults(listOf(result1))
    val useCase = SearchBibleUseCase(repo)
    val results = runBlocking { useCase("word", Language.RU, SearchScope.ALL) }
    assertTrue(results.isNotEmpty())
    val moreResults = runBlocking { useCase("другое", Language.RU, SearchScope.OLD_TESTAMENT) }
    assertEquals(0, moreResults.size)
}

// GOOD: Clear AAA, one concept
@Test
fun `returns matching verses for Russian search`() {
    // Arrange
    val repository = FakeSearchRepository()
    repository.setResults(Language.RU, listOf(testVerse))
    val useCase = SearchBibleUseCase(repository)

    // Act
    val result = runBlocking { useCase("слово", Language.RU, SearchScope.ALL) }

    // Assert
    assertEquals(1, result.size)
    assertEquals(testVerse.text, result.first().text)
}
```

## Example 4

```kotlin
// BAD: Tests two unrelated behaviors:
// the missing book is a different behavior from the valid chapter
@Test
fun `chapter loading works`() = runTest {
    val result = useCase(bookId = 1, chapter = 1, Language.RU)
    assertIs<GetChapterResult.Verses>(result)
    assertEquals(10, result.verses.size)

    val missing = useCase(bookId = 999, chapter = 1, Language.RU)
    assertEquals(GetChapterResult.BookNotFound(bookId = 999), missing)
}

// GOOD: Separate tests for separate behaviors
@Test
fun `returns all verses for valid chapter`() = runTest {
    // Act
    val result = useCase(bookId = 1, chapter = 1, Language.RU)

    // Assert
    assertIs<GetChapterResult.Verses>(result)
    assertEquals(10, result.verses.size)
}

@Test
fun `returns book not found for nonexistent book`() = runTest {
    // Act
    val result = useCase(bookId = 999, chapter = 1, Language.RU)

    // Assert
    assertEquals(GetChapterResult.BookNotFound(bookId = 999), result)
}
```

## Example 5

```kotlin
// BAD: Shared mutable state between tests: the companion object shares one repository,
// the first test mutates it, and the second test depends on the first
class VerseRepositoryTest {
    companion object {
        val repository = DatabaseVerseRepository(testDb)
    }

    @Test
    fun `first test inserts data`() {
        repository.insert(testVerse)
    }

    @Test
    fun `second test reads data`() {
        val result = repository.getAll()
    }
}

// GOOD: Fresh state per test
class VerseRepositoryTest {
    private lateinit var repository: DatabaseVerseRepository

    @BeforeTest
    fun setup() {
        val db = createInMemoryDatabase()
        repository = DatabaseVerseRepository(db)
    }

    @Test
    fun `returns inserted verse`() = runTest {
        // Arrange
        repository.insert(testVerse)

        // Act
        val result = repository.getVerses(bookId = 1, chapter = 1, Language.RU)

        // Assert
        assertEquals(listOf(testVerse), result)
    }
}
```

## Example 6

```kotlin
// BAD: Mocking framework; verify(mockVerses).getVerses(1, 1, Language.RU) checks
// an implementation detail: which call the use case makes, not what it returns
@Test
fun `loads chapter from repository`() = runTest {
    val mockBooks = mock<BookRepository>()
    val mockVerses = mock<VerseRepository>()
    whenever(mockBooks.getBookById(any())).thenReturn(testBook(id = 1))
    whenever(mockVerses.getVerses(any(), any(), any())).thenReturn(testVerses)
    val useCase = GetChapterUseCase(mockBooks, mockVerses)

    val result = useCase(1, 1, Language.RU)

    verify(mockVerses).getVerses(1, 1, Language.RU)
}

// GOOD: Hand-written fake
class FakeBookRepository(private vararg val books: Book) : BookRepository {
    override suspend fun getBookById(bookId: Int): Book? = books.find { it.id == bookId }
}

class FakeVerseRepository : VerseRepository {
    private val verses = mutableMapOf<Triple<Int, Int, Language>, List<Verse>>()
    private var shouldFail = false

    fun setVerses(bookId: Int, chapter: Int, language: Language, data: List<Verse>) {
        verses[Triple(bookId, chapter, language)] = data
    }

    fun setShouldFail(fail: Boolean) {
        shouldFail = fail
    }

    override suspend fun getVerses(
        bookId: Int,
        chapter: Int,
        language: Language
    ): List<Verse> {
        if (shouldFail) throw StorageException("DB error", IllegalStateException())
        return verses[Triple(bookId, chapter, language)].orEmpty()
    }
}

@Test
fun `returns verses from repository`() {
    // Arrange
    val bookRepository = FakeBookRepository(testBook(id = 1))
    val verseRepository = FakeVerseRepository()
    verseRepository.setVerses(1, 1, Language.RU, testVerses)
    val useCase = GetChapterUseCase(bookRepository, verseRepository)

    // Act
    val result = runBlocking { useCase(1, 1, Language.RU) }

    // Assert
    assertEquals(GetChapterResult.Verses(testVerses), result)
}
```

## Example 7

```kotlin
// Location: composeApp/src/commonTest/kotlin/.../feature/{name}/domain/

class GetChapterUseCaseTest {
    private val bookRepository = FakeBookRepository(testBook(id = 1, chapterCount = 50))
    private val verseRepository = FakeVerseRepository()
    private val useCase = GetChapterUseCase(bookRepository, verseRepository)

    @Test
    fun `returns verses for valid chapter`() {
        // Arrange
        verseRepository.setVerses(1, 1, Language.RU, testVerses)

        // Act
        val result = runBlocking { useCase(1, 1, Language.RU) }

        // Assert
        assertEquals(GetChapterResult.Verses(testVerses), result)
    }

    @Test
    fun `returns book not found when book does not exist`() {
        // Act
        val result = runBlocking { useCase(999, 1, Language.RU) }

        // Assert
        assertEquals(GetChapterResult.BookNotFound(bookId = 999), result)
    }

    @Test
    fun `returns chapter out of range when book has fewer chapters`() {
        // Act
        val result = runBlocking { useCase(1, 51, Language.RU) }

        // Assert
        assertEquals(GetChapterResult.ChapterOutOfRange(chapter = 51, chapterCount = 50), result)
    }
}
```

## Example 8

```kotlin
// Location: composeApp/src/androidHostTest/kotlin/.../feature/{name}/data/ — JdbcSqliteDriver
// runs on the JVM only; a test shared with iOS takes its driver from an expect function instead

class DatabaseVerseRepositoryTest {
    private lateinit var db: BibleDatabase
    private lateinit var repository: DatabaseVerseRepository

    @BeforeTest
    fun setup() {
        val driver = JdbcSqliteDriver(JdbcSqliteDriver.IN_MEMORY)
        BibleDatabase.Schema.create(driver)
        db = BibleDatabase(driver)
        insertTestData(db)
        repository = DatabaseVerseRepository(db)
    }

    @Test
    fun `returns verses ordered by id`() = runTest {
        // Act
        val verses = repository.getVerses(bookId = 1, chapter = 1, Language.RU)

        // Assert
        assertEquals(listOf(1L, 2L, 3L), verses.map { it.id })
    }
}
```

## Example 9

```kotlin
// Location: composeApp/src/commonTest/kotlin/.../feature/{name}/presentation/

class ReaderViewModelTest {
    private val bookRepository = FakeBookRepository(testBook(id = 1))
    private val verseRepository = FakeVerseRepository()
    private val useCase = GetChapterUseCase(bookRepository, verseRepository)

    @Test
    fun `emits loading then success on chapter load`() = runTest {
        // Arrange
        verseRepository.setVerses(1, 1, Language.RU, testVerses)
        val viewModel = ReaderViewModel(useCase, StandardTestDispatcher(testScheduler))

        viewModel.state.test {
            val initial = awaitItem()

            // Act
            viewModel.onEvent(ReaderEvent.LoadChapter(1, 1))

            // Assert
            assertEquals(ReaderState(), initial)

            val loading = awaitItem()
            assertTrue(loading.isLoading)

            val success = awaitItem()
            assertFalse(success.isLoading)
            assertEquals(testVerses, success.verses)
        }
    }

    @Test
    fun `emits loading then error when storage fails`() = runTest {
        // Arrange
        verseRepository.setShouldFail(true)
        val viewModel = ReaderViewModel(useCase, StandardTestDispatcher(testScheduler))

        viewModel.state.test {
            skipItems(1)

            // Act
            viewModel.onEvent(ReaderEvent.LoadChapter(1, 1))

            // Assert
            assertTrue(awaitItem().isLoading)

            val failed = awaitItem()
            assertFalse(failed.isLoading)
            assertNotNull(failed.error)
        }
    }
}
```

## Example 10

```kotlin
// BAD: Collecting flow manually with timeouts; the fixed delay makes the timing fragile
@Test
fun `state updates`() = runTest {
    val states = mutableListOf<State>()
    val job = launch { viewModel.state.collect { states.add(it) } }
    viewModel.onEvent(SomeEvent)
    delay(100)
    assertEquals(2, states.size)
    job.cancel()
}

// GOOD: Turbine provides deterministic assertions
@Test
fun `state updates on event`() = runTest {
    // Arrange
    viewModel.state.test {
        val initial = awaitItem()

        // Act
        viewModel.onEvent(SomeEvent)

        // Assert
        assertEquals(InitialState, initial)
        assertEquals(UpdatedState, awaitItem())

        cancelAndConsumeRemainingEvents()
    }
}
```

## Example 11

```kotlin
// BAD: Using real dispatchers in tests: MyViewModel uses Dispatchers.Main,
// and the test waits a fixed delay and hopes the work is done
@Test
fun `loads data`() = runBlocking {
    val viewModel = MyViewModel(useCase)
    delay(1000)
    assertEquals(expected, viewModel.state.value)
}

// GOOD: Injectable test dispatcher
@Test
fun `loads data`() = runTest {
    // Arrange
    val viewModel = MyViewModel(useCase, StandardTestDispatcher(testScheduler))

    // Act
    viewModel.loadData()
    advanceUntilIdle()

    // Assert
    assertEquals(expected, viewModel.state.value)
}
```

## Example 12

```kotlin
// BAD: Constructing test data inline (verbose, repetitive)
@Test
fun `test one`() {
    val verse = Verse(1L, 1, 1, 1, "text", "n1", "")
    // ...
}

@Test
fun `test two`() {
    val verse = Verse(2L, 1, 1, 2, "other text", "n2", "")
    // ...
}

// GOOD: Factory function with sensible defaults
fun testVerse(
    id: Long = 1L,
    bookId: Int = 1,
    chapter: Int = 1,
    verseNumber: Int = 1,
    text: String = "Test verse text",
    alignId: String = "n$verseNumber",
    cssClass: String = ""
) = Verse(id, bookId, chapter, verseNumber, text, alignId, cssClass)

@Test
fun `test with defaults`() {
    // Arrange
    val verse = testVerse()

    // Act
    // ...

    // Assert
    // ...
}

@Test
fun `test with specific field`() {
    // Arrange
    val verse = testVerse(text = "Custom text", cssClass = "red")

    // Act
    // ...

    // Assert
    // ...
}
```

## Example 13

```
// BAD: One monolithic class with MARK sections
BibleUITests.swift        // App launch + search + language switching + navigation

// GOOD: Separate class per flow
AppLaunchUITests.swift    // App starts, shows expected initial state
ReaderUITests.swift       // Reader screen: language chips, search icon, book navigation
SearchScreenUITests.swift // Search flow: open, filter, close
```

## Example 14

```swift
// BAD: Testing individual elements in isolation
final class ButtonTests: XCTestCase {
    func test_menuButton_exists() { ... }
    func test_searchButton_exists() { ... }
    func test_languageButton_exists() { ... }
}

// GOOD: Testing a flow
final class ReaderUITests: XCTestCase {
    func test_launch_showsLanguageChips() { ... }
    func test_tapLanguageChip_switchesLanguage() { ... }
    func test_openDrawer_showsBookList() { ... }
}
```

## Example 15

```swift
final class SearchScreenUITests: XCTestCase {
    private func openSearch() {
        let searchButton = app.buttons["Search"]
        XCTAssertTrue(searchButton.waitForExistence(timeout: 10))
        searchButton.tap()
    }

    func test_openSearch_showsScopeChips() {
        // Act
        openSearch()

        // Assert
        XCTAssertTrue(app.buttons["All"].waitForExistence(timeout: 5))
    }
}
```

## Example 16

```kotlin
class ExpensiveIntegrationTest {
    companion object {
        private val lock = Any()
        private val lazyEngine by lazy { ExpensiveEngine() }
        @Volatile
        private var loaded = false

        @JvmStatic
        @AfterClass
        fun tearDown() {
            if (loaded) runBlocking { lazyEngine.close() }
        }
    }

    private fun sharedEngine(): ExpensiveEngine {
        assumeTrue("Engine unavailable", canCreateEngine())
        synchronized(lock) {
            if (!loaded) {
                runBlocking { lazyEngine.init() }
                loaded = true
            }
        }
        return lazyEngine
    }
}
```

## Example 17

```kotlin
@Test
fun `processes model output`() = runTest {
    // Arrange
    val modelPath = findModelPath()
    assumeTrue("Model file not found. Download to .models/model.gguf", modelPath != null)

    // Act
    // ...

    // Assert
    // ...
}
```
