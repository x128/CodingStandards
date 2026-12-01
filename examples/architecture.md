# Examples of architecture.md

The examples that the rules of [architecture.md](../architecture.md) point at, by number.

## Example 1

```
┌─────────────────────────┐
│   Presentation          │  Compose screens, ViewModels, UI state
│   depends on: Domain    │
├─────────────────────────┤
│   Domain (App Logic)    │  Use cases, entities, repository interfaces
│   depends on: nothing   │
├─────────────────────────┤
│   Data                  │  Repository implementations, DB, API, preferences
│   depends on: Domain    │
└─────────────────────────┘
```

## Example 2

```kotlin
// BAD: UI layer directly accesses database
@Composable
fun ReaderScreen(db: BibleDatabase) {
    val verses = db.verseQueries.selectByChapter(1, 1).executeAsList()
    LazyColumn { items(verses) { VerseText(it) } }
}

// BAD: Domain depends on framework types (BibleDatabase is a SQLDelight type)
class GetChapterUseCase(private val db: BibleDatabase)

// GOOD: Domain defines interface, Data implements
// Domain layer
interface VerseRepository {
    suspend fun getVerses(bookId: Int, chapter: Int, language: Language): List<Verse>
}

// Data layer
class DatabaseVerseRepository(private val db: BibleDatabase) : VerseRepository {
    override suspend fun getVerses(bookId: Int, chapter: Int, language: Language): List<Verse> =
        storageCall("Cannot read verses") {
            val rows = when (language) {
                Language.RU -> db.verseQueries.selectRussianVerses(bookId, chapter)
                Language.CS -> db.verseQueries.selectChurchSlavonicVerses(bookId, chapter)
                Language.EL -> db.verseQueries.selectGreekVerses(bookId, chapter)
            }
            rows.executeAsList().map { it.toDomainVerse() }
        }
}

// Domain layer: the use case depends on the interfaces only
class GetChapterUseCase(
    private val bookRepository: BookRepository,
    private val verseRepository: VerseRepository
)
```

## Example 3

```
// BAD: Organized by layer (everything in one place)
domain/
  GetChapterUseCase.kt
  SearchBibleUseCase.kt
  GetBooksUseCase.kt
data/
  DatabaseVerseRepository.kt
  DatabaseSearchRepository.kt
  DatabaseBookRepository.kt
presentation/
  ReaderViewModel.kt
  SearchViewModel.kt
  BookListViewModel.kt

// GOOD: Organized by feature, layered within
core/
  database/           # Shared DB infrastructure
  model/              # Shared domain entities
  text/               # Shared text parsing
  preferences/        # Shared preferences
  di/CoreModule.kt

feature/
  reader/
    domain/
      GetChapterUseCase.kt
      GetChapterResult.kt
      VerseRepository.kt           # Interface
    data/
      DatabaseVerseRepository.kt   # Implementation
    presentation/
      ReaderViewModel.kt
      ReaderState.kt
      ReaderEvent.kt
      ReaderScreen.kt
      component/
        VerseText.kt
    di/ReaderModule.kt

  search/
    domain/
      SearchBibleUseCase.kt
      SearchRepository.kt
    data/
      DatabaseSearchRepository.kt
    presentation/
      SearchViewModel.kt
      SearchState.kt
      SearchEvent.kt
      SearchScreen.kt
    di/SearchModule.kt
```

## Example 4

```
Get a chapter
Input:   the book id, the chapter, the language
Output:  the verses of the chapter; or book not found; or chapter out of range
Rules:   1. Get the book. If there is none: book not found.
         2. Check that the book has this chapter. If not: chapter out of range.
         3. Get the verses of the chapter in this language.
```

## Example 5

```kotlin
// BAD: rules 1 and 2 of the text are missing
class GetChapterUseCase(private val verseRepository: VerseRepository) {
    suspend operator fun invoke(bookId: Int, chapter: Int, language: Language) =
        verseRepository.getVerses(bookId, chapter, language)
}

// GOOD: the name, the input, the output and the rules of the text
data class Book(val id: Int, val chapterCount: Int) {
    fun hasChapter(chapter: Int) = chapter in 1..chapterCount
}

interface BookRepository {
    suspend fun getBookById(bookId: Int): Book?
}

interface VerseRepository {
    suspend fun getVerses(bookId: Int, chapter: Int, language: Language): List<Verse>
}

sealed interface GetChapterResult {
    data class Verses(val verses: List<Verse>) : GetChapterResult
    data class BookNotFound(val bookId: Int) : GetChapterResult
    data class ChapterOutOfRange(val chapter: Int, val chapterCount: Int) : GetChapterResult
}

class GetChapterUseCase(
    private val bookRepository: BookRepository,
    private val verseRepository: VerseRepository
) {
    suspend operator fun invoke(bookId: Int, chapter: Int, language: Language): GetChapterResult {
        val book = bookRepository.getBookById(bookId)
            ?: return GetChapterResult.BookNotFound(bookId)
        if (!book.hasChapter(chapter)) {
            return GetChapterResult.ChapterOutOfRange(chapter, book.chapterCount)
        }
        return GetChapterResult.Verses(verseRepository.getVerses(bookId, chapter, language))
    }
}
```

## Example 6

```kotlin
// BAD: the rule of the book is copied into each use case that asks
if (book.status == BookStatus.Downloading) return AddBookmarkResult.BookIsDownloading
if (book.status == BookStatus.Removed) return AddBookmarkResult.BookIsRemoved

// GOOD: the rule and its refusal are written once, with the book
enum class NoteRefusal { BookIsDownloading, BookIsRemoved }

data class Book(val id: Int, val chapterCount: Int, val status: BookStatus) {
    fun refusalOfNotes(): NoteRefusal? = when (status) {
        BookStatus.Available -> null
        BookStatus.Downloading -> NoteRefusal.BookIsDownloading
        BookStatus.Removed -> NoteRefusal.BookIsRemoved
    }
}

sealed interface AddBookmarkResult {
    data object Added : AddBookmarkResult
    data class NotAllowed(val refusal: NoteRefusal) : AddBookmarkResult
    data class BookNotFound(val bookId: Int) : AddBookmarkResult
}

class AddBookmarkUseCase(
    private val bookRepository: BookRepository,
    private val bookmarkRepository: BookmarkRepository
) {
    suspend operator fun invoke(bookId: Int, chapter: Int, verse: Int): AddBookmarkResult {
        val book = bookRepository.getBookById(bookId) ?: return AddBookmarkResult.BookNotFound(bookId)
        book.refusalOfNotes()?.let { return AddBookmarkResult.NotAllowed(it) }
        bookmarkRepository.addBookmark(bookId, chapter, verse)
        return AddBookmarkResult.Added
    }
}
```

## Example 7

```kotlin
typealias GetBookById = suspend (bookId: Int) -> Book?
typealias GetVerses = suspend (bookId: Int, chapter: Int, language: Language) -> List<Verse>
typealias GetChapter = suspend (bookId: Int, chapter: Int, language: Language) -> GetChapterResult

// What the use case needs from outside is passed in first;
// the function that comes back is the use case
fun getChapterWith(
    getBookById: GetBookById,
    getVerses: GetVerses
): GetChapter = { bookId, chapter, language ->
    val book = getBookById(bookId)
    when {
        book == null -> GetChapterResult.BookNotFound(bookId)
        !book.hasChapter(chapter) -> GetChapterResult.ChapterOutOfRange(chapter, book.chapterCount)
        else -> GetChapterResult.Verses(getVerses(bookId, chapter, language))
    }
}
```

## Example 8

```swift
enum GetChapterResult {
    case verses([Verse])
    case bookNotFound(bookId: Int)
    case chapterOutOfRange(chapter: Int, chapterCount: Int)
}

protocol BookRepository {
    func book(id: Int) -> Future<Book?, Error>
}

protocol VerseRepository {
    func verses(bookId: Int, chapter: Int, language: Language) -> Future<[Verse], Error>
}

struct GetChapter {
    let bookRepository: BookRepository
    let verseRepository: VerseRepository

    func callAsFunction(
        bookId: Int,
        chapter: Int,
        language: Language
    ) -> AnyPublisher<GetChapterResult, Error> {
        Deferred { bookRepository.book(id: bookId) }
            .flatMap { book -> AnyPublisher<GetChapterResult, Error> in
                guard let book else {
                    return result(.bookNotFound(bookId: bookId))
                }
                guard book.hasChapter(chapter) else {
                    return result(
                        .chapterOutOfRange(chapter: chapter, chapterCount: book.chapterCount)
                    )
                }
                return verseRepository.verses(bookId: bookId, chapter: chapter, language: language)
                    .map(GetChapterResult.verses)
                    .eraseToAnyPublisher()
            }
            .eraseToAnyPublisher()
    }

    private func result(_ result: GetChapterResult) -> AnyPublisher<GetChapterResult, Error> {
        Just(result).setFailureType(to: Error.self).eraseToAnyPublisher()
    }
}
```

## Example 9

```kotlin
// BAD: Use case depends on another use case
class SelectChapterUseCase(
    private val getChapter: GetChapterUseCase,
    private val getBookGroups: GetBookGroupsUseCase
) {
    suspend operator fun invoke(bookId: Int, chapter: Int, language: Language): GetChapterResult {
        val groups = getBookGroups()
        val book = groups.flatMap { it.books }.find { it.id == bookId }
            ?: return GetChapterResult.BookNotFound(bookId)
        return getChapter(book.id, chapter, language)
    }
}

// BAD: Use case depends on framework type (BibleDatabase is a SQLDelight type)
class GetChapterUseCase(
    private val db: BibleDatabase
)

// BAD: Use case has state or side effects beyond repository calls:
// lastBookId is state, and invoke writes it as a side effect
class GetChapterUseCase(
    private val bookRepository: BookRepository,
    private val verseRepository: VerseRepository
) {
    private var lastBookId: Int = 0

    suspend operator fun invoke(bookId: Int, chapter: Int, language: Language): GetChapterResult {
        lastBookId = bookId
        val book = bookRepository.getBookById(bookId)
            ?: return GetChapterResult.BookNotFound(bookId)
        if (!book.hasChapter(chapter)) {
            return GetChapterResult.ChapterOutOfRange(chapter, book.chapterCount)
        }
        return GetChapterResult.Verses(verseRepository.getVerses(bookId, chapter, language))
    }
}

// GOOD: Use case depends only on what the domain layer declares, is stateless
class GetChapterUseCase(
    private val bookRepository: BookRepository,
    private val verseRepository: VerseRepository
) {
    suspend operator fun invoke(bookId: Int, chapter: Int, language: Language): GetChapterResult {
        val book = bookRepository.getBookById(bookId)
            ?: return GetChapterResult.BookNotFound(bookId)
        if (!book.hasChapter(chapter)) {
            return GetChapterResult.ChapterOutOfRange(chapter, book.chapterCount)
        }
        return GetChapterResult.Verses(verseRepository.getVerses(bookId, chapter, language))
    }
}
```

## Example 10

```kotlin
// BAD: Business logic in ViewModel:
// it validates that the book exists and that the chapter is in range
class ReaderViewModel(
    private val bookRepository: BookRepository,
    private val verseRepository: VerseRepository
) : ViewModel() {
    private fun loadChapter(bookId: Int, chapter: Int) {
        viewModelScope.launch {
            val book = bookRepository.getBookById(bookId)
            if (book == null) {
                _state.update { it.copy(error = "Book not found") }
                return@launch
            }
            if (chapter < 1 || chapter > book.chapterCount) {
                _state.update { it.copy(error = "Invalid chapter") }
                return@launch
            }
            val verses = verseRepository.getVerses(bookId, chapter, state.value.language)
            _state.update { it.copy(verses = verses) }
        }
    }
}

// GOOD: ViewModel delegates to use case, only maps result to state
class ReaderViewModel(private val getChapter: GetChapterUseCase) : ViewModel() {
    private fun loadChapter(bookId: Int, chapter: Int) {
        viewModelScope.launchCatchingStorage(
            onStorageFailure = { showError("Could not load the chapter") }
        ) {
            _state.update { it.copy(isLoading = true) }
            show(getChapter(bookId, chapter, _state.value.language))
        }
    }

    private fun show(result: GetChapterResult) = when (result) {
        is GetChapterResult.Verses -> _state.update { it.copy(verses = result.verses, isLoading = false) }
        is GetChapterResult.BookNotFound -> showError("Book not found")
        is GetChapterResult.ChapterOutOfRange -> showError("Invalid chapter")
    }

    private fun showError(message: String) = _state.update { it.copy(error = message, isLoading = false) }
}
```

## Example 11

```kotlin
// BAD: Domain entity with framework annotations
@Entity(tableName = "verses")
data class Verse(
    @PrimaryKey val id: Long,
    @ColumnInfo(name = "book_id") val bookId: Int,
    // ...
)

// BAD: @Serializable couples domain to serialization format
@Serializable
data class Zone(val id: String, val type: ZoneType, ...)

// GOOD: Plain domain class + separate DTO at boundary
data class Zone(val id: ZoneId, val type: ZoneType, ...)

// DTO (data/serialization layer)
@Serializable
data class ZoneDto(val id: String, val type: String, ...)
fun Zone.toDto() = ZoneDto(id.value, type.name, ...)
fun ZoneDto.toDomain() = Zone(ZoneId(id), ZoneType.valueOf(type), ...)
```

## Example 12

```kotlin
// Domain layer - interface
interface BookRepository {
    suspend fun getAllBooks(): List<Book>
    suspend fun getBooksByGroup(groupId: Int): List<Book>
    suspend fun getBookById(bookId: Int): Book?
}

// Data layer - implementation with DB mapping
class DatabaseBookRepository(
    private val bookQueries: BookQueries
) : BookRepository {

    override suspend fun getAllBooks(): List<Book> = books(bookQueries.selectAll())
    override suspend fun getBooksByGroup(groupId: Int): List<Book> = books(bookQueries.selectByGroup(groupId))
    override suspend fun getBookById(bookId: Int): Book? = books(bookQueries.selectById(bookId)).firstOrNull()

    private fun books(query: Query<BooksRow>): List<Book> =
        storageCall("Cannot read books") { query.executeAsList().map { it.toDomain() } }

    private fun BooksRow.toDomain() = Book(
        id = id.toInt(),
        nameRu = name_ru,
        shortEn = ShortEN,
        groupId = group_.toInt(),
        chapterCount = NChapters.toInt()
    )
}
```

## Example 13

```kotlin
// BAD: Leaking DB model to domain: getVerses returns SelectRussianVerses, a DB type
interface VerseRepository {
    suspend fun getVerses(bookId: Int, chapter: Int, language: Language): List<SelectRussianVerses>
}

class DatabaseVerseRepository(private val db: BibleDatabase) : VerseRepository {
    override suspend fun getVerses(
        bookId: Int,
        chapter: Int,
        language: Language
    ): List<SelectRussianVerses> = storageCall("Cannot read verses") {
        db.verseQueries.selectRussianVerses(bookId, chapter).executeAsList()
    }
}

// GOOD: Map to domain model
class DatabaseVerseRepository(private val db: BibleDatabase) : VerseRepository {
    override suspend fun getVerses(
        bookId: Int,
        chapter: Int,
        language: Language
    ): List<Verse> = storageCall("Cannot read verses") {
        val rows = when (language) {
            Language.RU -> db.verseQueries.selectRussianVerses(bookId, chapter)
            Language.CS -> db.verseQueries.selectChurchSlavonicVerses(bookId, chapter)
            Language.EL -> db.verseQueries.selectGreekVerses(bookId, chapter)
        }
        rows.executeAsList().map { it.toDomainVerse() }
    }
}
```

## Example 14

```kotlin
// BAD: God ViewModel that owns unrelated concerns
class MainViewModel(...) : ViewModel() {
    data class State(
        // Reading concern
        val book: Book? = null,
        val chapter: Int = 1,
        val verses: List<Verse> = emptyList(),
        // Navigation concern — independent state lifecycle
        val isDrawerOpen: Boolean = false,
        val groups: List<BookGroup> = emptyList(),
        val expandedBookId: Int? = null,
    )
    // 20 methods managing all of the above = god object
}

// GOOD: Separate ViewModels per concern, screen coordinates between them
class ReaderViewModel(private val getChapter: GetChapterUseCase) : ViewModel() {
    // Reading concern: book, chapter, language, verses, loading, error
}

class DrawerViewModel(private val getBookGroups: GetBookGroupsUseCase) : ViewModel() {
    // Navigation concern: groups, selected group, expanded book, open/closed
}

@Composable
fun BibleScreen(
    readerViewModel: ReaderViewModel,
    drawerViewModel: DrawerViewModel
) {
    val readerState by readerViewModel.state.collectAsState()
    val drawerState by drawerViewModel.state.collectAsState()

    // Screen wires cross-concern communication via callbacks
    DrawerPanel(
        state = drawerState,
        onEvent = drawerViewModel::onEvent,
        onChapterSelected = { bookId, chapter ->
            readerViewModel.onEvent(ReaderEvent.LoadChapter(bookId, chapter))
        }
    )
    ReaderContent(state = readerState, onEvent = readerViewModel::onEvent)
}
```

## Example 15

```kotlin
// BAD: Container knows about domain
@Composable
fun AppDrawer(viewModel: DrawerViewModel) {
    val books = viewModel.books.collectAsState()
    ModalDrawerSheet {
        books.value.forEach { BookItem(it) }
    }
}

// GOOD: Container is a layout slot
@Composable
fun AppScaffold(
    drawerContent: @Composable () -> Unit,
    bottomBarContent: @Composable () -> Unit,
    content: @Composable () -> Unit
) {
    ModalNavigationDrawer(
        drawerContent = { ModalDrawerSheet { drawerContent() } }
    ) {
        Scaffold(bottomBar = { bottomBarContent() }) { content() }
    }
}
```

## Example 16

```kotlin
data class ReaderState(
    val book: Book? = null,
    val chapter: Int = 1,
    val language: Language = Language.RU,
    val verses: List<Verse> = emptyList(),
    val isLoading: Boolean = false,
    val error: String? = null
)

sealed interface ReaderEvent {
    data class LoadChapter(val bookId: Int, val chapter: Int) : ReaderEvent
    data class ChangeLanguage(val language: Language) : ReaderEvent
    data class ChangeChapter(val chapter: Int) : ReaderEvent
}

class ReaderViewModel(
    private val getChapterUseCase: GetChapterUseCase,
    private val dispatcher: CoroutineDispatcher
) : ViewModel() {

    private val _state = MutableStateFlow(ReaderState())
    val state: StateFlow<ReaderState> = _state.asStateFlow()

    fun onEvent(event: ReaderEvent) {
        when (event) {
            is ReaderEvent.LoadChapter -> loadChapter(event.bookId, event.chapter)
            is ReaderEvent.ChangeLanguage -> changeLanguage(event.language)
            is ReaderEvent.ChangeChapter -> changeChapter(event.chapter)
        }
    }

    private fun loadChapter(bookId: Int, chapter: Int) {
        viewModelScope.launchCatchingStorage(
            onStorageFailure = { showError("Could not load the chapter") },
            context = dispatcher
        ) {
            _state.update { it.copy(isLoading = true, error = null) }
            show(getChapterUseCase(bookId, chapter, _state.value.language))
        }
    }

    private fun show(result: GetChapterResult) = when (result) {
        is GetChapterResult.Verses -> _state.update { it.copy(verses = result.verses, isLoading = false) }
        is GetChapterResult.BookNotFound -> showError("Book not found")
        is GetChapterResult.ChapterOutOfRange ->
            showError("Chapter ${result.chapter} does not exist (max: ${result.chapterCount})")
    }

    private fun showError(message: String) = _state.update { it.copy(error = message, isLoading = false) }
}
```

## Example 17

```kotlin
// BAD: Logic and data access in Compose
@Composable
fun ReaderScreen(db: BibleDatabase) {
    var verses by remember { mutableStateOf(emptyList<Verse>()) }
    LaunchedEffect(Unit) {
        verses = db.verseQueries.select(1, 1).executeAsList()
    }
}

// GOOD: Screen observes state, delegates events; ReaderContent is pure UI rendering from state
@Composable
fun ReaderScreen(viewModel: ReaderViewModel) {
    val state by viewModel.state.collectAsState()

    ReaderContent(
        state = state,
        onEvent = viewModel::onEvent
    )
}

@Composable
private fun ReaderContent(
    state: ReaderState,
    onEvent: (ReaderEvent) -> Unit
) {
    if (state.isLoading) {
        CircularProgressIndicator()
    } else {
        LazyColumn {
            items(state.verses) { verse ->
                VerseText(verse = verse)
            }
        }
    }
}
```

## Example 18

```kotlin
// BAD: "Open or closed kitchen?" as a text field —
// user types "open", "yes", "the first one", "doesn't matter"…
// now you need a parser to map free text to two known options,
// and that parser is fragile, slow and ambiguous.
TextField(
    value = answer,
    onValueChange = { answer = it },
    label = { Text("Open or closed kitchen?") }
)
val style = llmParser.parseKitchenStyle(answer)

// GOOD: Known options presented directly — no parsing, no LLM
Row {
    Button(onClick = { onEvent(SetKitchenStyle(OPEN)) }) { Text("Open") }
    Button(onClick = { onEvent(SetKitchenStyle(CLOSED)) }) { Text("Closed") }
}
```

## Example 19

```kotlin
// BAD: One giant module
val appModule = module {
    single { DatabaseDriverFactory(get()).createDriver() }
    single { BibleDatabase(get()) }
    single<VerseRepository> { DatabaseVerseRepository(get()) }
    single<BookRepository> { DatabaseBookRepository(get<BibleDatabase>().bookQueries) }
    single<SearchRepository> { DatabaseSearchRepository(get()) }
    factory { GetChapterUseCase(get(), get()) }
    factory { SearchBibleUseCase(get()) }
    factory { GetBooksUseCase(get()) }
    factory { ReaderViewModel(get(), get()) }
    factory { SearchViewModel(get(), get()) }
    factory { BookListViewModel(get(), get()) }
}

// GOOD: Modular DI, with the feature modules aggregated in appModule
val coreModule = module {
    single { DatabaseDriverFactory(get()).createDriver() }
    single { BibleDatabase(get()) }
    single<CoroutineDispatcher>(named("io")) { Dispatchers.IO }
}

val readerModule = module {
    single<BookRepository> { DatabaseBookRepository(get<BibleDatabase>().bookQueries) }
    single<VerseRepository> { DatabaseVerseRepository(get()) }
    factory { GetChapterUseCase(get(), get()) }
    factory { ReaderViewModel(get(), get(named("io"))) }
}

val searchModule = module {
    single<SearchRepository> { DatabaseSearchRepository(get()) }
    factory { SearchBibleUseCase(get()) }
    factory { SearchViewModel(get(), get(named("io"))) }
}

val appModule = module {
    includes(coreModule, readerModule, searchModule)
}
```

## Example 20

```kotlin
single<VerseRepository> { DatabaseVerseRepository(get()) }
factory { GetChapterUseCase(get(), get()) }
factory { ReaderViewModel(get(), get(named("io"))) }
```

## Example 21

```kotlin
// BAD: one error type for the feature, returned in Result;
// runCatching in a suspend function would also catch CancellationException
sealed class ReaderError : Exception() {
    data class BookNotFound(val bookId: Int) : ReaderError()
}

interface BookRepository {
    suspend fun getBookById(bookId: Int): Result<Book>
}

class DatabaseBookRepository(private val bookQueries: BookQueries) : BookRepository {
    override suspend fun getBookById(bookId: Int): Result<Book> = runCatching {
        bookQueries.selectById(bookId).executeAsOneOrNull()?.toDomain()
            ?: throw ReaderError.BookNotFound(bookId)
    }
}

// GOOD: "there is none" is null;
// a database failure is thrown as StorageException with the original as its cause
// Domain layer
class StorageException(message: String, cause: Throwable) : Exception(message, cause)

// Data layer, commonMain
internal expect inline fun <T> storageCall(message: String, call: () -> T): T

class DatabaseBookRepository(private val bookQueries: BookQueries) : BookRepository {
    override suspend fun getBookById(bookId: Int): Book? = storageCall("Cannot read book $bookId") {
        bookQueries.selectById(bookId).executeAsOneOrNull()?.toDomain()
    }
}

// Data layer, androidMain
internal actual inline fun <T> storageCall(message: String, call: () -> T): T = try {
    call()
} catch (e: SQLiteException) {
    throw StorageException(message, e)
}

// Presentation layer: every ViewModel catches StorageException through this one function
fun CoroutineScope.launchCatchingStorage(
    onStorageFailure: () -> Unit,
    context: CoroutineContext = EmptyCoroutineContext,
    block: suspend CoroutineScope.() -> Unit
): Job = launch(context) {
    try {
        block()
    } catch (e: StorageException) {
        onStorageFailure()
    }
}
```

## Example 22

```kotlin
// BAD: String-based navigation with manual argument parsing
navController.navigate("reader/$bookId/$chapter")

// GOOD: Type-safe routes; navigate by adding one to the back stack
sealed interface Route {
    data object Library : Route
    data class Reader(val bookId: Int, val chapter: Int) : Route
}

@Composable
fun AppNavigation() {
    val backStack = remember { mutableStateListOf<Route>(Route.Library) }
    NavDisplay(
        backStack = backStack,
        onBack = { if (backStack.size > 1) backStack.removeAt(backStack.lastIndex) },
        entryProvider = entryProvider {
            entry<Route.Library> {
                LibraryScreen(
                    onOpenBook = { bookId -> backStack.add(Route.Reader(bookId, chapter = 1)) }
                )
            }
            entry<Route.Reader> { route ->
                ReaderScreen(bookId = route.bookId, chapter = route.chapter)
            }
        }
    )
}
```
