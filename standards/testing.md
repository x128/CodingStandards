# Testing Standards

Standards for writing maintainable, reliable tests in Kotlin Multiplatform projects.

## Table of Contents
1. [Coverage Requirements](#coverage-requirements)
2. [Test File Conventions](#test-file-conventions)
3. [Test Naming](#test-naming)
4. [Test Structure](#test-structure)
5. [Test Independence](#test-independence)
6. [Fakes Over Mocks](#fakes-over-mocks)
7. [Per-Layer Testing](#per-layer-testing)
8. [Flow & ViewModel Testing](#flow--viewmodel-testing)
9. [Test Data](#test-data)
10. [What Not to Test](#what-not-to-test)
11. [Shared Expensive Resources](#shared-expensive-resources)
12. [External Dependencies](#external-dependencies)

---

## Coverage Requirements

Every feature requires tests at all pyramid levels:

| Level | What | Examples |
|---|---|---|
| Unit | Individual components in isolation | Use cases, ViewModels, mappers |
| Integration | Components working together | Repository + real DB, use case + repository, ViewModel + use case |
| End-to-end | Complete user scenarios | Opening a chapter, switching language |

Every platform the app runs on must have end-to-end tests covering general user scenarios.

A new test is seen failing once: break the code it covers, run it, put the code back. A test that
passes with its code broken checks nothing.

See [kotlin-multiplatform.md](kotlin-multiplatform.md) for test locations, runners, and
platform-specific frameworks.

---

## Test File Conventions

- Test class naming: `{ClassUnderTest}Test`; a test class split by fixture or behaviour is
  `{ClassUnderTest}{FixtureOrBehaviour}Test`, for example `ReaderViewModelStorageFailureTest`
- Fakes: `private class Fake{Interface}` defined inside test files
- Factory functions: `private fun test{Entity}()` with sensible defaults (see [Test
  Data](#test-data))
- A test class is split by its fixture or by the behaviour it tests, never by its number of lines. A
  test class that needs a large setup points at a class under test that does too much.
- A test has no branches and no loops. Its only comments are the markers of its parts, `// Arrange`,
  `// Act`, `// Assert` or `// Given`, `// When`, `// Then`; everything else it has to say goes into
  its name, its helpers and its assertions.

---

## Test Naming

Every test name must follow the pattern: **action [condition] → result**. A test that pins a reason
or a source ends with it: `→ result because reason`, with no comma — Kotlin/Native refuses one in a
backtick name (kotlin-multiplatform.md). Android device tests (`androidTest`) of an app whose
`minSdk` is below 30 put underscores for the spaces: D8 refuses a space in a method name before
DEX 040.

### Kotlin (backtick names)

(example 1 in [examples/testing.md](examples/testing.md))

### Swift (underscore-separated)

Format: `test_action_result[_whenCondition][_becauseReason]`

(example 2 in [examples/testing.md](examples/testing.md))

---

## Test Structure

### Arrange-Act-Assert (AAA)

A test has its sections in this order, each opened by its marker: `// Arrange`, `// Act`,
`// Assert`; a test with nothing to arrange has no `// Arrange`. `// Given`, `// When`, `// Then`
mark the same sections; a project keeps to one set.

(example 3 in [examples/testing.md](examples/testing.md))

### One Concept Per Test

Multiple assertions are fine if they test the same behavior. Different behaviors need different
tests.

(example 4 in [examples/testing.md](examples/testing.md))

---

## Test Independence

Each test creates its own data and has no shared mutable state.

(example 5 in [examples/testing.md](examples/testing.md))

---

## Fakes Over Mocks

Use hand-written fakes instead of mocking frameworks. Fakes are simpler, more readable, and work
across KMP platforms.

(example 6 in [examples/testing.md](examples/testing.md))

---

## Per-Layer Testing

### Domain Layer (Unit Tests)

Pure Kotlin, no platform dependencies. Test use cases with fakes.

(example 7 in [examples/testing.md](examples/testing.md))

### Data Layer (Integration Tests)

Test with real database (in-memory SQLite). Verify SQL queries and mapping.

(example 8 in [examples/testing.md](examples/testing.md))

### Presentation Layer (ViewModel Tests)

Test state transitions using Turbine for Flow assertions. The ViewModel is the place that catches
`StorageException`, so its tests cover that path.

(example 9 in [examples/testing.md](examples/testing.md))

---

## Flow & ViewModel Testing

### Use Turbine for StateFlow Testing

(example 10 in [examples/testing.md](examples/testing.md))

### Use StandardTestDispatcher for Coroutine Control

(example 11 in [examples/testing.md](examples/testing.md))

---

## Test Data

### Use Factory Functions for Test Objects

(example 12 in [examples/testing.md](examples/testing.md))

---

## UI Test Organization

### One Test Class Per App Flow

Each UI test class covers a single user-facing flow or concept. Class naming: `{Flow}UITests`.

(example 13 in [examples/testing.md](examples/testing.md))

### What Each Class Should Cover

Each class tests the **end-to-end behavior** of one flow — not individual UI elements in isolation.
Tests within a class share setup (e.g., navigating to a specific screen) and test meaningful user
interactions.

(example 14 in [examples/testing.md](examples/testing.md))

### Shared Navigation Helpers

Extract repeated navigation steps into `private` helper methods within the test class.

(example 15 in [examples/testing.md](examples/testing.md))

---

## What Not to Test

- Data classes (auto-generated equals/hashCode/copy)
- Enum values
- Direct delegation (a function that just calls another function)
- Framework code (Compose UI rendering, Koin module wiring). A composable that makes decisions of
  its own is covered by a UI test, or its CRAP exception is recorded in the requirements
  (clean-code.md, "One Thing per Function")
- Third-party library behavior

Focus testing effort on:
- Business logic (use cases and entities)
- Data mapping and SQL queries (repositories)
- State transitions (ViewModels)
- Edge cases and error paths
- Custom parsers and converters

---

## Shared Expensive Resources

Some integration tests need a resource that is slow to create (native engine, database connection
pool, ML model). Load it once in a companion object and share across tests.

### Thread-Safe Lazy Init Pattern (JVM)

Examples use JUnit 4 annotations (`@AfterClass`). For JUnit 5, replace with `@AfterAll` (still needs
`@JvmStatic`).

(example 16 in [examples/testing.md](examples/testing.md))

Key points:
- `@Volatile` on the flag — visible across threads
- Dedicated `lock` object — decouples locking from the lazy delegate
- `synchronized` around check-then-act — prevents double init
- `sharedEngine()` is not `suspend` — callers wrap in `runBlocking` or `runTest` themselves
- `@AfterClass` for cleanup — runs after all tests in the class
- `assumeTrue` to skip gracefully when the resource is unavailable

> **KMP note:** `synchronized` is JVM-only. For multiplatform test code, use
> `kotlinx.coroutines.sync.Mutex` with a `suspend fun` instead. The pattern above targets
> `desktopTest` / `jvmTest` source sets.

### When to share vs isolate

| Scenario | Strategy |
|---|---|
| Read-only resource (ML model, immutable DB) | Share in companion object |
| Mutable state (writable DB, stateful service) | Fresh instance per test |
| Expensive + mutable | Share resource, reset state in `@Before` |

---

## External Dependencies

Tests that require files or services not in version control (model files, API keys, external
databases) must skip gracefully — never fail CI because a resource is absent.

### Pattern: assumeTrue for Optional Resources

When the model file is missing, `assumeTrue` skips the test; the Act and Assert sections run only
when the model is present.

(example 17 in [examples/testing.md](examples/testing.md))

### Conventions

- Place optional test resources in a gitignored directory (e.g., `.models/`)
- Extract resource discovery into a shared helper (e.g., `findModelPath()`)
- Use `assumeTrue` (available in both JUnit 4 and JUnit 5) — test reports as *skipped*, not *failed*
- Include a helpful message telling the developer how to obtain the resource
- Never let a missing optional resource break `./gradlew check`

---

## Summary Checklist

The rules in short: [checklists/testing.md](checklists/testing.md).

