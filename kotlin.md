# Kotlin / KMP Coding Standards

## Table of Contents
1. [Naming](#naming)
2. [Functions](#functions)
3. [Classes](#classes)
4. [Null Safety](#null-safety)
5. [Error Handling](#error-handling)
6. [State Management](#state-management)
7. [Async & Concurrency](#async--concurrency)
8. [Collections](#collections)
9. [Comments & Documentation](#comments--documentation)
10. [Testing](#testing)

---

## Naming

### Variables

(example 1 in [examples/kotlin.md](examples/kotlin.md))

### Booleans

(example 2 in [examples/kotlin.md](examples/kotlin.md))

### Functions

(example 3 in [examples/kotlin.md](examples/kotlin.md))

### Constants

(example 4 in [examples/kotlin.md](examples/kotlin.md))

---

## Functions

### Single Responsibility

(example 5 in [examples/kotlin.md](examples/kotlin.md))

### One Thing per Function

(example 6 in [examples/kotlin.md](examples/kotlin.md))

### Parameters

(example 7 in [examples/kotlin.md](examples/kotlin.md))

### Avoid Deep Nesting

(example 8 in [examples/kotlin.md](examples/kotlin.md))

---

## Classes

### Single Responsibility

(example 9 in [examples/kotlin.md](examples/kotlin.md))

### Immutability

(example 10 in [examples/kotlin.md](examples/kotlin.md))

### Dependency Injection

(example 11 in [examples/kotlin.md](examples/kotlin.md))

### Interface Segregation

(example 12 in [examples/kotlin.md](examples/kotlin.md))

---

## Null Safety

### Never Use !!

(example 13 in [examples/kotlin.md](examples/kotlin.md))

### Meaningful Null Handling

(example 14 in [examples/kotlin.md](examples/kotlin.md))

### Nullable Collections

(example 15 in [examples/kotlin.md](examples/kotlin.md))

---

## Error Handling

### Return Named Outcomes, Not `Result`

An outcome that the requirements name is returned, not thrown. When the requirements name more than
one outcome, the use case returns its own sealed type with one case per outcome. When they name one,
it returns the value itself. `kotlin.Result` is not used for outcomes, and a feature has no shared
error type. A refusal that a rule of an entity gives is declared with that rule, and each use case
carries it in one case (architecture.md, "Use Cases"). A repository answers "there is none" with
`null`; the use case turns it into its own named outcome.

A failure that the requirements do not name (disk, database, network) is thrown as a
`StorageException`. The use case does not catch it. The ViewModel that starts the use case catches
it and shows a general error; all ViewModels do this through one function, so the `catch` is written
once.

(example 16 in [examples/kotlin.md](examples/kotlin.md))

### Don't Catch Generic Exceptions

Code that calls a storage, network or platform library catches only the exception types of that
library, and only through one function, `storageCall`: never `Exception` or `Throwable`, and never
`CancellationException`. It throws `StorageException`, a type that the domain layer declares, with
the original as the cause. `runCatching` is not used in `suspend` functions: it catches
`CancellationException` too. Programming errors such as `NullPointerException` or
`IndexOutOfBoundsException` are not caught: they are bugs, and they crash. When common code of a
multiplatform project cannot name the library's exception type, `storageCall` is an `expect`
function with an `actual` on each platform (architecture.md, "Named Outcomes and Other Failures").

(example 17 in [examples/kotlin.md](examples/kotlin.md))

---

## State Management

### Immutable UI State

(example 18 in [examples/kotlin.md](examples/kotlin.md))

### Unidirectional Data Flow

(example 19 in [examples/kotlin.md](examples/kotlin.md))

---

## Async & Concurrency

### Structured Concurrency

(example 20 in [examples/kotlin.md](examples/kotlin.md))

### Dispatcher Usage

(example 21 in [examples/kotlin.md](examples/kotlin.md))

### Flow Best Practices

(example 22 in [examples/kotlin.md](examples/kotlin.md))

---

## Collections

### Prefer Immutable

(example 23 in [examples/kotlin.md](examples/kotlin.md))

### Functional Operations

(example 24 in [examples/kotlin.md](examples/kotlin.md))

### Avoid Unnecessary Allocations

(example 25 in [examples/kotlin.md](examples/kotlin.md))

---

## Comments & Documentation

The rule is the "Comments" section of [clean-code.md](clean-code.md#comments), as the requirement
"Comments in the code" answers it. Where the answer is code without comments: no comments and no
KDoc, except the test markers (`// Arrange`, `// Act`, `// Assert`, or `// Given`, `// When`,
`// Then`). An existing comment is never just deleted: a reason, a warning, a unit, an outside
source or a promise first moves into a name, a type or a check in the code, pinned by a test; work
to do goes to the tracker, history to the commit message. This section shows the Kotlin forms.

### A Name, a Type or a Check Instead of a Comment

(example 26 in [examples/kotlin.md](examples/kotlin.md))

### A Name and a Test Instead of a Reason or a KDoc

(example 27 in [examples/kotlin.md](examples/kotlin.md))

### No Commented-Out Code

(example 28 in [examples/kotlin.md](examples/kotlin.md))

---

## Testing

### Test Naming

(example 29 in [examples/kotlin.md](examples/kotlin.md))

### Test Structure (AAA)

(example 30 in [examples/kotlin.md](examples/kotlin.md))

### Test Independence

(example 31 in [examples/kotlin.md](examples/kotlin.md))

---

## Summary Checklist

The rules in short: [checklists/kotlin.md](checklists/kotlin.md).

