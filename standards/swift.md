# Swift / iOS Coding Standards

## Table of Contents
1. [Naming](#naming)
2. [Functions](#functions)
3. [Types](#types)
4. [Optionals](#optionals)
5. [Error Handling](#error-handling)
6. [State Management](#state-management)
7. [Concurrency](#concurrency)
8. [Collections](#collections)
9. [SwiftUI](#swiftui)
10. [Testing](#testing)

---

## Naming

### Variables

(example 1 in [examples/swift.md](examples/swift.md))

### Booleans

(example 2 in [examples/swift.md](examples/swift.md))

### Functions

(example 3 in [examples/swift.md](examples/swift.md))

### Types

A protocol name takes an -ing or -able suffix, as `VideoEncoding` does.

(example 4 in [examples/swift.md](examples/swift.md))

### Constants

(example 5 in [examples/swift.md](examples/swift.md))

---

## Functions

### Single Responsibility

(example 6 in [examples/swift.md](examples/swift.md))

### Parameter Labels

(example 7 in [examples/swift.md](examples/swift.md))

### Avoid Deep Nesting

(example 8 in [examples/swift.md](examples/swift.md))

---

## Types

### Prefer Structs

(example 9 in [examples/swift.md](examples/swift.md))

Use a class when you need identity (`===`), inheritance, a deinitializer, or reference semantics on
purpose.

### Use Enums for Finite States

(example 10 in [examples/swift.md](examples/swift.md))

### Protocol-Oriented Design

(example 11 in [examples/swift.md](examples/swift.md))

---

## Optionals

### Never Force Unwrap

(example 12 in [examples/swift.md](examples/swift.md))

### Avoid Implicit Unwrap

(example 13 in [examples/swift.md](examples/swift.md))

### Nil Coalescing

(example 14 in [examples/swift.md](examples/swift.md))

### Map and FlatMap

(example 15 in [examples/swift.md](examples/swift.md))

---

## Error Handling

A function reports a failure according to its kind (clean-code.md, Error Handling):

- A bug (a broken precondition or invariant) stops the program: `precondition`, `fatalError`.
- An outcome that the requirements name, such as "video not found", is a case of the enum that the
  function returns. The signature names it and the caller must handle it. When the only such outcome
  is "there is none", the function returns `nil`.
- Any other failure of storage, network or the platform is thrown as the application's own `Error`
  type, with a message and the library's error as the cause, by the code that calls the library.
  That code catches only the library's own error types, never every error. Only the code that
  started the operation catches the application's error.

`CancellationError` is not a failure. It is passed on as it is: never wrapped, never shown to the
user as an error.

### Use Swift Errors

(example 16 in [examples/swift.md](examples/swift.md))

In a Kotlin Multiplatform app, Swift calls Kotlin use cases. A Kotlin `StorageException` and a
Kotlin cancellation reach Swift as an `NSError` with the domain `KotlinException`; the Kotlin object
is in `userInfo["KotlinException"]`, as `StorageException` and `KotlinCancellationException`. The
same one function recognizes them too:

(example 17 in [examples/swift.md](examples/swift.md))

### Named Outcomes, Not Generic Errors

(example 18 in [examples/swift.md](examples/swift.md))

### Result Type

(example 19 in [examples/swift.md](examples/swift.md))

---

## State Management

### Immutable View State

(example 20 in [examples/swift.md](examples/swift.md))

### Unidirectional Flow

(example 21 in [examples/swift.md](examples/swift.md))

---

## Concurrency

### Prefer async/await

(example 22 in [examples/swift.md](examples/swift.md))

### Structured Concurrency

(example 23 in [examples/swift.md](examples/swift.md))

### Actor Isolation

(example 24 in [examples/swift.md](examples/swift.md))

### MainActor for UI

(example 25 in [examples/swift.md](examples/swift.md))

---

## Collections

### Prefer Immutable

(example 26 in [examples/swift.md](examples/swift.md))

### Functional Transforms

(example 27 in [examples/swift.md](examples/swift.md))

### Lazy for Large Collections

(example 28 in [examples/swift.md](examples/swift.md))

---

## SwiftUI

### View Composition

(example 29 in [examples/swift.md](examples/swift.md))

### Extract Subviews

(example 30 in [examples/swift.md](examples/swift.md))

### Prefer Value Types in Views

(example 31 in [examples/swift.md](examples/swift.md))

---

## Testing

### Test Naming

(example 32 in [examples/swift.md](examples/swift.md))

### Arrange-Act-Assert

(example 33 in [examples/swift.md](examples/swift.md))

### Protocol-Based Mocking

(example 34 in [examples/swift.md](examples/swift.md))

---

## Summary Checklist

The rules in short: [checklists/swift.md](checklists/swift.md).

