# Kotlin: the rules in short

Each line is a rule of [kotlin.md](../kotlin.md) in one sentence. Read the guide's section when a
line here is not clear, or when a review points at it. Check each line before a commit.

### Naming
- [ ] Variables describe their content
- [ ] Functions describe their action
- [ ] Booleans have verb prefixes (is/has/can/should)
- [ ] No abbreviations or single-letter names (except `i` in loops, `it` in lambdas)

### Functions
- [ ] Each function does one thing
- [ ] CRAP score 8 or below, or a recorded exception (see clean-code.md, "One Thing per Function")
- [ ] Max 3 parameters (use data class for more)
- [ ] Max 3 nesting levels

### Classes
- [ ] Single responsibility
- [ ] Dependencies injected via constructor
- [ ] State is immutable where possible
- [ ] One reason to change; its fields are used by most of its functions

### Safety
- [ ] No `!!` operators
- [ ] No mutable public properties
- [ ] Named outcomes are returned: the use case's own sealed type, or the value itself when there is
      one outcome; no `kotlin.Result` for outcomes
- [ ] No generic exception catching: never `Exception` or `Throwable`
- [ ] A repository implementation catches only its library's exception types, never `Exception`,
      `Throwable` or `CancellationException`, and throws `StorageException`
- [ ] Only the ViewModel that starts the use case catches `StorageException`; no `runCatching` in
      `suspend` functions

### Async
- [ ] Uses structured concurrency
- [ ] No GlobalScope
- [ ] Dispatchers are injectable

### Tests
- [ ] Descriptive names
- [ ] Independent (no shared mutable state)
- [ ] Clear AAA structure
