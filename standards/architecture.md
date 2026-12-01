# Architecture Standards

Standards for structuring Kotlin Multiplatform projects with Clean Architecture.

## Table of Contents
1. [Layer Separation](#layer-separation)
2. [Package Organization](#package-organization)
3. [Domain Layer](#domain-layer)
4. [Data Layer](#data-layer)
5. [Presentation Layer](#presentation-layer)
6. [Dependency Injection](#dependency-injection)
7. [Error Handling](#error-handling)
8. [Navigation](#navigation)

---

## Layer Separation

Three layers with strict dependency direction: Presentation -> Domain <- Data.

(example 1 in [examples/architecture.md](examples/architecture.md))

(example 2 in [examples/architecture.md](examples/architecture.md))

---

## Package Organization

Organize by feature first, then by layer within each feature.

(example 3 in [examples/architecture.md](examples/architecture.md))

### Naming Conventions

| Component | Pattern | Example |
|---|---|---|
| Use case | `{Verb}{Thing}UseCase` | `GetChapterUseCase` |
| Repository interface | `{Thing}Repository` | `VerseRepository` |
| Repository implementation | `{WhatMakesItThisOne}{Thing}Repository` | `DatabaseVerseRepository` |
| ViewModel | `{Feature}ViewModel` | `ReaderViewModel` |
| State | `{Feature}State` | `ReaderState` |
| Event | `{Feature}Event` | `ReaderEvent` |
| DI module | `{feature}Module` (top-level val) | `val readerModule` |
| SQLDelight | One `.sq` file per table | `ru.sq`, `books.sq` |

Use cases implement `operator fun invoke()` for clean call-site syntax.

---

## Domain Layer

The domain layer is the **stable center** of the application. Everything else depends on it; it
depends on nothing. All business logic lives here: what is checked, what is decided, and in what
order data is read and changed: a rule that is true of an entity whichever use case asks lives with
the entity, and application-specific rules live in use cases. This is the most important
architectural invariant: if business logic creeps into ViewModels or repositories, the architecture
is broken.

### Use Cases

#### Principles

These hold in any style of code: objects, functions, streams, state machines.

**What a use case is.** A use case holds application-specific business rules. It is described by its
input, its output, and the rules between them: what is checked, what is decided, and what is read
and changed, in what order. A rule that is true of an entity whichever use case asks is not in the
use case: it lives with the entities, and the use case calls it. What the rule answers, a refusal
included, is declared with the rule, so no use case decides it again. An entity knows no use case.

**What a use case knows.** A use case reaches other code only through what the domain layer
declares. It names no API of a screen, a database, a file system, a network or a platform.

**The form is free.** The same use case can be a class with one method, a function, a publisher or a
state machine. A change of form does not change its input, its output or its rules.

**Not a user action.** A use case is not a user action. A user action is a tap, or what a screen
sends when the user taps: something in presentation, a plain value with no check and no decision. It
may start a use case, and so may a timer or a background task. But use cases are not found by
counting buttons: several user actions can lead to one use case, one to several, and some to none.

**From requirements to code.** The requirements text of a use case has a name, an input, an output
and rules, in the words of the subject (book, chapter, verse). The code has the same four parts
under the same words. Every outcome that the text names, such as "book not found", has its own name
in what the use case gives back.

**Failures that the text does not name.** A failure that the text does not name, such as a disk that
cannot be read, is not an outcome of the use case. The use case makes no decision on it, does not
rename it and does not hide it. It may clean up; then it hands the cause on to the caller unchanged,
and the use case ends. Every form has to give such a failure a way to the caller. If the caller has
to tell it apart, the text names it first. Cancellation by the caller is not an outcome and not a
failure. The use case does not turn it into either: it may clean up, and it ends with no outcome.

**One use case or two.** A use case has its own input, its own output and its own rules. Two use
cases that look alike today stay two when they change for different reasons.

**A request with no rules.** A request can have nothing to check and nothing to decide: read the
list of books and show it. There are two ways to write it. The caller uses the interface that the
domain layer declares, and no use case is written. Or a use case is written whose body is that one
call, and the caller uses only use cases. Neither is wrong. A project picks one, records it in its
requirements, and follows it everywhere.

**Where a rule belongs.** To change a business rule, you edit domain code: a use case, an entity, or
another type or function of the domain layer. If you have to edit a screen, storage code or wiring
to change the rule itself, the rule is in the wrong place.

#### Implementation

In this standard a use case is a Kotlin class in the domain layer, `{Verb}{Thing}UseCase`, with one
public function, `operator fun invoke`. Each part of the requirements text becomes one part of the
class.

(example 4 in [examples/architecture.md](examples/architecture.md))

(example 5 in [examples/architecture.md](examples/architecture.md))

When the text names more than one outcome, each is a case of the use case's own sealed type. When it
names one, `invoke` returns that value itself. A failure that the text does not name leaves `invoke`
as an exception. Where Swift calls the use case, `invoke` is marked
`@Throws(StorageException::class, CancellationException::class)`: then a storage failure and a
cancellation reach Swift as errors, and a bug still ends the app. The compiler requires
`CancellationException` in the list of a `suspend` function. In Swift both arrive as an `NSError`
that holds the Kotlin exception in `userInfo["KotlinException"]`; swift.md, "Error Handling", shows
the one function that catches them.

A refusal that a rule of an entity gives, the same for every use case that asks, is declared once,
next to that rule, and the rule returns it. The sealed type of each use case that asks has one case
that carries it. A screen that switches a button off asks the same function, and presentation writes
the message of each refusal in one place. Such a type holds the answers of one rule; it is not a
type of errors of a feature.

(example 6 in [examples/architecture.md](examples/architecture.md))

A use case that gives values over time has an `invoke` that is not `suspend` and returns a `Flow`.
The outcomes that the text names are the values of the `Flow`. A failure that the text does not name
ends the `Flow` as an exception at the collector. `@Throws` on `invoke` does not cover this
exception, so Swift does not collect the `Flow` itself: Kotlin code collects it and catches the
exception.

The same use case in another style keeps its input, its output and its rules. The two forms below
only show this; code under this standard uses the class.

As a function:

(example 7 in [examples/architecture.md](examples/architecture.md))

As a Combine publisher in Swift. The outcomes that the text names are its `Output`; a failure that
the text does not name is its `Failure`:

(example 8 in [examples/architecture.md](examples/architecture.md))

### Use Case Independence

Use cases depend **only** on what the domain layer declares: entities and repository interfaces.
They never depend on ViewModels, UI types, framework classes, or other use cases. This makes them
independently testable and reusable.

(example 9 in [examples/architecture.md](examples/architecture.md))

### Business Logic Lives in the Domain Layer, Not ViewModels

If a ViewModel contains `if/when` logic beyond event dispatch and result-to-state mapping, that
logic belongs in the domain layer: in a use case or an entity.

(example 10 in [examples/architecture.md](examples/architecture.md))

### Domain Entities

Plain classes that hold their data and their own rules, with no framework dependencies — no
`@Entity`, `@Serializable`, or other annotations. When persistence or serialization is needed,
create DTO classes at the data/serialization boundary with `toDomain()` / `toDto()` mapping
functions. This protects domain evolution from breaking serialized data.

(example 11 in [examples/architecture.md](examples/architecture.md))

---

## Data Layer

### Repository Pattern

Repository interface lives in domain, implementation lives in data.

(example 12 in [examples/architecture.md](examples/architecture.md))

### Mapping

Map between DB/API models and domain models at the repository boundary.

(example 13 in [examples/architecture.md](examples/architecture.md))

---

## Presentation Layer

### ViewModel Discipline

ViewModels are **thin coordinators**. They receive events, call use cases, map results to UI state,
and catch `StorageException` to show a general error. That's it. For a request with nothing to check
and nothing to decide, a ViewModel calls a use case or the interface that the domain layer declares,
as the project's requirements record. A ViewModel with an `if` or a `when` that decides something
about the subject is a sign that business logic has leaked out of the domain layer.

### One ViewModel per Concern

Each independent concern gets its own ViewModel and state. Don't merge unrelated concerns into a
single ViewModel just because they appear on the same screen. A "concern" is a cohesive group of
state and behavior — reading Bible text is one concern, navigating books/chapters is another.
Composables within a concern share the same ViewModel; they don't each need their own.

(example 14 in [examples/architecture.md](examples/architecture.md))

### Dumb UI Containers

Layout containers (drawers, bottom bars, app bars, sheets) are pure slots. They accept content as
composable lambdas and know nothing about domain concepts.

(example 15 in [examples/architecture.md](examples/architecture.md))

### Unidirectional Data Flow (UDF)

Events flow up from UI, state flows down from ViewModel. The state is an immutable data class, the
events are a sealed interface, and the ViewModel processes events and emits state.

(example 16 in [examples/architecture.md](examples/architecture.md))

### Compose Screen

Screen observes state and sends events. No business logic in Compose.

(example 17 in [examples/architecture.md](examples/architecture.md))

### Structured Controls vs LLM Parsing

Two approaches to capturing user input:

**Structured controls** (buttons, sliders, dropdowns, toggles, editable lists) — use when the input
domain is known at design time. The control constrains valid inputs directly — no parsing needed, no
ambiguity possible.

**LLM parsing** (natural language → structured data) — use when input is genuinely unstructured:
external feedback, free-form documents, pasted third-party text.

Default to structured controls. Only reach for LLM parsing when you cannot define the input domain
at design time.

#### Control selection

| Input type | Control |
|---|---|
| Enumerated choice | Buttons, dropdown, radio group |
| Bounded number | Slider, stepper, number field with bounds |
| Boolean | Toggle, checkbox |
| Collection | Editable list, chips |
| Bounded range | Dual-handle slider, two number fields |

When user intent maps to a known set of actions, capture it with a direct control. This eliminates
ambiguity and removes the need for a parsing layer between user and system.

#### When LLM parsing is appropriate

- Importing external feedback (architect/builder/family reviews as pasted text)
- Analyzing free-form documents
- Processing pasted text from third parties
- Any input where the domain cannot be enumerated at design time

(example 18 in [examples/architecture.md](examples/architecture.md))

---

## Dependency Injection

### Module per Feature

Each feature has its own Koin module. Core has a shared module.

(example 19 in [examples/architecture.md](examples/architecture.md))

### Scoping Rules

`single`: shared instances (repositories, database). `factory`: new instance per injection (use
cases, ViewModels).

(example 20 in [examples/architecture.md](examples/architecture.md))

---

## Error Handling

### Named Outcomes and Other Failures

When the requirements text of a use case names more than one outcome, the use case returns its own
sealed type with one case per outcome; when it names one, it returns the value itself (see [Use
Cases](#use-cases)). `kotlin.Result` is not used for outcomes, and no error type is shared by a
whole feature. A repository answers "there is none" with `null`, and the use case turns it into its
own named outcome. An outcome is never a generic `Exception` with a message, such as
`Exception("Book not found")`: that is unstructured, and the caller would have to parse the string
to tell the outcomes apart.

A failure that the text does not name (disk, database, network) is thrown. Code that calls a
storage, network or platform library catches that library's own exception types only through one
function, `storageCall`, never `Exception`, `Throwable` or `CancellationException`, and throws
`StorageException`, which the domain layer declares, with the original as the cause. When common
code cannot name the library's exception type, `storageCall` is an `expect` function: the repository
passes its call to it as a lambda, and each `actual` runs the lambda in a `try`, catches that
platform's exception type and throws `StorageException`. In a function that returns a `Flow`, the
lambda holds the call that runs the query, not the call that builds the `Flow`. A use case does not
catch it. The ViewModel that starts the use case catches it and shows a general error; all
ViewModels do this through one function, so the `catch` is written once. `runCatching` is not used
in `suspend` functions.

(example 21 in [examples/architecture.md](examples/architecture.md))

---

## Navigation

### Type-Safe Screen Definitions

Navigation is Navigation 3 (`org.jetbrains.androidx.navigation3`). Each screen
is a route: a data class with its required parameters. The back stack is a list
of routes, and `NavDisplay` shows its last one.

(example 22 in [examples/architecture.md](examples/architecture.md))

`onBack` never empties the back stack. A leaving screen still takes taps while
it animates out, so its "Back" button can fire twice; on an empty back stack
`NavDisplay` throws.

---

## Summary Checklist

The rules in short: [checklists/architecture.md](checklists/architecture.md).

